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
SLICES_DIR = os.path.join(ROOT, "quant_data", "us", "slices")
MANIFEST_PATH = os.path.join(ROOT, "quant_data", "us", "slice_manifest.json")
POOL_FILE = os.path.join(BASE_DIR, "stock_pool_filtered.json")
WIDE_PATH = os.path.join(BASE_DIR, "US_Daily_Close_Wide.parquet")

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


def _download_via_yfinance(tickers, period="5d"):
    """yfinance 批量下载 + 重试保护"""
    import yfinance as yf
    clean = [t.replace(".", "-") for t in tickers]
    for attempt in range(MAX_RETRIES):
        try:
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


def _download_via_akshare(tickers):
    """AKShare 新浪源美股日线 — 逐只下载，无需 VPN"""
    try:
        import akshare as ak
    except ImportError:
        logger.warning("akshare 未安装，跳过")
        return None
    import time as _time
    all_frames = []
    for i, tkr in enumerate(tickers):
        try:
            raw = ak.stock_us_daily(symbol=tkr, adjust="qfq")
            if raw is None or raw.empty:
                continue
            df = pd.DataFrame({
                "date": pd.to_datetime(raw["date"].values),
                "open": raw["open"].values.astype(float),
                "high": raw["high"].values.astype(float),
                "low": raw["low"].values.astype(float),
                "close": raw["close"].values.astype(float),
                "volume": raw["volume"].values.astype(float),
                "ticker": tkr,
            })
            all_frames.append(df)
            if (i + 1) % 10 == 0:
                _time.sleep(0.5)
        except Exception:
            pass
    if not all_frames:
        return None
    combined = pd.concat(all_frames, ignore_index=True)
    logger.info("akshare (Sina) 下载完成: %d 只, %d 行", combined["ticker"].nunique(), len(combined))
    return combined


def _merge_to_slices(data, pool_codes, clean_codes):
    """将下载数据按股票逐只合并到切片文件，并同步更新 slice_manifest.json"""
    updated = 0

    # 加载现有 manifest
    manifest = {}
    if os.path.exists(MANIFEST_PATH):
        try:
            with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
                manifest = json.load(f)
        except Exception:
            manifest = {}

    for i, sym in enumerate(pool_codes):
        csym = clean_codes[i]

        if isinstance(data, pd.DataFrame) and "ticker" in data.columns:
            sd = data[data["ticker"] == csym].copy()
            if sd.empty:
                continue
            keep = [c for c in ["date", "open", "high", "low", "close", "volume"] if c in sd.columns]
            sd = sd[keep].copy()
        else:
            if csym not in data.columns.get_level_values(0):
                continue
            sd = data[csym].reset_index()
            sd.columns = [c.lower() for c in sd.columns]

        sd = _normalize_date(sd)
        sd = sd.dropna(subset=["close"])
        if sd.empty:
            continue
        sd["symbol"] = sym

        fp = os.path.join(SLICES_DIR, f"{sym}.parquet")
        try:
            if os.path.exists(fp):
                existing = pd.read_parquet(fp)
                existing = _normalize_date(existing)
                sd = pd.concat([existing, sd], ignore_index=True)
            sd = sd.drop_duplicates(subset=["date"]).sort_values("date")
        except Exception as e:
            logger.warning("%s 读取切片失败: %s，跳过", sym, str(e)[:60])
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
        except Exception as e:
            logger.warning("%s 写入切片失败: %s", sym, str(e)[:60])

    logger.info("切片写入: %d/%d 只更新", updated, len(pool_codes))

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


def us_daily_update(pool_path=None):
    """增量更新：下载最新数据 → 写入切片 → 重建宽表"""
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

    clean_codes = [c.replace(".", "-") for c in pool_codes]
    os.makedirs(SLICES_DIR, exist_ok=True)

    logger.info("数据源: %s | 股票池: %d 只", DATA_SOURCE, len(pool_codes))

    # 多源链：yfinance → akshare (Sina, 无需VPN)；tushare/xfinlink 可通过环境变量 US_DATA_SOURCE 指定
    data = None
    if DATA_SOURCE == "tushare":
        data = _download_via_tushare(clean_codes)
        if data is None or data.empty:
            logger.warning("Tushare 失败，降级到 xfinlink")
            data = _download_via_xfinlink(clean_codes)
        if data is None or (isinstance(data, pd.DataFrame) and data.empty):
            logger.warning("xfinlink 失败，降级到 yfinance")
            data = _download_via_yfinance(clean_codes)
        if data is None or (isinstance(data, pd.DataFrame) and data.empty):
            logger.warning("yfinance 失败，降级到 akshare (Sina)")
            data = _download_via_akshare(clean_codes)
    elif DATA_SOURCE == "xfinlink":
        data = _download_via_xfinlink(clean_codes)
        if data is None or (isinstance(data, pd.DataFrame) and data.empty):
            logger.warning("xfinlink 失败，降级到 yfinance")
            data = _download_via_yfinance(clean_codes)
        if data is None or (isinstance(data, pd.DataFrame) and data.empty):
            logger.warning("yfinance 失败，降级到 akshare (Sina)")
            data = _download_via_akshare(clean_codes)
    else:
        data = _download_via_yfinance(clean_codes)
        if data is None or (isinstance(data, pd.DataFrame) and data.empty):
            logger.warning("yfinance 失败，降级到 akshare (Sina)")
            data = _download_via_akshare(clean_codes)

    if data is None or (isinstance(data, pd.DataFrame) and data.empty):
        logger.error("❌ 所有数据源均失败，终止更新")
        logger.error("请检查：1) 网络连接 2) API密钥配置 3) 数据源服务状态")
        return

    # P2: 交叉验证 — 抽样对比备用源
    _cross_validate_us(clean_codes, data)

    _merge_to_slices(data, pool_codes, clean_codes)

    from us.build import build_from_universe
    logger.info("从切片重建宽表...")
    build_from_universe(pool_path=pool_path, save_path=WIDE_PATH)
    logger.info("更新完成")


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="美股增量更新 (yfinance / xfinlink)")
    p.add_argument("--pool", help="股票池路径")
    p.add_argument("--source", choices=["tushare", "xfinlink", "yfinance", "akshare"], help="数据源 (覆盖环境变量 US_DATA_SOURCE)")
    args = p.parse_args()
    if args.source:
        DATA_SOURCE = args.source
    us_daily_update(pool_path=args.pool)
