"""美股增量更新 — 双数据源 (yfinance / xfinlink) + 容错加固"""
import pandas as pd
import datetime
import json
import os
import sys
import time
import logging

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(BASE_DIR, ".."))

import config as _cfg
from update_state import UpdateState
from slice_schema import validate_schema
SLICES_DIR = os.path.join(_cfg.QUANT_DATA, "us", "slices")
MANIFEST_PATH = os.path.join(_cfg.QUANT_DATA, "us", "slice_manifest.json")
POOL_FILE = os.path.join(_cfg.US_DATA_DIR, "stock_pool_filtered.json")
WIDE_PATH = os.path.join(_cfg.US_DATA_DIR, "US_Daily_Close_Wide.parquet")

# ---- 数据源配置 ----
DATA_SOURCE = os.environ.get("US_DATA_SOURCE", "yfinance")
from config import TUSHARE_TOKEN, XFINLINK_API_KEY
MAX_RETRIES = 3
XFL_BATCH_SIZE = 50


def _normalize_date(df):
    """将 date 列统一转为 datetime64[ns]（去除时区），防止 UTC vs naive 去重失效"""
    if "date" in df.columns:
        dates = pd.to_datetime(df["date"])
        if hasattr(dates.dtype, "tz") and dates.dtype.tz is not None:
            df = df.copy()
            df["date"] = dates.dt.tz_localize(None)
        else:
            df = df.copy()
            df["date"] = dates
    return df


def _download_via_yfinance(tickers, period="5d", start=None):
    """yfinance 批量下载 + 重试保护。

    传入 start 时改用 start/end 区间下载（覆盖 period），用于库落后较多、
    period="5d" 窗口不足以覆盖缺口的场景。
    """
    import yfinance as yf
    clean = [t.replace(".", "-") for t in tickers]
    end = (datetime.date.today() + datetime.timedelta(days=1)).strftime("%Y-%m-%d")
    for attempt in range(MAX_RETRIES):
        try:
            if start:
                logger.info("yfinance 批量下载 %d 只 (start=%s, end=%s)...", len(tickers), start, end)
                data = yf.download(clean, start=start, end=end, auto_adjust=True,
                                  progress=False, group_by="ticker")
            else:
                logger.info("yfinance 批量下载 %d 只 (period=%s)...", len(tickers), period)
                data = yf.download(clean, period=period, auto_adjust=True,
                                  progress=False, group_by="ticker")
            if not data.empty:
                return data
            logger.warning("yfinance 返回空数据 (尝试 %d/%d)", attempt + 1, MAX_RETRIES)
        except Exception as e:
            wait = 2 ** attempt + 2
            logger.warning("yfinance 失败 (尝试 %d/%d): %s，%ds 后重试", attempt + 1, MAX_RETRIES, str(e)[:80], wait)
            time.sleep(wait)
    logger.error("yfinance 全部重试失败")
    return None


def _download_via_xfinlink(tickers):
    """xfinlink 批量下载，自动分批（每批 ≤50 只）"""
    try:
        import xfinlink as xfl
    except ImportError:
        logger.error("xfinlink 未安装，请运行: pip install xfinlink")
        return None

    xfl.set_api_key(XFINLINK_API_KEY)

    end_date = datetime.date.today()
    start_date = end_date - datetime.timedelta(days=7)

    all_frames = []
    total_batches = (len(tickers) + XFL_BATCH_SIZE - 1) // XFL_BATCH_SIZE

    for i in range(0, len(tickers), XFL_BATCH_SIZE):
        batch = tickers[i:i + XFL_BATCH_SIZE]
        batch_num = i // XFL_BATCH_SIZE + 1
        for attempt in range(MAX_RETRIES):
            try:
                logger.info("xfinlink [%d/%d] %d 只", batch_num, total_batches, len(batch))
                df = xfl.prices(batch, start=start_date.isoformat(),
                               end=end_date.isoformat(),
                               fields=["open", "high", "low", "close", "volume"])
                if not df.empty:
                    all_frames.append(df)
                    break
                logger.warning("xfinlink 返回空数据 (尝试 %d/%d)", attempt + 1, MAX_RETRIES)
            except Exception as e:
                err = str(e)[:100]
                if "429" in err or "Rate limit" in err:
                    wait = 30
                else:
                    wait = 2 ** attempt + 2
                if attempt < MAX_RETRIES - 1:
                    logger.warning("xfinlink 失败 (尝试 %d/%d): %s，%ds 后重试", attempt + 1, MAX_RETRIES, err, wait)
                time.sleep(wait)

        if batch_num % 5 == 0 and batch_num < total_batches:
            time.sleep(0.5)

    if not all_frames:
        logger.error("xfinlink 全部批次失败")
        return None

    combined = pd.concat(all_frames, ignore_index=True)
    logger.info("xfinlink 下载完成: %d 只, %d 行", combined["ticker"].nunique(), len(combined))
    return combined


def _download_via_tushare(tickers):
    """Tushare Pro 美股日线快照 — 一次获取当日全市场美股，按 ticker 过滤"""
    import tushare as ts
    today_ymd = datetime.datetime.now().strftime("%Y%m%d")
    try:
        pro = ts.pro_api(TUSHARE_TOKEN)
        df = pro.us_daily(trade_date=today_ymd)
        if df is None or df.empty:
            logger.warning("Tushare 美股返回空数据")
            return None
        df = df[df["ts_code"].isin(tickers)].copy()
        if df.empty:
            logger.warning("Tushare 美股过滤后无匹配 (pool 内 %d 只未命中)", len(tickers))
            return None
        df = df.rename(columns={"ts_code": "ticker", "trade_date": "date", "vol": "volume"})
        df["date"] = pd.to_datetime(df["date"], format="%Y%m%d")
        logger.info("Tushare 美股下载: %d/%d 只", df["ticker"].nunique(), len(tickers))
        return df[["ticker", "date", "open", "high", "low", "close", "volume"]]
    except Exception as e:
        logger.warning("Tushare 美股失败: %s", str(e)[:100])
        return None


# yfinance 的 `^` 前缀指数代码 → 新浪美股代码。新浪不认 `^GSPC` 这种写法
# （`ak.stock_us_daily(symbol="^GSPC")` 直接 IndexError: list index out of range），
# 不映射的话 akshare 兜底对这批标的**恒等于不存在**，等于只剩 yfinance 单源：
# yfinance 一抖（限频/代理/超时）→ update_single_stock_us 返回 False →
# app_base 直接 503 阻断匹配。2026-08-12 用户跑 ^GSPC 撞的就是这个。
#
# ⚠ 只放已核实过的三只。**不要凭代码形似往里加**，尤其：
#   BZ=F（布伦特原油）→ 新浪确有 `BZ`，但那是 2021-06-11 上市的 BOSS直聘
#     （$16，1298 行），我们库里 BZ=F 是 2007 年起的原油（$89，4722 行），
#     映射过去等于把中概股行情写进原油切片。
#   ^RUT / ^VIX / ^TNX / GC=F → 新浪各种写法都取不到，实测无源。
# 这四只仍是 yfinance 单源，属已知敞口，不是遗漏。
_SINA_US_SYMBOLS = {
    "^GSPC": ".INX",    # 标普500
    "^DJI": ".DJI",     # 道琼斯工业
    "^IXIC": ".IXIC",   # 纳斯达克综合
}


def _to_sina_symbol(ticker):
    return _SINA_US_SYMBOLS.get(ticker, ticker)


def _download_via_akshare(tickers):
    """AKShare 新浪源美股日线 — 并发下载，无需 VPN。

    2026-07-01 性能优化：原为串行 for 循环，单只 stock_us_daily 内部含 2 次
    HTTP（原始行情 + 复权因子）+ JS 引擎(py_mini_racer)重算复权，纯 I/O bound，
    45 只累计 ~236s。改线程池并发（每次调用各自创建 MiniRacer 实例，互不共享，
    线程安全）。max_workers=8 留够余量，避免对 Sina 接口打太猛。
    """
    try:
        import akshare as ak
    except ImportError:
        logger.warning("akshare 未安装，跳过")
        return None
    from concurrent.futures import ThreadPoolExecutor, as_completed

    def _fetch_one(tkr):
        # 用新浪代码取数，但 ticker 列必须写回**原始** ticker ——
        # _merge_to_slices 是按 clean_codes 匹配这一列的，写 ".INX" 会匹配不上。
        raw = ak.stock_us_daily(symbol=_to_sina_symbol(tkr), adjust="qfq")
        if raw is None or raw.empty:
            return None
        return pd.DataFrame({
            "date": pd.to_datetime(raw["date"].values),
            "open": raw["open"].values.astype(float),
            "high": raw["high"].values.astype(float),
            "low": raw["low"].values.astype(float),
            "close": raw["close"].values.astype(float),
            "volume": raw["volume"].values.astype(float),
            "ticker": tkr,
        })

    all_frames = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(_fetch_one, tkr): tkr for tkr in tickers}
        for fut in as_completed(futures):
            try:
                df = fut.result()
                if df is not None:
                    all_frames.append(df)
            except Exception:
                pass
    if not all_frames:
        return None
    combined = pd.concat(all_frames, ignore_index=True)
    logger.info("akshare (Sina) 下载完成: %d 只, %d 行", combined["ticker"].nunique(), len(combined))
    return combined


# 池内 ticker → akshare `futures_foreign_hist` 的外盘代码。
# 这批标的在 yfinance 和新浪美股接口上**都取不到**，必须单开一条取数路径：
#   XAUUSD（伦敦金现货）：yfinance 的 XAUUSD=X / XAU=X 均 404（"Quote not found"），
#     新浪美股接口只认美股 ticker。ak.futures_foreign_hist(symbol="XAU") 是新浪外盘源，
#     2010 至今 4315 根日 OHLC。库里已有的 GC=F 是 COMEX 期货连续合约，与现货
#     日收益相关仅 0.903（收盘切点不同造成位移），**不是同一个标的**，不能互相顶替。
#
# ⚠ 该源 volume 恒为 0（外盘现货无集中撮合成交量）→ 成交额加权通道对它天然不生效。
# ⚠ 与 _SINA_US_SYMBOLS 同款告诫：**不要凭代码形似往里加**。外盘代码空间与美股
#   ticker 空间不相交，加错一个就是把别的品种写进切片（参见上面 BZ=F 的教训）。
_FOREIGN_HIST_SYMBOLS = {
    "XAUUSD": "XAU",    # 伦敦金现货
}


def _foreign_hist_frame(ticker, foreign_symbol):
    """ak.futures_foreign_hist 单只 → 统一列名的 DataFrame 或 None。"""
    import akshare as ak
    raw = ak.futures_foreign_hist(symbol=foreign_symbol)
    if raw is None or raw.empty:
        return None
    return pd.DataFrame({
        "date": pd.to_datetime(raw["date"].values),
        "open": raw["open"].values.astype(float),
        "high": raw["high"].values.astype(float),
        "low": raw["low"].values.astype(float),
        "close": raw["close"].values.astype(float),
        "volume": raw["volume"].values.astype(float),
        "ticker": ticker,
    }).dropna(subset=["close"])


def _scan_oldest_slice_tail(pool_codes):
    """扫描池内切片的 latest_date，返回最老的一个 (pd.Timestamp) 或 None（无任何切片时）。

    直接读切片尾部而非 manifest，因为 manifest 可能滞后于切片实际内容。
    """
    oldest = None
    for sym in pool_codes:
        fp = os.path.join(SLICES_DIR, f"{sym}.parquet")
        if not os.path.exists(fp):
            continue
        try:
            df = pd.read_parquet(fp, columns=["date"])
            if df.empty:
                continue
            latest = pd.Timestamp(_normalize_date(df)["date"].max()).normalize()
            if oldest is None or latest < oldest:
                oldest = latest
        except Exception:
            continue
    return oldest


def _is_continuous_or_overlapping(existing, new_df, market="XNYS"):
    """写盘前连续性护栏：新数据首日必须 <= 库内末日的下一个交易日，否则视为断档。

    完全重叠/覆盖（新数据首日 <= 库内末日）视为正常，走 dedupe。
    """
    existing_last = existing["date"].max()
    new_first = new_df["date"].min()
    if new_first <= existing_last:
        return True  # 重叠，交给 dedupe 处理
    from trade_cal import missing_sessions
    missed = missing_sessions(existing_last, new_first, market)
    return len(missed) == 0


def _merge_to_slices(data, pool_codes, clean_codes, max_date=None, state=None, skip_done=True):
    """将下载数据按股票逐只合并到切片文件，并同步更新 slice_manifest.json。

    max_date（目标交易日）不为 None 时，丢弃晚于它的行，防止连续交易品种
    （期货/指数，如 BZ=F/GC=F/^VIX）盘中未完成的 bar 被当作日线写入污染切片。

    state（可选 UpdateState）：传入时对每只标的记录 ok/fail 断点续传状态。
    所有"未写入"的情形（无数据/断档护栏/读写异常）一律标 fail，不标 skip ——
    拿不准是否需要重试时宁可下次重跑。

    skip_done：True 时对 state.is_done() 已确认成功的标的直接跳过（用于跨进程
    崩溃续跑）。残差补齐调用传 False —— 该调用的标的列表本身就是重新用文件系统
    验证过"仍落后"的子集，即便同一次运行里主循环已把它标过 ok（如轻量交易品种
    行情滞后），残差阶段仍应照常重试，不能被同一 state 对象在同次运行内误跳过。
    """
    updated = 0
    skipped_gap = 0

    # 加载现有 manifest
    manifest = {}
    if os.path.exists(MANIFEST_PATH):
        try:
            with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
                manifest = json.load(f)
        except Exception:
            manifest = {}

    for i, sym in enumerate(pool_codes):
        if state is not None and skip_done and state.is_done(sym):
            continue
        csym = clean_codes[i]

        if isinstance(data, pd.DataFrame) and "ticker" in data.columns:
            # 列筛选交给下面统一的 validate_schema（共用低层），这里只按行筛该标的，
            # 不再手动 keep=[...]——手动白名单会静默丢列，不符合"丢列必须告警"的要求。
            sd = data[data["ticker"] == csym].copy()
            if sd.empty:
                if state is not None:
                    state.mark(sym, "fail", reason="not_in_batch")
                continue
        else:
            if csym not in data.columns.get_level_values(0):
                if state is not None:
                    state.mark(sym, "fail", reason="not_in_batch")
                continue
            sd = data[csym].reset_index()
            sd.columns = [c.lower() for c in sd.columns]

        sd = _normalize_date(sd)
        sd = sd.dropna(subset=["close"])
        if max_date is not None:
            sd = sd[sd["date"] <= max_date]
        if sd.empty:
            if state is not None:
                state.mark(sym, "fail", reason="empty_after_filter")
            continue
        sd["symbol"] = sym
        sd = validate_schema(sd, "us_stock", symbol=sym, source="us_daily_update")
        if sd is None:
            if state is not None:
                state.mark(sym, "fail", reason="schema_rejected")
            continue

        fp = os.path.join(SLICES_DIR, f"{sym}.parquet")
        try:
            if os.path.exists(fp):
                existing = pd.read_parquet(fp)
                existing = _normalize_date(existing)
                if not _is_continuous_or_overlapping(existing, sd, market="XNYS"):
                    existing_last = existing["date"].max()
                    new_first = sd["date"].min()
                    logger.warning(
                        "⚠ %s 新数据与库内断档，跳过写入 (库内末日=%s, 新数据首日=%s)",
                        sym, existing_last.strftime("%Y-%m-%d"), new_first.strftime("%Y-%m-%d"))
                    skipped_gap += 1
                    if state is not None:
                        state.mark(sym, "fail", reason="gap_detected")
                    continue
                sd = pd.concat([existing, sd], ignore_index=True)
            sd = sd.drop_duplicates(subset=["date"]).sort_values("date")
        except Exception as e:
            logger.warning("%s 读取切片失败: %s，跳过", sym, str(e)[:60])
            if state is not None:
                state.mark(sym, "fail", reason=f"read_error: {str(e)[:80]}")
            continue

        try:
            tmp = fp + ".tmp"
            sd.to_parquet(tmp, engine="pyarrow", compression="snappy")
            os.replace(tmp, fp)
            updated += 1
            manifest[sym] = {
                "earliest_date": sd["date"].min().strftime("%Y%m%d"),
                "latest_date": sd["date"].max().strftime("%Y%m%d"),
            }
            if state is not None:
                state.mark(sym, "ok")
        except Exception as e:
            logger.warning("%s 写入切片失败: %s", sym, str(e)[:60])
            if state is not None:
                state.mark(sym, "fail", reason=f"write_error: {str(e)[:80]}")

    logger.info("切片写入: %d/%d 只更新，%d 只因断档跳过", updated, len(pool_codes), skipped_gap)
    if skipped_gap > 0:
        logger.warning("⚠ 共 %d 只因数据断档被跳过，未写入切片（避免产生内部缺口）", skipped_gap)

    # 保存更新后的 manifest
    if updated > 0:
        try:
            if "_meta" not in manifest:
                manifest["_meta"] = {"version": 0}
            manifest["_meta"]["version"] = manifest["_meta"].get("version", 0) + 1
            manifest["_meta"]["last_updated"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            with open(MANIFEST_PATH, "w", encoding="utf-8") as f:
                json.dump(manifest, f, indent=2)
            logger.info("manifest 已更新 (version %d)", manifest["_meta"]["version"])
        except Exception as e:
            logger.warning("manifest 保存失败: %s", str(e)[:80])


def _cross_validate_us(clean_codes, primary_data, sample_n=5):
    """P2: 美股交叉验证 — 用备用源抽样对比收盘价"""
    import random
    if len(clean_codes) <= sample_n:
        candidates = clean_codes
    else:
        candidates = random.sample(clean_codes, sample_n)

    # 从 primary_data 提取抽样 close
    primary_close = {}
    for tkr in candidates:
        if "ticker" in primary_data.columns:
            sd = primary_data[primary_data["ticker"] == tkr]
        else:
            if tkr not in getattr(primary_data, "columns", pd.Index([])).get_level_values(0):
                continue
            sd = primary_data[tkr].reset_index()
        if sd.empty:
            continue
        close_col = "close" if "close" in sd.columns else [c for c in sd.columns if c.lower() == "close"]
        if close_col:
            primary_close[tkr] = float(sd[close_col[0] if isinstance(close_col, list) else "close"].iloc[-1])

    if len(primary_close) < 2:
        return

    # 用 xfinlink 验证
    try:
        import xfinlink as xfl
        xfl.set_api_key(XFINLINK_API_KEY)
        end_date = datetime.date.today()
        start_date = end_date - datetime.timedelta(days=7)
        df = xfl.prices(list(primary_close.keys()), start=start_date.isoformat(),
                       end=end_date.isoformat(),
                       fields=["close"])
        if not df.empty:
            for tkr, ts_val in primary_close.items():
                sd = df[df["ticker"] == tkr]
                if sd.empty:
                    continue
                xfl_val = float(sd["close"].iloc[-1])
                if xfl_val and ts_val:
                    diff_pct = abs(ts_val - xfl_val) / ts_val * 100
                    if diff_pct > 0.5:
                        logger.warning("⚠ 交叉验证偏差: %s 主源=%.2f xfinlink=%.2f (%.2f%%)",
                                       tkr, ts_val, xfl_val, diff_pct)
            logger.info("交叉验证完成: 抽样 %d 只", len(primary_close))
    except Exception as e:
        logger.debug("交叉验证失败 (xfinlink): %s", str(e)[:80])


def us_daily_update(pool_path=None, resume=True):
    """增量更新：下载最新数据 → 写入切片 → 重建宽表

    下载阶段是批量全有全无请求，断点续传帮不上忙（重跑必须重新下载整批）；
    checkpoint 接在写盘循环和残差补齐阶段，用于：1) 崩溃重跑时跳过已确认
    写入成功的标的 2) 给前端提供结构化进度。resume=False 时忽略旧 checkpoint。
    """
    if pool_path is None:
        pool_path = POOL_FILE
    if not os.path.exists(pool_path):
        logger.error("Pool not found: %s", pool_path)
        return
    with open(pool_path, "r", encoding="utf-8") as f:
        pool = json.load(f)
    pool_codes = [s["code"] for s in pool["stocks"]]
    if not pool_codes:
        logger.error("Pool is empty")
        return

    # 外盘标的（伦敦金等）不进批量管道：yfinance 与新浪美股都不认它们的代码，留在批次里
    # 只会刷一串 "possibly delisted" 噪声、被记成 fail，还白白拉低断档护栏的横截面基数。
    # 它们在写盘阶段之后单独走 update_single_stock_us 补齐。
    foreign_codes = [c for c in pool_codes if c in _FOREIGN_HIST_SYMBOLS]
    pool_codes = [c for c in pool_codes if c not in _FOREIGN_HIST_SYMBOLS]

    clean_codes = [c.replace(".", "-") for c in pool_codes]
    os.makedirs(SLICES_DIR, exist_ok=True)

    logger.info("数据源: %s | 股票池: %d 只", DATA_SOURCE, len(pool_codes))

    # 下载窗口自适应：扫描池内切片最老尾部，落后 >5 天则改用 start= 区间下载
    # （period="5d" 覆盖不到，会在 _merge_to_slices 里被断档护栏拦截）
    yf_start = None
    oldest_tail = _scan_oldest_slice_tail(pool_codes)
    if oldest_tail is not None:
        lag_days = (pd.Timestamp.today().normalize() - oldest_tail).days
        if lag_days > 5:
            yf_start = oldest_tail.strftime("%Y-%m-%d")
            logger.info("检测到最老切片落后 %d 天 (尾部=%s)，改用 start=%s 区间下载",
                        lag_days, oldest_tail.strftime("%Y-%m-%d"), yf_start)

    # 多源链：yfinance → akshare (Sina, 无需VPN)；tushare/xfinlink 可通过环境变量 US_DATA_SOURCE 指定
    data = None
    if DATA_SOURCE == "tushare":
        tried_sources = ["tushare", "xfinlink", "yfinance", "akshare"]
        data = _download_via_tushare(clean_codes)
        if data is None or data.empty:
            logger.warning("Tushare 失败，降级到 xfinlink")
            data = _download_via_xfinlink(clean_codes)
        if data is None or (isinstance(data, pd.DataFrame) and data.empty):
            logger.warning("xfinlink 失败，降级到 yfinance")
            data = _download_via_yfinance(clean_codes, start=yf_start)
        if data is None or (isinstance(data, pd.DataFrame) and data.empty):
            logger.warning("yfinance 失败，降级到 akshare (Sina)")
            data = _download_via_akshare(clean_codes)
    elif DATA_SOURCE == "xfinlink":
        tried_sources = ["xfinlink", "yfinance", "akshare"]
        data = _download_via_xfinlink(clean_codes)
        if data is None or (isinstance(data, pd.DataFrame) and data.empty):
            logger.warning("xfinlink 失败，降级到 yfinance")
            data = _download_via_yfinance(clean_codes, start=yf_start)
        if data is None or (isinstance(data, pd.DataFrame) and data.empty):
            logger.warning("yfinance 失败，降级到 akshare (Sina)")
            data = _download_via_akshare(clean_codes)
    else:
        tried_sources = ["yfinance", "akshare"]
        data = _download_via_yfinance(clean_codes, start=yf_start)
        if data is None or (isinstance(data, pd.DataFrame) and data.empty):
            logger.warning("yfinance 失败，降级到 akshare (Sina)")
            data = _download_via_akshare(clean_codes)

    if data is None or (isinstance(data, pd.DataFrame) and data.empty):
        logger.error("❌ 所有数据源均失败，终止更新")
        logger.error("请检查：1) 网络连接 2) API密钥配置 3) 数据源服务状态")
        # 结构化记录：下载阶段全源失败也要留下 failed 状态供前端读取，不能只有日志。
        # target_date 用真实的 _us_target_trading_day()（纯时间/交易日历函数，不依赖
        # 下载结果），而非占位值——这样如果用户很快重跑并修复了问题，后续成功运行会
        # 用同一个 target_date 创建 state，resume 语义完全一致，不会因占位值造成
        # target_date 错配而误丢弃/误复用 checkpoint。若连目标交易日都算不出（时区/
        # 交易日历库缺失），说明问题更严重，此时不硬造一个 target_date，仅记日志。
        try:
            fail_target_date = _us_target_trading_day()
        except Exception:
            fail_target_date = None
        if fail_target_date is not None:
            fail_state = UpdateState(job="us_daily", target_date=fail_target_date,
                                      total=len(pool_codes), resume=resume)
            fail_state.finish(
                status="failed",
                message=f"下载阶段全部数据源失败（已尝试: {', '.join(tried_sources)}）")
        return

    # P2: 交叉验证 — 抽样对比备用源
    _cross_validate_us(clean_codes, data)

    # 目标交易日：最近一个完整收盘日。作为写盘日期闸门，挡掉连续交易品种的盘中未完成 bar。
    try:
        target = pd.Timestamp(_us_target_trading_day()).normalize()
    except Exception as e:
        target = None
        logger.warning("无法确定目标交易日，跳过日期闸门与残差补齐: %s", str(e)[:80])

    # 下载阶段无法接入 checkpoint（批量全有全无），只对写盘/残差补齐两个阶段接入。
    # target 为 None 时无法确定 target_date（UpdateState 的续跑护栏靠它判断是否
    # 复用旧 checkpoint），此时跳过 checkpoint，仅按原逻辑跑（不影响功能）。
    state = None
    if target is not None:
        state = UpdateState(job="us_daily", target_date=target.strftime("%Y-%m-%d"),
                             total=len(pool_codes), resume=resume)
        if state.resumed:
            logger.info("从上次中断处续跑，已完成 %d/%d，跳过已完成部分",
                        state.done_count, len(pool_codes))

    try:
        if state is not None:
            state.set_phase("写入切片", total=len(pool_codes))
        _merge_to_slices(data, pool_codes, clean_codes, max_date=target, state=state)

        # 残差补齐：yfinance 批量下载常有 ~10% 因限频漏抓（非真退市，如 CSCO/HD），
        # 这些票不会触发整体降级，主源永远补不上。这里对"仍落后于目标交易日"的池内票，
        # 用 akshare(Sina) 逐只重试（返回完整历史，_merge_to_slices 已兼容其 ticker 格式）。
        if target is not None:
            stale_pool, stale_clean = [], []
            for sym, csym in zip(pool_codes, clean_codes):
                fp = os.path.join(SLICES_DIR, f"{sym}.parquet")
                if not os.path.exists(fp):
                    continue
                try:
                    df = pd.read_parquet(fp, columns=["date"])
                    if df.empty:
                        continue
                    latest = pd.Timestamp(_normalize_date(df)["date"].max()).normalize()
                    if latest < target:
                        stale_pool.append(sym)
                        stale_clean.append(csym)
                except Exception:
                    continue
            if stale_clean:
                logger.info("残差补齐: %d 只仍落后 %s，改用 akshare(Sina) 逐只重试",
                            len(stale_clean), target.strftime("%Y-%m-%d"))
                if state is not None:
                    state.set_phase("残差补齐", total=len(stale_clean))
                residual = _download_via_akshare(stale_clean)
                if residual is not None and not (isinstance(residual, pd.DataFrame) and residual.empty):
                    _merge_to_slices(residual, stale_pool, stale_clean, max_date=target,
                                      state=state, skip_done=False)
                else:
                    logger.warning("残差补齐: akshare 未返回数据，%d 只仍落后", len(stale_clean))
                    # 不重复标记：这些标的在主写盘循环里已按各自实际情况标过
                    # ok（写入过但仍落后于 target，如轻量交易品种的滞后行情）
                    # 或 fail（批次里根本没有该标的数据），残差重试失败不改判。

        # 外盘源标的（伦敦金等）在上面任何一条降级链里都取不到，逐只走单标的路径补齐。
        # 不并进批量 data 再交给 _merge_to_slices：批量 yfinance 返回的是 MultiIndex
        # 宽表、akshare 返回的是长表，两种形状拼不到一起；而 update_single_stock_us
        # 本身就带 schema 校验 + 原子写，直接复用最省事也最一致。
        for sym in foreign_codes:
            try:
                if not update_single_stock_us(sym):
                    logger.warning("外盘标的 %s 更新失败", sym)
            except Exception as e:
                logger.warning("外盘标的 %s 更新异常: %s", sym, str(e)[:100])

        from us.build import build_from_universe
        logger.info("从切片重建宽表...")
        build_from_universe(pool_path=pool_path, save_path=WIDE_PATH)
        logger.info("更新完成")
    except KeyboardInterrupt:
        if state is not None:
            state.finish(status="stopped", message="用户中断")
        raise
    except Exception as e:
        if state is not None:
            state.finish(status="failed", message=str(e)[:200])
        raise
    else:
        if state is not None:
            state.finish(status="done", message="")


# ---- 单只更新 & 季度回填 ----

US_DLQ_PATH = os.path.join(_cfg.QUANT_DATA, "us", "quarterly_backfill_dlq.jsonl")


def _us_target_trading_day():
    """美股盘中保护：美东 16:00（收盘）前返回上一交易日，之后返回当日(若为交易日)。
    使用 exchange-calendars 的 XNYS 精确日历（覆盖节假日），不做土法 weekday 判断。
    """
    import pytz
    from trade_cal import is_trading_day
    try:
        et = pytz.timezone("America/New_York")
        now_et = datetime.datetime.now(et)
    except Exception as e:
        raise RuntimeError(
            f"时区数据不可用，无法确定美股目标交易日：{e}。"
            f"请执行 pip install -U pytz 后重试。"
        ) from e

    cutoff_hour = 16
    t = now_et.date() if now_et.hour >= cutoff_hour else now_et.date() - datetime.timedelta(days=1)
    try:
        while not is_trading_day(t, "XNYS"):
            t -= datetime.timedelta(days=1)
    except Exception as e:
        raise RuntimeError(
            f"交易日历不可用，无法确定美股目标交易日：{e}。"
            f"请执行 pip install -U exchange-calendars 后重试。"
        ) from e
    return t.strftime("%Y-%m-%d")


def _fetch_us_range_yfinance(ticker, start_date, end_date):
    """yfinance 区间日线 → DataFrame (date/open/high/low/close/volume) 或 None"""
    import yfinance as yf
    try:
        clean = ticker.replace(".", "-")
        end_dt = (pd.Timestamp(end_date) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        df = yf.download(clean, start=start_date, end=end_dt,
                         auto_adjust=True, progress=False)
        if df is None or df.empty:
            return None
        df = df.copy()
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [c[0] if isinstance(c, tuple) else c for c in df.columns]
        df = df.rename(columns={"Open": "open", "High": "high", "Low": "low",
                                 "Close": "close", "Volume": "volume"})
        df = df.reset_index().rename(columns={"Date": "date", "Datetime": "date"})
        df["date"] = pd.to_datetime(df["date"]).dt.tz_localize(None)
        df["symbol"] = ticker
        keep = [c for c in ["date", "open", "high", "low", "close", "volume", "symbol"] if c in df.columns]
        return df[keep].dropna(subset=["close"])
    except Exception as e:
        logger.warning("yfinance 区间失败 (%s): %s", ticker, str(e)[:80])
        return None


def _fetch_us_range_akshare(ticker, start_date, end_date):
    """akshare 新浪源区间日线 → DataFrame 或 None"""
    try:
        import akshare as ak
        # 同 _download_via_akshare：新浪代码取数，symbol 列写回原始 ticker
        raw = ak.stock_us_daily(symbol=_to_sina_symbol(ticker), adjust="qfq")
        if raw is None or raw.empty:
            return None
        raw["date"] = pd.to_datetime(raw["date"])
        mask = (raw["date"] >= pd.Timestamp(start_date)) & (raw["date"] <= pd.Timestamp(end_date))
        df = raw[mask].copy()
        if df.empty:
            return None
        df["symbol"] = ticker
        return df[["date", "open", "high", "low", "close", "volume", "symbol"]]
    except Exception as e:
        logger.warning("akshare US 区间失败 (%s): %s", ticker, str(e)[:80])
        return None


def _write_us_slice(slice_path, existing, new_df):
    """合并新旧数据并原子写入切片，返回合并后的 DataFrame。"""
    new_df = _normalize_date(new_df)
    new_df = validate_schema(new_df, "us_stock",
                              symbol=os.path.basename(slice_path), source="update_single_us")
    if new_df is None:
        if existing is None:
            raise ValueError("清洗后无有效数据可写入（新数据缺少必需列，被写盘防御拒绝）")
        new_df = pd.DataFrame(columns=existing.columns)
    combined = (pd.concat([existing, new_df], ignore_index=True)
                if existing is not None else new_df)
    combined = combined.drop_duplicates(subset=["date"]).sort_values("date")
    os.makedirs(SLICES_DIR, exist_ok=True)
    tmp = slice_path + ".tmp"
    combined.to_parquet(tmp, engine="pyarrow", compression="snappy")
    os.replace(tmp, slice_path)
    return combined


def _fetch_us_range_foreign(ticker, start_date, end_date):
    """外盘源区间日线 → DataFrame 或 None（symbol 列写回原始 ticker）。"""
    try:
        raw = _foreign_hist_frame(ticker, _FOREIGN_HIST_SYMBOLS[ticker])
        if raw is None:
            return None
        mask = (raw["date"] >= pd.Timestamp(start_date)) & (raw["date"] <= pd.Timestamp(end_date))
        df = raw[mask].copy()
        if df.empty:
            return None
        df = df.rename(columns={"ticker": "symbol"})
        return df[["date", "open", "high", "low", "close", "volume", "symbol"]]
    except Exception as e:
        logger.warning("外盘源区间失败 (%s): %s", ticker, str(e)[:80])
        return None


def _fetch_us_range(ticker, start_date, end_date):
    """依次尝试 yfinance / akshare，返回 DataFrame 或 None。

    _FOREIGN_HIST_SYMBOLS 里的标的走**独占**的外盘源：它们在 yfinance / 新浪美股上
    都不存在，跑降级链只会白等两次超时，而且万一某天新浪美股恰好有了同名 ticker，
    取回来的会是另一个品种。
    """
    if ticker in _FOREIGN_HIST_SYMBOLS:
        df = _fetch_us_range_foreign(ticker, start_date, end_date)
        if df is not None and not df.empty:
            logger.info("[update_single_us] %s 成功 (%s ~ %s, 外盘源)", ticker, start_date, end_date)
            return df
        return None
    for fn, name in [(_fetch_us_range_yfinance, "yfinance"), (_fetch_us_range_akshare, "akshare")]:
        df = fn(ticker, start_date, end_date)
        if df is not None and not df.empty:
            logger.info("[update_single_us] %s 成功 (%s ~ %s, %s)", ticker, start_date, end_date, name)
            return df
    return None


def _find_gap_start(dates_series, target_ts, window_days=365, market="XNYS"):
    """在最近 window_days 天内用交易日历精确扫描缺口。
    返回最早需要补齐的起始日期（pd.Timestamp），若无缺口返回 None。
    """
    from trade_cal import missing_sessions
    window_start = target_ts - pd.Timedelta(days=window_days)
    recent = (dates_series[dates_series >= window_start]
              .sort_values().reset_index(drop=True))
    if len(recent) < 2:
        return None
    for i in range(len(recent) - 1):
        d1, d2 = recent.iloc[i], recent.iloc[i + 1]
        missed = missing_sessions(d1, d2, market)
        if missed:
            return missed[0]          # 返回第一个缺失交易日
    return None


def update_single_stock_us(ticker):
    """单只美股更新：无条件检测近一年缺口 + 补齐至今日 → 返回 bool"""
    target_date = _us_target_trading_day()
    target_ts = pd.Timestamp(target_date)
    slice_path = os.path.join(SLICES_DIR, f"{ticker}.parquet")

    existing = None
    fetch_start = None          # 最终需要拉取的起点

    if os.path.exists(slice_path):
        try:
            existing = _normalize_date(pd.read_parquet(slice_path))
            dates = existing["date"]
            latest_ts = pd.Timestamp(dates.max()).normalize()

            # 1. 扫描近一年内的历史缺口（无论今日数据是否存在）
            gap_start = _find_gap_start(dates, target_ts, market="XNYS")
            if gap_start is not None:
                fetch_start = gap_start

            # 2. 尾部未更新到今日
            if latest_ts < target_ts:
                tail_start = latest_ts + pd.Timedelta(days=1)
                if fetch_start is None or tail_start < fetch_start:
                    fetch_start = tail_start

            if fetch_start is None:
                logger.info("[update_single_us] %s 已是最新且无缺口，跳过", ticker)
                return True
        except Exception:
            fetch_start = pd.Timestamp("2010-01-01")
    else:
        fetch_start = pd.Timestamp("2010-01-01")

    start_str = fetch_start.strftime("%Y-%m-%d")
    logger.info("[update_single_us] 拉取 %s %s ~ %s...", ticker, start_str, target_date)
    new_df = _fetch_us_range(ticker, start_str, target_date)
    if new_df is None or new_df.empty:
        # 可能是节假日导致该区间无交易日，非错误
        logger.info("[update_single_us] %s 该区间无数据（节假日？），跳过", ticker)
        return True

    try:
        _write_us_slice(slice_path, existing, new_df)
        verify = _normalize_date(pd.read_parquet(slice_path))
        if verify["date"].max().normalize() < target_ts:
            logger.error("[update_single_us] %s 写入验证失败", ticker)
            return False
        logger.info("[update_single_us] %s 写入成功 (%s)", ticker, target_date)
        return True
    except Exception as e:
        logger.error("[update_single_us] %s 写入异常: %s", ticker, str(e)[:100])
        return False


def quarterly_backfill_update_us(pool_path=None, resume=True):
    """美股季度全量回填：逐切片补齐到目标交易日 → 重建宽表"""
    if pool_path is None:
        pool_path = POOL_FILE

    target_date = _us_target_trading_day()
    target_ts = pd.Timestamp(target_date)
    logger.info("美股季度回填 (目标: %s)", target_date)
    success = skipped = failed = 0

    if not os.path.exists(pool_path):
        logger.error("Pool not found: %s", pool_path)
        return
    with open(pool_path, "r", encoding="utf-8") as f:
        pool = json.load(f)
    tickers = [s["code"] for s in pool.get("stocks", [])]

    os.makedirs(SLICES_DIR, exist_ok=True)
    os.makedirs(os.path.dirname(US_DLQ_PATH), exist_ok=True)

    state = UpdateState(job="us_quarterly", target_date=target_date, total=len(tickers), resume=resume)
    if state.resumed:
        logger.info("从上次中断处续跑，已完成 %d/%d，跳过已完成部分", state.done_count, len(tickers))

    try:
        for i, ticker in enumerate(tickers, 1):
            if state.is_done(ticker):
                continue
            slice_path = os.path.join(SLICES_DIR, f"{ticker}.parquet")
            try:
                if os.path.exists(slice_path):
                    existing = _normalize_date(pd.read_parquet(slice_path))
                    latest = existing["date"].max().normalize()
                    if latest >= target_ts:
                        skipped += 1
                        state.mark(ticker, "skip")
                        continue
                    start_dt = (latest + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
                else:
                    existing = None
                    start_dt = (target_ts - pd.Timedelta(days=365)).strftime("%Y-%m-%d")

                new_df = None
                for fetcher, name in [
                    (lambda t=ticker, s=start_dt: _fetch_us_range_yfinance(t, s, target_date), "yfinance"),
                    (lambda t=ticker, s=start_dt: _fetch_us_range_akshare(t, s, target_date), "akshare"),
                ]:
                    new_df = fetcher()
                    if new_df is not None and not new_df.empty:
                        break

                if new_df is None or new_df.empty:
                    reason = f"所有源失败 ({start_dt}~{target_date})"
                    entry = json.dumps({"ticker": ticker, "reason": reason,
                                        "ts": datetime.datetime.now().isoformat()})
                    with open(US_DLQ_PATH, "a", encoding="utf-8") as f:
                        f.write(entry + "\n")
                    failed += 1
                    state.mark(ticker, "fail", reason=reason)
                else:
                    new_df = _normalize_date(new_df)
                    new_df = validate_schema(new_df, "us_stock", symbol=ticker, source="quarterly_backfill_us")
                    if new_df is None or new_df.empty:
                        reason = "数据被写盘防御拒绝（缺必需列）"
                        entry = json.dumps({"ticker": ticker, "reason": reason,
                                            "ts": datetime.datetime.now().isoformat()})
                        with open(US_DLQ_PATH, "a", encoding="utf-8") as f:
                            f.write(entry + "\n")
                        failed += 1
                        state.mark(ticker, "fail", reason=reason)
                        continue
                    if existing is not None:
                        combined = pd.concat([existing, new_df], ignore_index=True)
                    else:
                        combined = new_df
                    combined = combined.drop_duplicates(subset=["date"]).sort_values("date")
                    tmp = slice_path + ".tmp"
                    combined.to_parquet(tmp, engine="pyarrow", compression="snappy")
                    os.replace(tmp, slice_path)
                    success += 1
                    state.mark(ticker, "ok")
            except Exception as e:
                reason = str(e)[:100]
                entry = json.dumps({"ticker": ticker, "reason": reason,
                                    "ts": datetime.datetime.now().isoformat()})
                try:
                    with open(US_DLQ_PATH, "a", encoding="utf-8") as f:
                        f.write(entry + "\n")
                except Exception:
                    pass
                failed += 1
                state.mark(ticker, "fail", reason=reason)

            if i % 50 == 0:
                logger.info("进度: %d/%d (成功=%d, 跳过=%d, 失败=%d)", i, len(tickers), success, skipped, failed)

        logger.info("回填汇总: 成功=%d, 跳过=%d, 失败=%d", success, skipped, failed)
        from us.build import build_from_universe
        logger.info("从切片重建宽表...")
        build_from_universe(pool_path=pool_path, save_path=WIDE_PATH)
        logger.info("美股季度回填完成")
    except KeyboardInterrupt:
        state.finish(status="stopped", message="用户中断")
        raise
    except Exception as e:
        state.finish(status="failed", message=str(e)[:200])
        raise
    else:
        state.finish(status="done", message=f"成功={success} 跳过={skipped} 失败={failed}")


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="美股增量更新 (yfinance / xfinlink)")
    p.add_argument("--pool", help="股票池路径")
    p.add_argument("--source", choices=["tushare", "xfinlink", "yfinance", "akshare"], help="数据源 (覆盖环境变量 US_DATA_SOURCE)")
    p.add_argument("--single", metavar="TICKER", help="单只美股增量更新")
    p.add_argument("--quarterly-backfill", action="store_true", help="季度全量回填")
    p.add_argument("--no-resume", action="store_true", help="忽略断点续传 checkpoint，强制全量重跑")
    args = p.parse_args()
    if args.source:
        DATA_SOURCE = args.source
    if args.single:
        ok = update_single_stock_us(args.single)
        sys.exit(0 if ok else 1)
    elif args.quarterly_backfill:
        quarterly_backfill_update_us(pool_path=args.pool, resume=not args.no_resume)
    else:
        us_daily_update(pool_path=args.pool, resume=not args.no_resume)
