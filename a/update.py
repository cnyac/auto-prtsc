"""日前增量更新 — 多数据源快照 → 从切片重建宽表"""
import pandas as pd
import duckdb
import datetime
import os
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from filelock import FileLock, Timeout
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from update_state import UpdateState
from slice_schema import validate_schema, evaluate_gap_batch

os.environ.pop("HTTP_PROXY", None)
os.environ.pop("HTTPS_PROXY", None)
os.environ.pop("http_proxy", None)
os.environ.pop("https_proxy", None)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE_DIR)

import config as _cfg
POOL_FILE = os.path.join(_cfg.A_DATA_DIR, "stock_pool_filtered.json")
SLICES_DIR = os.path.join(_cfg.QUANT_DATA, "slices")
LOCK_DIR = os.path.join(_cfg.QUANT_DATA, ".locks")
os.makedirs(LOCK_DIR, exist_ok=True)

# ---- 多数据源快照 ----

from config import TUSHARE_TOKEN


def _fetch_from_tushare():
    """Tushare Pro 全市场日线快照 → {code: {open,close,high,low,volume,amount}}
    单次返回当日全市场 ~5000 只 A 股，vol 从手→股(*100)，amount 从千元→元(*1000)"""
    import tushare as ts
    today_ymd = datetime.datetime.now().strftime("%Y%m%d")
    try:
        pro = ts.pro_api(TUSHARE_TOKEN)
        df = pro.daily(trade_date=today_ymd)
        if df is None or df.empty:
            return {}
        result = {}
        for _, r in df.iterrows():
            code = r["ts_code"].rsplit(".", 1)[0]
            close = float(r["close"])
            if close == 0:
                continue
            result[code] = {
                "open": float(r["open"]),
                "close": close,
                "high": float(r["high"]),
                "low": float(r["low"]),
                "volume": float(r["vol"]) * 100,       # 手 → 股
                "amount": float(r["amount"]) * 1000,   # 千元 → 元
            }
        return result
    except Exception as e:
        print(f"  Tushare 快照失败: {str(e)[:100]}")
        return {}


def _fetch_from_akshare():
    """东方财富 (akshare) 全市场快照 → {code: {open,close,high,low,volume,amount}}"""
    import akshare as ak
    df = ak.stock_zh_a_spot_em()
    df["代码"] = df["代码"].astype(str)
    result = {}
    for _, r in df.iterrows():
        code = r["代码"]
        close = float(r.get("最新价", 0))
        if close == 0:
            continue
        result[code] = {
            "open": float(r.get("今开", close)),
            "close": close,
            "high": float(r.get("最高", close)),
            "low": float(r.get("最低", close)),
            "volume": float(r.get("成交量", 0)) * 100,  # 手 → 股
            "amount": float(r.get("成交额", 0)) * 1000,  # 千元 → 元
        }
    return result


def _fetch_from_efinance():
    """efinance 全市场快照 (东方财富备用) → {code: {open,close,high,low,volume,amount}}"""
    import efinance as ef
    df = ef.stock.get_realtime_quotes()
    result = {}
    for _, r in df.iterrows():
        code = str(r.get("股票代码", "")).strip()
        if not code:
            continue
        close = float(r.get("最新价", 0))
        if close == 0:
            continue
        result[code] = {
            "open": float(r.get("今开", close)),
            "close": close,
            "high": float(r.get("最高", close)),
            "low": float(r.get("最低", close)),
            "volume": float(r.get("成交量", 0)) * 100,  # 手 → 股
            "amount": float(r.get("成交额", 0)) * 1000,  # 千元 → 元
        }
    return result


def _fetch_from_baostock(today_str):
    """baostock 逐股查询今日数据 → {code: {open,close,high,low,volume,amount}}"""
    import baostock as bs
    lg = bs.login()
    if lg.error_code != '0':
        print(f"  baostock 登录失败: {lg.error_msg}")
        return {}
    today_k = today_str.replace("-", "-")  # baostock format: YYYY-MM-DD
    result = {}
    # Only query stocks that already have slices (existing universe)
    if not os.path.isdir(SLICES_DIR):
        bs.logout()
        return {}
    existing = [f[:-8] for f in os.listdir(SLICES_DIR) if f.endswith(".parquet")]
    print(f"  baostock: 查询 {len(existing)} 只存量切片...")
    count = 0
    for code in existing:
        # baostock prefix: sh.600000 or sz.000001
        prefix = "sh" if code.startswith(("6", "9")) else "sz"
        sym = f"{prefix}.{code}"
        try:
            rs = bs.query_history_k_data_plus(
                sym, "date,open,close,high,low,volume,amount",
                start_date=today_str, end_date=today_str,
                frequency="d", adjustflag="3")
            if rs.error_code != '0':
                continue
            rows = []
            while rs.next():
                rows.append(rs.get_row_data())
            if not rows:
                continue
            row = rows[0]
            close = float(row[2]) if row[2] else 0
            if close == 0:
                continue
            result[code] = {
                "open": float(row[1]) if row[1] else close,
                "close": close,
                "high": float(row[3]) if row[3] else close,
                "low": float(row[4]) if row[4] else close,
                "volume": float(row[5]) if row[5] else 0,   # baostock vol 单位已是股
                "amount": float(row[6]) if row[6] else 0,   # baostock amount 单位已是元
            }
            count += 1
        except Exception:
            pass
        if count % 500 == 0 and count > 0:
            print(f"    {count}/{len(existing)}")
    bs.logout()
    return result


def _fetch_snapshot():
    """尝试多个数据源获取今日全市场快照，返回 {code: {open,close,high,low,volume,amount}}"""
    today_str = datetime.datetime.now().strftime("%Y-%m-%d")
    sources = [
        ("Tushare Pro (主力)", lambda: _fetch_from_tushare()),
        ("akshare (东方财富)", lambda: _fetch_from_akshare()),
        ("efinance (东方财富备用)", lambda: _fetch_from_efinance()),
        ("baostock (逐股查询)", lambda: _fetch_from_baostock(today_str)),
    ]
    for name, fetcher in sources:
        try:
            print(f"  尝试 {name}...")
            data = fetcher()
            if data:
                print(f"  成功: {name} 获取 {len(data)} 只")
                return data
            print(f"  {name}: 返回空数据")
        except Exception as e:
            print(f"  {name} 失败: {str(e)[:100]}")
    return None


def _sync_manifest_dates(manifest_path, date_updates, lock=None):
    """通用 manifest 日期同步：一次读-改-写，只更新 latest_date（和首次创建时的 earliest_date），
    不覆盖已有条目的其他字段（如指数的 name/code）。_meta 原样保留。

    date_updates: {symbol: (earliest_ymd, latest_ymd)}，earliest_ymd 仅在条目不存在时使用。
    """
    if not date_updates:
        return

    def _do_sync():
        try:
            with open(manifest_path, "r", encoding="utf-8") as f:
                manifest = json.load(f)
        except Exception:
            manifest = {}
        changed = 0
        for symbol, (earliest_ymd, latest_ymd) in date_updates.items():
            entry = manifest.get(symbol)
            if entry is None:
                entry = {"earliest_date": earliest_ymd}
            if entry.get("latest_date", "") != latest_ymd:
                entry["latest_date"] = latest_ymd
                changed += 1
            manifest[symbol] = entry
        if changed:
            if "_meta" in manifest:
                manifest["_meta"]["last_updated"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            tmp = manifest_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(manifest, f, indent=2, ensure_ascii=False)
            os.replace(tmp, manifest_path)
        return changed

    if lock is not None:
        try:
            with lock:
                return _do_sync()
        except Timeout:
            print(f"  警告: manifest 文件锁超时 ({manifest_path})，将在下次运行时重试")
            return 0
    else:
        return _do_sync()


# ---- 写盘防御：拒绝脏行 ----

def _reject_invalid_rows(df, source, date_col="日期"):
    """写入切片前的最后一道校验：剔除日期为 NaT 或 OHLC(开盘/收盘/最高/最低)全为 NaN 的行。

    背景：全库体检发现 262 个切片含"全空行"（日期 NaT，OHLCV 全 NaN），集中在
    2026-06-30/07-01 前后。已逐一审查 a/update.py 全部写盘路径（_write_snapshot_to_slices/
    _write_index_snapshot_to_slices/_write_a_slice/_batch_write_slices/
    quarterly_backfill_update 个股与指数两段/catch_up_update 指数段）：这些路径的
    "日期"字段均来自本地构造的可信字符串或已校验非空的 API 字段，静态审查下不会
    产生 NaT；也用子进程模拟过"写入中途被杀"，结果是产生无法读取的损坏 parquet
    （缺 magic bytes），而不是这种 schema 完整、仅个别行全空的文件，因此该假说已被
    排除。根因未能确凿复现，但不能因为"没找到"就不设防——只要这类行出现，就必须
    在写盘前拦截。

    只校验"即将写入的新数据"（new_df/new_row），不触碰 existing（已在盘的历史数据）：
    已存在的脏行是定位本次 bug 的证据，本函数不负责清理它们，清理是需要用户批准的
    独立数据修复动作。

    发现脏行一律打印完整告警（来源 + 行内容），绝不静默丢弃。
    """
    if df is None or len(df) == 0:
        return df
    ohlc_cols = [c for c in ("开盘", "收盘", "最高", "最低") if c in df.columns]
    if date_col in df.columns:
        date_bad = pd.to_datetime(df[date_col], errors="coerce").isna()
    else:
        date_bad = pd.Series(False, index=df.index)
    if ohlc_cols:
        ohlc_bad = df[ohlc_cols].isna().all(axis=1)
    else:
        ohlc_bad = pd.Series(False, index=df.index)
    bad_mask = date_bad | ohlc_bad
    n_bad = int(bad_mask.sum())
    if n_bad:
        print(f"  ⚠ [{source}] 拒绝写盘: {n_bad} 行脏数据（日期 NaT 或 OHLC 全 NaN），已剔除，不落盘:")
        for _, r in df[bad_mask].iterrows():
            print(f"    {r.to_dict()}")
        df = df[~bad_mask]
    return df


def _amplitude(r):
    """由 pro.daily 一行算振幅：(最高-最低)/昨收×100。

    昨收缺失或为 0（新股上市首日等）时返回 NaN——振幅在这些情形下本就无定义，
    不用 0.0 顶替（0 是"当日无波动"这个具体断言，与"未知"不是一回事）。
    """
    try:
        pre_close = float(r["pre_close"]) if pd.notna(r.get("pre_close")) else float("nan")
        if not pre_close > 0:
            return float("nan")
        return (float(r["high"]) - float(r["low"])) / pre_close * 100
    except (TypeError, ValueError, KeyError):
        return float("nan")


def _prescan_existing_last(codes, slices_dir, date_col="日期"):
    """轻量预扫描：只读日期列，返回 {code: existing_last_timestamp}（无切片/读取失败的
    code 不出现在结果里）。供断档护栏的批量评估用，不加载整个 DataFrame。"""
    out = {}
    for code in codes:
        fp = os.path.join(slices_dir, f"{code}.parquet")
        if not os.path.exists(fp):
            continue
        try:
            d = pd.read_parquet(fp, columns=[date_col])
            if not d.empty:
                out[code] = pd.to_datetime(d[date_col]).max()
        except Exception:
            continue
    return out


def _write_snapshot_to_slices(snapshot, state=None):
    """将快照数据写入各股票切片和 manifest。
    传入 state（UpdateState）时按 code 记录 checkpoint：已是最新→skip，
    数据被写盘防御拒绝/锁超时/写入异常/断档护栏拦截→fail（不确定是否需重试，
    不能标 skip 静默漏掉），成功写入→ok。
    """
    today_str = datetime.datetime.now().strftime("%Y-%m-%d")
    today_ymd = datetime.datetime.now().strftime("%Y%m%d")
    today_ts = pd.Timestamp(today_str)
    updated = skipped = 0

    # 断档护栏批量预评估：今天这一天的快照是"全市场单日快照"写入模式（现象B那次
    # 2109 只 SH 股票同时静默失败正是这个模式），个别标的续接处出现日历缺口，
    # 大概率是停牌恢复；一大片标的同时出现同样的缺口，才是真正的批量管道故障。
    existing_last_map = _prescan_existing_last(list(snapshot.keys()), SLICES_DIR)
    candidates = {code: (last, today_ts) for code, last in existing_last_map.items()}
    gapped, is_systemic = evaluate_gap_batch(candidates, market="XSHG")
    if is_systemic:
        sample = sorted(gapped)[:30]
        print(f"  ⚠⚠ [断档护栏] {len(gapped)}/{len(candidates)} 只标的续接处同时出现日历缺口，"
              f"占比/数量达到系统性阈值，疑似批量管道故障（参考现象B），本次全部拒绝写入: "
              f"{sample}{' ...' if len(gapped) > 30 else ''}")
    elif gapped:
        print(f"  [断档护栏] {len(gapped)} 只标的续接处出现日历缺口，占比低于系统性阈值，"
              f"判定为个别停牌恢复，正常放行写入")

    for code, row in snapshot.items():
        if state is not None and state.is_done(code):
            continue
        if is_systemic and code in gapped:
            skipped += 1
            if state is not None:
                state.mark(code, "fail", reason="断档护栏:疑似批量管道故障")
            continue
        fp = os.path.join(SLICES_DIR, f"{code}.parquet")

        # 使用文件锁保护写入
        lock_file = os.path.join(LOCK_DIR, f"{code}.lock")
        lock = FileLock(lock_file, timeout=10)

        try:
            with lock:
                if os.path.exists(fp):
                    existing = pd.read_parquet(fp)
                    if today_str in set(pd.to_datetime(existing["日期"]).dt.strftime("%Y-%m-%d")):
                        skipped += 1
                        if state is not None:
                            state.mark(code, "skip", reason="已是最新")
                        continue
                    new_row = pd.DataFrame([{"日期": today_str, "开盘": row["open"],
                                            "收盘": row["close"], "最高": row["high"],
                                            "最低": row["low"], "成交量": row["volume"],
                                            "成交额": row["amount"], "symbol": code}])
                    new_row = _reject_invalid_rows(new_row, f"daily_snapshot:{code}")
                    new_row = validate_schema(new_row, "a_stock", symbol=code, source="daily_snapshot")
                    if new_row is None or new_row.empty:
                        skipped += 1
                        if state is not None:
                            state.mark(code, "fail", reason="快照数据被写盘防御拒绝")
                        continue
                    combined = pd.concat([existing, new_row], ignore_index=True)
                    combined["日期"] = pd.to_datetime(combined["日期"])
                    combined = combined.drop_duplicates(subset=["日期"]).sort_values("日期")
                else:
                    new_row = pd.DataFrame([{"日期": today_str, "开盘": row["open"],
                                            "收盘": row["close"], "最高": row["high"],
                                            "最低": row["low"], "成交量": row["volume"],
                                            "成交额": row["amount"], "symbol": code}])
                    new_row = _reject_invalid_rows(new_row, f"daily_snapshot:{code}")
                    new_row = validate_schema(new_row, "a_stock", symbol=code, source="daily_snapshot")
                    if new_row is None or new_row.empty:
                        skipped += 1
                        if state is not None:
                            state.mark(code, "fail", reason="快照数据被写盘防御拒绝")
                        continue
                    combined = new_row
                    combined["日期"] = pd.to_datetime(combined["日期"])

                # 原子写入
                tmp = fp + ".tmp"
                combined.to_parquet(tmp, engine="pyarrow")
                os.replace(tmp, fp)
                updated += 1
                if state is not None:
                    state.mark(code, "ok")
        except Timeout:
            skipped += 1
            if state is not None:
                state.mark(code, "fail", reason="文件锁超时")
        except Exception as e:
            if state is not None:
                state.mark(code, "fail", reason=str(e)[:100])

    print(f"  快照写入: 更新 {updated} 只 | 已有/超时 {skipped} | 总计 {len(snapshot)}")

    # 更新 manifest（使用文件锁）
    manifest_path = os.path.join(_cfg.QUANT_DATA, "slice_manifest.json")
    manifest_lock_file = os.path.join(LOCK_DIR, "slice_manifest.lock")
    manifest_lock = FileLock(manifest_lock_file, timeout=10)

    try:
        with manifest_lock:
            try:
                with open(manifest_path, "r", encoding="utf-8") as f:
                    manifest = json.load(f)
            except Exception:
                manifest = {}
            changed = 0
            for code in snapshot:
                if code in manifest and manifest[code].get("latest_date", "") >= today_ymd:
                    continue
                entry = manifest.get(code, {"earliest_date": today_ymd})
                entry["latest_date"] = today_ymd
                manifest[code] = entry
                changed += 1
            if changed:
                with open(manifest_path, "w", encoding="utf-8") as f:
                    json.dump(manifest, f, indent=2)
    except Timeout:
        print("  警告: manifest 文件锁超时，将在下次运行时重试")


def _merge_to_universe():
    """从所有切片合并全市场 Universe 文件"""
    print("  合并切片到 Universe...")
    try:
        slices_glob = os.path.join(SLICES_DIR, "*.parquet").replace("\\", "/")
        final_file = os.path.join(_cfg.QUANT_DATA, "A_Share_Universe.parquet")
        con = duckdb.connect()
        result = con.execute(f"""
            SELECT * EXCLUDE ("成交额"),
                CAST("成交额" AS DOUBLE) AS "成交额",
                CAST("成交额" AS DOUBLE) / 100000000.0 AS "成交额_亿",
                CASE WHEN COUNT(*) OVER (
                    PARTITION BY symbol ORDER BY "日期"
                    ROWS BETWEEN 19 PRECEDING AND CURRENT ROW
                ) >= 10
                THEN AVG(CAST("成交额" AS DOUBLE) / 100000000.0) OVER (
                    PARTITION BY symbol ORDER BY "日期"
                    ROWS BETWEEN 19 PRECEDING AND CURRENT ROW
                ) END AS "MA20_成交额",
                CASE WHEN COUNT(*) OVER (
                    PARTITION BY symbol ORDER BY "日期"
                    ROWS BETWEEN 59 PRECEDING AND CURRENT ROW
                ) >= 30
                THEN AVG(CAST("成交额" AS DOUBLE) / 100000000.0) OVER (
                    PARTITION BY symbol ORDER BY "日期"
                    ROWS BETWEEN 59 PRECEDING AND CURRENT ROW
                ) END AS "MA60_成交额"
            FROM read_parquet('{slices_glob}', union_by_name=true)
            WHERE "日期" IS NOT NULL
            ORDER BY symbol, "日期"
        """)
        market_df = result.df()
        if not market_df.empty:
            tmp = final_file + ".tmp"
            market_df.to_parquet(tmp, engine="pyarrow")
            os.replace(tmp, final_file)
            print(f"  Universe 已更新: {market_df.shape}")
    except Exception as e:
        print(f"  Universe 合并失败: {e}")


# ---- 指数快照更新 ----

INDEX_SLICES_DIR = os.path.join(_cfg.QUANT_DATA, "index_slices")
INDEX_MANIFEST_PATH = os.path.join(_cfg.QUANT_DATA, "index_slice_manifest.json")


def _index_ts_codes(symbol):
    """指数切片裸名 → 依次尝试的 Tushare ts_code 列表。

    sh000001 → ['000001.SH', '000001.CSI']；sz399006 → ['399006.SZ', '399006.CSI']
    980017.CNI → ['980017.CNI', '980017.SZ']

    ⚠ Tushare 的指数按 market 裂成多个命名空间，同一只指数只在其中一个下有行情，
    而切片文件名是历史遗留的单一形式，对不上就**静默停更**（查恒返回空 → 每次
    记 fail 但没人看）。两处已知的裂口，都只能在取数侧兜底，不能改文件名：

    1. 国证：一部分只在 CNI 下（980026/980029/980031/980033/980043/980059/
       980071/980086/980111/980112），另一部分只在 SZSE 下（980016/980017/
       980018/980022/980027/980030），国证官网两批都认。切片名统一 `.CNI`
       —— 通达信只认这个形式（`tdx_fetchers.to_tdx_code` 原样透传，改成
       sz98xxxx 会让 TDX 管道取不到数）。2026-07 起冻结整整一个月才被发现。

    2. 中证：`sh`/`sz` 前缀的切片里混着一批实际属于 CSI 命名空间的中证指数
       （sh0008xx 资源/风格系 14 只、sh930xxx CS 行业系 16 只、sz931800），
       查 `000801.SH` / `930651.SH` / `931800.SZ` 恒空，真身是 `.CSI`。
       这批**冻结在 2024-01-08（sz931800 更早，2022-07-08）**，2026-08-13 发现。

    对 sh/sz 一律追加 `.CSI` 而不做代码白名单，依据是两个命名空间**结构性不相交**：
    2026-08-13 实测 `index_basic` SSE+SZSE 共 693 只、CSI 共 8000 只，裸 6 位代码
    交集为 **0** —— 不存在"同一代码在两处是不同指数"的情形，故兜底不会张冠李戴。
    额外请求只在第一候选返回空时才发（见 `_index_daily_try` 的短路），正常交易日
    健康指数不会多打一次。**若哪天交集不再为 0，这条 blanket 兜底就必须改回白名单。**
    """
    symbol = str(symbol)
    if symbol[:2] in ("sh", "sz"):
        code = symbol[2:]
        return [f"{code}.{symbol[:2].upper()}", f"{code}.CSI"]
    if symbol.upper().endswith(".CNI"):
        return [symbol, symbol[:-4] + ".SZ"]
    return [symbol]


def _index_daily_try(pro, symbol, **kwargs):
    """按 _index_ts_codes 的顺序调 pro.index_daily，返回第一个非空结果。
    全部为空则返回 None（调用方语义不变：空 == 无数据）。"""
    df = None
    for ts_code in _index_ts_codes(symbol):
        df = pro.index_daily(ts_code=ts_code, **kwargs)
        if df is not None and not df.empty:
            return df
    return df


def _fetch_index_snapshot_from_tushare():
    """Tushare Pro 指数日线快照 → {symbol: {open,close,high,low,volume,amount}}
    优先使用rt_idx_k实时接口，回退到index_daily历史接口"""
    import tushare as ts
    today_ymd = datetime.datetime.now().strftime("%Y%m%d")

    try:
        pro = ts.pro_api(TUSHARE_TOKEN)
        result = {}

        # 方法1: 尝试使用rt_idx_k实时接口（需要单独权限）
        try:
            # 获取上交所所有指数
            df_sh = pro.rt_idx_k(ts_code='0*.SH')
            if df_sh is not None and not df_sh.empty:
                for _, r in df_sh.iterrows():
                    ts_code = r["ts_code"]
                    code = ts_code.split(".")[0]
                    close = float(r["close"])
                    if close == 0:
                        continue
                    symbol = f"sh{code}"
                    result[symbol] = {
                        "open": float(r["open"]),
                        "close": close,
                        "high": float(r["high"]),
                        "low": float(r["low"]),
                        "volume": float(r["vol"]),
                        "amount": float(r["amount"]),  # rt_idx_k返回的是元，不需要转换
                    }

            # 获取深交所所有指数
            df_sz = pro.rt_idx_k(ts_code='3*.SZ')
            if df_sz is not None and not df_sz.empty:
                for _, r in df_sz.iterrows():
                    ts_code = r["ts_code"]
                    code = ts_code.split(".")[0]
                    close = float(r["close"])
                    if close == 0:
                        continue
                    symbol = f"sz{code}"
                    result[symbol] = {
                        "open": float(r["open"]),
                        "close": close,
                        "high": float(r["high"]),
                        "low": float(r["low"]),
                        "volume": float(r["vol"]),
                        "amount": float(r["amount"]),  # rt_idx_k返回的是元，不需要转换
                    }

            if result:
                return result
        except Exception as e:
            print(f"  rt_idx_k接口失败: {str(e)[:80]}")

        # 方法2: 回退到index_daily接口（需要逐个查询已有切片）
        if not os.path.isdir(INDEX_SLICES_DIR):
            return {}
        existing_indices = [f[:-8] for f in os.listdir(INDEX_SLICES_DIR) if f.endswith(".parquet")]
        if not existing_indices:
            return {}

        print(f"  回退到index_daily接口，查询 {len(existing_indices)} 只指数...")
        for symbol in existing_indices:
            try:
                # ts_code 由 _index_ts_codes 决定（国证 .CNI 会再试 .SZ，见该函数注释）
                df = _index_daily_try(pro, symbol, trade_date=today_ymd)
                if df is None or df.empty:
                    continue

                r = df.iloc[0]
                close = float(r["close"])
                if close == 0:
                    continue

                result[symbol] = {
                    "open": float(r["open"]),
                    "close": close,
                    "high": float(r["high"]),
                    "low": float(r["low"]),
                    "volume": float(r["vol"]),    # 与 rt_idx_k 同单位，不做转换
                    "amount": float(r["amount"]), # 与 rt_idx_k 同单位，不做转换
                }
            except Exception:
                continue

        return result
    except Exception as e:
        print(f"  Tushare 指数快照失败: {str(e)[:100]}")
        return {}


def _fetch_index_snapshot_from_akshare():
    """东方财富指数实时快照 → {symbol: {open,close,high,low,volume,amount}}"""
    import akshare as ak
    try:
        df = ak.stock_zh_index_spot_em()
        result = {}
        for _, r in df.iterrows():
            code = str(r.get("代码", "")).strip()
            if not code:
                continue
            close = float(r.get("最新价", 0))
            if close == 0:
                continue
            prefix = "sh" if code.startswith("0") else "sz"
            symbol = f"{prefix}{code}"
            result[symbol] = {
                "open": float(r.get("今开", close)),
                "close": close,
                "high": float(r.get("最高", close)),
                "low": float(r.get("最低", close)),
                "volume": float(r.get("成交量", 0)),
                "amount": float(r.get("成交额", 0)),
            }
        return result
    except Exception as e:
        print(f"  akshare 指数快照失败: {str(e)[:100]}")
        return {}


def _fetch_index_snapshot():
    """尝试多个数据源获取指数快照"""
    sources = [
        ("Tushare Pro (主力)", _fetch_index_snapshot_from_tushare),
        ("akshare (东方财富)", _fetch_index_snapshot_from_akshare),
    ]
    for name, fetcher in sources:
        try:
            print(f"  尝试 {name}...")
            data = fetcher()
            if data:
                print(f"  成功: {name} 获取 {len(data)} 只指数")
                return data
            print(f"  {name}: 返回空数据")
        except Exception as e:
            print(f"  {name} 失败: {str(e)[:100]}")
    return None


def _write_index_snapshot_to_slices(snapshot, state=None):
    """将指数快照写入 index_slices 并更新 manifest。
    传入 state 时按 symbol 记录 checkpoint（语义同 _write_snapshot_to_slices）。
    """
    today_str = datetime.datetime.now().strftime("%Y-%m-%d")
    today_ymd = datetime.datetime.now().strftime("%Y%m%d")
    today_ts = pd.Timestamp(today_str)
    updated = skipped = 0
    written = []          # 实际落盘成功的 symbol —— manifest 只认这一份，见下方注释

    os.makedirs(INDEX_SLICES_DIR, exist_ok=True)

    # 断档护栏批量预评估（同 _write_snapshot_to_slices 的思路；指数极少停牌，
    # 但同样是"全市场单日快照"写入模式，同一批量管道故障风险需要同样的保护）。
    existing_last_map = _prescan_existing_last(list(snapshot.keys()), INDEX_SLICES_DIR)
    idx_candidates = {sym: (last, today_ts) for sym, last in existing_last_map.items()}
    idx_gapped, idx_is_systemic = evaluate_gap_batch(idx_candidates, market="XSHG")
    if idx_is_systemic:
        sample = sorted(idx_gapped)[:30]
        print(f"  ⚠⚠ [断档护栏] {len(idx_gapped)}/{len(idx_candidates)} 只指数续接处同时出现日历缺口，"
              f"疑似批量管道故障，本次全部拒绝写入: {sample}{' ...' if len(idx_gapped) > 30 else ''}")
    elif idx_gapped:
        print(f"  [断档护栏] {len(idx_gapped)} 只指数续接处出现日历缺口，占比低于系统性阈值，正常放行写入")

    for symbol, row in snapshot.items():
        if state is not None and state.is_done(symbol):
            continue
        if idx_is_systemic and symbol in idx_gapped:
            skipped += 1
            if state is not None:
                state.mark(symbol, "fail", reason="断档护栏:疑似批量管道故障")
            continue
        fp = os.path.join(INDEX_SLICES_DIR, f"{symbol}.parquet")
        try:
            if os.path.exists(fp):
                existing = pd.read_parquet(fp)
                existing_dates = set(pd.to_datetime(existing["日期"]).dt.strftime("%Y-%m-%d"))
                if today_str in existing_dates:
                    skipped += 1
                    if state is not None:
                        state.mark(symbol, "skip", reason="已是最新")
                    continue
                new_row = pd.DataFrame([{"日期": today_str, "开盘": row["open"],
                                        "收盘": row["close"], "最高": row["high"],
                                        "最低": row["low"], "成交量": row["volume"],
                                        "成交额": row["amount"], "symbol": symbol}])
                new_row = _reject_invalid_rows(new_row, f"index_snapshot:{symbol}")
                new_row = validate_schema(new_row, "a_index_etf", symbol=symbol, source="index_snapshot")
                if new_row is None or new_row.empty:
                    skipped += 1
                    if state is not None:
                        state.mark(symbol, "fail", reason="快照数据被写盘防御拒绝")
                    continue
                combined = pd.concat([existing, new_row], ignore_index=True)
                combined["日期"] = pd.to_datetime(combined["日期"])
                combined = combined.drop_duplicates(subset=["日期"]).sort_values("日期")
            else:
                # 没有历史切片的跳过（指数尚未爬取历史数据，确认无需重做）
                skipped += 1
                if state is not None:
                    state.mark(symbol, "skip", reason="无历史切片")
                continue
            tmp = fp + ".tmp"
            combined.to_parquet(tmp, engine="pyarrow")
            os.replace(tmp, fp)
            updated += 1
            written.append(symbol)
            if state is not None:
                state.mark(symbol, "ok")
        except Exception as e:
            if state is not None:
                state.mark(symbol, "fail", reason=str(e)[:100])

    print(f"  指数快照写入: 更新 {updated} 只 | 已有/无切片 {skipped} | 总计 {len(snapshot)}")

    # 更新 manifest
    try:
        with open(INDEX_MANIFEST_PATH, "r", encoding="utf-8") as f:
            manifest = json.load(f)
    except Exception:
        manifest = {}
    changed = 0
    # ⚠ 只遍历 written（真的落盘了的），不是整个 snapshot。
    # 快照里包含大量库内没有切片的指数（上面走 "无历史切片" 分支 continue 掉了），
    # 之前这里遍历 snapshot，会给它们凭空造出只有日期、没有 name/code、
    # 磁盘上也没有对应文件的幽灵条目 —— 库里那 22 条 20260508~20260511 的空壳就是这么来的，
    # 它们会进搜索下拉，选中后必然报"数据不存在"。详见 docs/数据待办.md 第 6.3 条。
    for symbol in written:
        if symbol in manifest and manifest[symbol].get("latest_date", "") >= today_ymd:
            continue
        entry = manifest.get(symbol, {"earliest_date": today_ymd})
        entry["latest_date"] = today_ymd
        manifest[symbol] = entry
        changed += 1
    if changed:
        with open(INDEX_MANIFEST_PATH, "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2)


def _cross_validate(snapshot, sample_n=5):
    """P2: 抽样交叉验证 — Tushare vs AKShare 收盘价对比"""
    import random
    codes = [c for c in snapshot if len(c) == 6 and c[0] in ("0", "3", "6")]
    if len(codes) < sample_n:
        return
    sample = random.sample(codes, sample_n)
    try:
        import akshare as ak
        df = ak.stock_zh_a_spot_em()
        df["代码"] = df["代码"].astype(str)
        ak_map = {}
        for _, r in df.iterrows():
            ak_map[r["代码"]] = float(r.get("最新价", 0))
        for code in sample:
            ts_close = snapshot[code]["close"]
            ak_close = ak_map.get(code, 0)
            if ak_close and ts_close:
                diff_pct = abs(ts_close - ak_close) / ts_close * 100
                if diff_pct > 0.5:
                    print(f"  ⚠ 交叉验证偏差: {code} Tushare={ts_close:.2f} AKShare={ak_close:.2f} ({diff_pct:.2f}%)")
        print(f"  交叉验证完成: 抽样 {len(sample)} 只")
    except Exception as e:
        print(f"  交叉验证失败: {str(e)[:80]}")


def daily_incremental_update(parquet_path=None, pool_path=None, resume=True):
    """增量更新：多数据源快照 → 写入切片 → 重建池子宽表。

    checkpoint job="a_daily"：目标就是"今天"，每只标的按快照写入结果记 ok/skip/fail
    （见 _write_snapshot_to_slices / _write_index_snapshot_to_slices 的 state 参数）。
    此路径一次只拉一天的全市场快照、耗时通常 <2 分钟，续跑的价值主要是观测/中断标记，
    而非省时间——resume=False 时不会复用旧进度，仍会重新走一遍（快照写入本身按
    "今日日期是否已在切片中"天然幂等，重跑不会重复写入）。
    """
    if parquet_path is None:
        parquet_path = os.path.join(BASE_DIR, "A_Share_Daily_Close_Wide.parquet")
    if pool_path is None:
        pool_path = POOL_FILE

    target_date = datetime.datetime.now().strftime("%Y-%m-%d")
    st = UpdateState(job="a_daily", target_date=target_date, total=0, resume=resume)
    if st.resumed:
        print(f"  续跑: 目标日期 {target_date} 已有进度，已完成 {st.done_count} 个标的，将跳过重复处理")

    print("\n--- 快照更新切片 (多数据源) ---")
    snapshot = _fetch_snapshot()
    if snapshot:
        st.set_phase("写入个股快照切片", total=len(snapshot))
        _write_snapshot_to_slices(snapshot, state=st)
        _merge_to_universe()
        _cross_validate(snapshot)
    else:
        print("❌ 错误：所有数据源均失败，无法更新数据", file=sys.stderr)
        print("请检查：1) 网络连接 2) API密钥配置 3) 数据源服务状态", file=sys.stderr)
        # 不退出，继续尝试指数更新
        print("跳过股票快照更新，继续尝试指数更新...")

    print("\n--- 快照更新指数切片 ---")
    idx_snapshot = _fetch_index_snapshot()
    if idx_snapshot:
        st.set_phase("写入指数快照切片", total=st.total + len(idx_snapshot))
        _write_index_snapshot_to_slices(idx_snapshot, state=st)
    else:
        print("指数快照失败，跳过")

    from a.build import build_from_universe
    print("\n从切片重建宽表 (pool only)...")
    build_from_universe(pool_path=pool_path, save_path=parquet_path)
    st.finish(status="done", message="增量更新完成")
    print("增量更新完成。")


# ---- 单只更新 & 季度回填 ----

DLQ_PATH = os.path.join(_cfg.QUANT_DATA, "quarterly_backfill_dlq.jsonl")


def _target_trading_day():
    """盘中保护：15:30 前返回上一交易日，之后返回今日(若为交易日)否则上一交易日。
    使用 exchange-calendars 的 XSHG 精确日历（覆盖节假日），不做土法 weekday 判断。
    """
    from trade_cal import is_trading_day
    try:
        now = datetime.datetime.now()
        cutoff = now.replace(hour=15, minute=30, second=0, microsecond=0)
        t = now.date() if now >= cutoff else now.date() - datetime.timedelta(days=1)
        while not is_trading_day(t, "XSHG"):
            t -= datetime.timedelta(days=1)
        return t.strftime("%Y-%m-%d")
    except Exception as e:
        raise RuntimeError(
            f"交易日历不可用，无法确定目标交易日：{e}。"
            f"请执行 pip install -U exchange-calendars 后重试。"
        ) from e


def _fetch_single_from_tushare(code, target_date, is_index=False):
    """Tushare 单股/指数日线 → dict 或 None"""
    import tushare as ts
    try:
        pro = ts.pro_api(TUSHARE_TOKEN)
        date_ymd = target_date.replace("-", "")
        if is_index:
            df = _index_daily_try(pro, code, start_date=date_ymd, end_date=date_ymd)
        else:
            prefix = "SH" if code.startswith(("6", "9")) else "SZ"
            ts_code = f"{code}.{prefix}"
            df = pro.daily(ts_code=ts_code, start_date=date_ymd, end_date=date_ymd)
        if df is None or df.empty:
            return None
        r = df.iloc[0]
        close = float(r["close"])
        if close == 0:
            return None
        vol = float(r["vol"])
        amt = float(r["amount"])
        return {
            "open": float(r["open"]),
            "close": close,
            "high": float(r["high"]),
            "low": float(r["low"]),
            "volume": vol if is_index else vol * 100,
            "amount": amt if is_index else amt * 1000,
        }
    except Exception as e:
        print(f"  [update_single] Tushare 失败 ({code}): {str(e)[:80]}")
        return None


def _fetch_single_from_baostock(code, target_date):
    """baostock 单股日线 → dict 或 None（仅股票）"""
    import baostock as bs
    try:
        lg = bs.login()
        if lg.error_code != '0':
            return None
        prefix = "sh" if code.startswith(("6", "9")) else "sz"
        rs = bs.query_history_k_data_plus(
            f"{prefix}.{code}", "date,open,close,high,low,volume,amount",
            start_date=target_date, end_date=target_date,
            frequency="d", adjustflag="3")
        bs.logout()
        if rs.error_code != '0':
            return None
        rows = []
        while rs.next():
            rows.append(rs.get_row_data())
        if not rows:
            return None
        row = rows[0]
        close = float(row[2]) if row[2] else 0
        if close == 0:
            return None
        return {
            "open": float(row[1]) if row[1] else close,
            "close": close,
            "high": float(row[3]) if row[3] else close,
            "low": float(row[4]) if row[4] else close,
            "volume": float(row[5]) if row[5] else 0,   # baostock vol 单位已是股
            "amount": float(row[6]) if row[6] else 0,   # baostock amount 单位已是元
        }
    except Exception as e:
        print(f"  [update_single] baostock 失败 ({code}): {str(e)[:80]}")
        return None


def _fetch_single_from_akshare(code, target_date):
    """akshare 单股日线 → dict 或 None"""
    import akshare as ak
    try:
        date_ymd = target_date.replace("-", "")
        # 不复权，与库内既有口径（Tushare 不复权）一致
        df = ak.stock_zh_a_hist(symbol=code, start_date=date_ymd, end_date=date_ymd,
                                adjust="")
        if df is None or df.empty:
            return None
        r = df.iloc[0]
        close = float(r.get("收盘", 0))
        if close == 0:
            return None
        return {
            "open": float(r.get("开盘", close)),
            "close": close,
            "high": float(r.get("最高", close)),
            "low": float(r.get("最低", close)),
            "volume": float(r.get("成交量", 0)) * 100,
            "amount": float(r.get("成交额", 0)),
        }
    except Exception as e:
        print(f"  [update_single] akshare 失败 ({code}): {str(e)[:80]}")
        return None


def _write_a_slice(slice_path, existing, new_df, symbol=None, is_index=False):
    """合并新旧数据并原子写入切片，返回合并后的 DataFrame。
    传入 symbol 时同步更新对应 manifest（个股→slice_manifest.json，指数→index_slice_manifest.json）。
    """
    new_df["日期"] = pd.to_datetime(new_df["日期"])
    new_df = _reject_invalid_rows(new_df, f"write_a_slice:{symbol or os.path.basename(slice_path)}")
    kind = "a_index_etf" if is_index else "a_stock"
    new_df = validate_schema(new_df, kind, symbol=symbol, source="write_a_slice")
    if new_df is None:
        # 缺必需列被拒绝，视同"清洗后无有效数据"：existing 为 None 时无事可做，
        # 直接报错；existing 存在时退化为空表，交给下面的 concat（不新增任何行）。
        new_df = pd.DataFrame(columns=(existing.columns if existing is not None else ["日期"]))
    if new_df.empty and existing is None:
        raise ValueError("清洗后无有效数据可写入（新数据全部被写盘防御拒绝）")
    combined = (pd.concat([existing, new_df], ignore_index=True)
                if existing is not None else new_df)
    combined["日期"] = pd.to_datetime(combined["日期"])
    combined = combined.drop_duplicates(subset=["日期"]).sort_values("日期")
    os.makedirs(os.path.dirname(slice_path), exist_ok=True)
    tmp = slice_path + ".tmp"
    combined.to_parquet(tmp, engine="pyarrow")
    os.replace(tmp, slice_path)

    if symbol is not None:
        earliest_ymd = combined["日期"].min().strftime("%Y%m%d")
        latest_ymd = combined["日期"].max().strftime("%Y%m%d")
        manifest_path = INDEX_MANIFEST_PATH if is_index else os.path.join(_cfg.QUANT_DATA, "slice_manifest.json")
        lock = None
        if not is_index:
            lock = FileLock(os.path.join(LOCK_DIR, "slice_manifest.lock"), timeout=10)
        _sync_manifest_dates(manifest_path, {symbol: (earliest_ymd, latest_ymd)}, lock=lock)

    return combined


def _fetch_a_range(code, start_date, end_date, is_index=False):
    """A股区间日线：多源兜底 → DataFrame 或 None。索引只走 Tushare。"""
    if is_index:
        return _fetch_range_from_tushare(code, start_date, end_date, is_index=True)
    for fn, name in [
        (lambda: _fetch_range_from_tushare(code, start_date, end_date), "Tushare"),
        (lambda: _fetch_range_from_baostock(code, start_date, end_date), "baostock"),
        (lambda: _fetch_range_from_akshare(code, start_date, end_date), "akshare"),
    ]:
        df = fn()
        if df is not None and not df.empty:
            print(f"  [update_single] {code} 成功 ({name}, {start_date} ~ {end_date})")
            return df
    return None


def update_single_stock(code, slices_dir=None):
    """单只股票/指数更新：无条件检测近一年缺口 + 补齐至今日 → 返回 bool。
    不重建宽表（engine 走切片读目标，宽表季度回填时统一重建）。
    """
    from us.update import _find_gap_start   # 复用同一缺口检测逻辑

    if slices_dir is None:
        slices_dir = SLICES_DIR
    target_date = _target_trading_day()
    target_date_ymd = target_date.replace("-", "")
    target_ts = pd.Timestamp(target_date)

    # 930xxx 中证行业指数：裸数字传入时规范化为 sh 前缀，走 is_index 分支
    if len(code) == 6 and code.isdigit() and code.startswith("930"):
        code = f"sh{code}"

    is_index = code.startswith(("sh", "sz")) or "." in code
    slice_path = (os.path.join(INDEX_SLICES_DIR, f"{code}.parquet") if is_index
                  else os.path.join(slices_dir, f"{code}.parquet"))

    existing = None
    fetch_start = None

    if os.path.exists(slice_path):
        try:
            existing = pd.read_parquet(slice_path)
            dates = pd.to_datetime(existing["日期"])
            latest_ts = dates.max()

            # 1. 扫描近一年历史缺口（无论今日数据是否存在）
            gap_start = _find_gap_start(dates, target_ts, market="XSHG")
            if gap_start is not None:
                fetch_start = gap_start

            # 2. 尾部未更新到今日
            if latest_ts.normalize() < target_ts.normalize():
                tail_start = latest_ts.normalize() + pd.Timedelta(days=1)
                if fetch_start is None or tail_start < fetch_start:
                    fetch_start = tail_start

            if fetch_start is None:
                print(f"  [update_single] {code} 已是最新且无缺口，跳过")
                return True
        except Exception:
            fetch_start = pd.Timestamp("2010-01-01")
    else:
        fetch_start = pd.Timestamp("2010-01-01")

    start_str = fetch_start.strftime("%Y-%m-%d")
    print(f"  [update_single] 拉取 {code} {start_str} ~ {target_date}...")
    new_df = _fetch_a_range(code, start_str, target_date, is_index)

    if new_df is None or new_df.empty:
        # 节假日等无交易日，不视为失败
        print(f"  [update_single] {code} 该区间无数据（节假日？），跳过")
        return True

    try:
        combined = _write_a_slice(slice_path, existing, new_df, symbol=code, is_index=is_index)
        written = set(pd.to_datetime(combined["日期"]).dt.strftime("%Y%m%d"))
        if target_date_ymd not in written:
            print(f"  [update_single] {code} 写入验证失败")
            return False
        print(f"  [update_single] {code} 写入成功 ({target_date})")
        return True
    except Exception as e:
        print(f"  [update_single] {code} 写入异常: {str(e)[:100]}")
        return False


def _write_dlq(code, reason):
    entry = json.dumps({"code": code, "reason": reason,
                        "ts": datetime.datetime.now().isoformat()}, ensure_ascii=False)
    try:
        with open(DLQ_PATH, "a", encoding="utf-8") as f:
            f.write(entry + "\n")
    except Exception:
        pass


def _fetch_range_from_tushare(code, start_str, end_str, is_index=False):
    """Tushare 区间日线 → DataFrame 或 None"""
    import tushare as ts
    try:
        pro = ts.pro_api(TUSHARE_TOKEN)
        s, e = start_str.replace("-", ""), end_str.replace("-", "")
        if is_index:
            df = _index_daily_try(pro, code, start_date=s, end_date=e)
        else:
            prefix = "SH" if code.startswith(("6", "9")) else "SZ"
            df = pro.daily(ts_code=f"{code}.{prefix}", start_date=s, end_date=e)
        if df is None or df.empty:
            return None
        rows = []
        for _, r in df.iterrows():
            close = float(r["close"])
            if close == 0:
                continue
            vol, amt = float(r["vol"]), float(r["amount"])
            rows.append({
                "日期": pd.to_datetime(str(r["trade_date"])),
                "开盘": float(r["open"]), "收盘": close,
                "最高": float(r["high"]), "最低": float(r["low"]),
                "成交量": vol if is_index else vol * 100,
                "成交额": amt if is_index else amt * 1000,
                "symbol": code,
            })
        return pd.DataFrame(rows) if rows else None
    except Exception as e:
        print(f"  [backfill] Tushare 区间失败 ({code}): {str(e)[:80]}")
        return None


def _fetch_range_from_baostock_session(code, start_str, end_str):
    """baostock 区间日线（复用已登录 session）→ DataFrame 或 None"""
    import baostock as bs
    prefix = "sh" if code.startswith(("6", "9")) else "sz"
    try:
        rs = bs.query_history_k_data_plus(
            f"{prefix}.{code}", "date,open,close,high,low,volume,amount",
            start_date=start_str, end_date=end_str,
            frequency="d", adjustflag="3")
        if rs.error_code != '0':
            return None
        rows = []
        while rs.next():
            row = rs.get_row_data()
            close = float(row[2]) if row[2] else 0
            if close == 0:
                continue
            rows.append({
                "日期": pd.to_datetime(row[0]),
                "开盘": float(row[1]) if row[1] else close,
                "收盘": close,
                "最高": float(row[3]) if row[3] else close,
                "最低": float(row[4]) if row[4] else close,
                "成交量": float(row[5]) if row[5] else 0,   # baostock vol 单位已是股
                "成交额": float(row[6]) if row[6] else 0,   # baostock amount 单位已是元
                "symbol": code,
            })
        return pd.DataFrame(rows) if rows else None
    except Exception as e:
        print(f"  [backfill] baostock session 失败 ({code}): {str(e)[:80]}")
        return None


def _fetch_range_from_akshare(code, start_str, end_str):
    """akshare 区间日线 → DataFrame 或 None"""
    import akshare as ak
    try:
        # 不复权，与库内既有口径（Tushare 不复权）一致，已实测 adjust="" 与 Tushare 基准逐日吻合
        df = ak.stock_zh_a_hist(symbol=code,
                                start_date=start_str.replace("-", ""),
                                end_date=end_str.replace("-", ""),
                                adjust="")
        if df is None or df.empty:
            return None
        rows = []
        for _, r in df.iterrows():
            close = float(r.get("收盘", 0))
            if close == 0:
                continue
            rows.append({
                "日期": pd.to_datetime(str(r.get("日期", ""))),
                "开盘": float(r.get("开盘", close)),
                "收盘": close,
                "最高": float(r.get("最高", close)),
                "最低": float(r.get("最低", close)),
                "成交量": float(r.get("成交量", 0)) * 100,
                "成交额": float(r.get("成交额", 0)),
                "symbol": code,
            })
        return pd.DataFrame(rows) if rows else None
    except Exception as e:
        print(f"  [backfill] akshare 区间失败 ({code}): {str(e)[:80]}")
        return None


def _fetch_range_from_baostock(code, start_str, end_str):
    """baostock 区间日线（独立 login/logout）→ DataFrame 或 None"""
    import baostock as bs
    try:
        lg = bs.login()
        if lg.error_code != '0':
            return None
        result = _fetch_range_from_baostock_session(code, start_str, end_str)
        bs.logout()
        return result
    except Exception as e:
        print(f"  [update_single] baostock 区间失败 ({code}): {str(e)[:80]}")
        try:
            bs.logout()
        except Exception:
            pass
        return None


def quarterly_backfill_update(pool_path=None, parquet_path=None, resume=True):
    """季度全量回填：逐切片补齐到目标交易日 → 重建宽表。
    替代 daily_incremental_update（其只写今日快照，不回溯缺失日）。

    checkpoint job="a_quarterly"，done 单位 = "标的"（个股 code / 指数 symbol，
    两者不会重名：指数 symbol 带 sh/sz 前缀或含"."，个股 code 是纯 6 位数字）：
    - 已是最新 (latest >= target_date) → skip（确认无需重做）
    - 所有源都失败 / 写盘防御拒绝了全部数据 → fail（不确定是否节假日还是限频，
      必须允许续跑重试，标 skip 会造成静默漏更）
    - 单只处理异常（读取/写入报错）→ fail
    - 成功写入 → ok
    """
    if pool_path is None:
        pool_path = POOL_FILE
    if parquet_path is None:
        parquet_path = os.path.join(BASE_DIR, "A_Share_Daily_Close_Wide.parquet")

    target_date = _target_trading_day()
    print(f"\n--- 季度全量回填 (目标: {target_date}) ---")
    success = skipped = failed = 0
    stock_manifest_updates = {}
    index_manifest_updates = {}

    st = UpdateState(job="a_quarterly", target_date=target_date, total=0, resume=resume)
    if st.resumed:
        print(f"  续跑: 目标交易日 {target_date} 已有进度，已完成 {st.done_count} 个标的，将跳过重复处理")

    import baostock as bs
    try:
        lg = bs.login()
        bs_ok = lg.error_code == '0'
    except Exception:
        bs_ok = False

    try:
        if os.path.isdir(SLICES_DIR):
            codes = sorted([f[:-8] for f in os.listdir(SLICES_DIR) if f.endswith(".parquet")])
            total = len(codes)
            print(f"  共 {total} 只股票切片")
            st.set_phase("回填个股切片", total=total)
            for i, code in enumerate(codes, 1):
                if st.is_done(code):
                    skipped += 1
                    continue
                slice_path = os.path.join(SLICES_DIR, f"{code}.parquet")
                try:
                    existing = pd.read_parquet(slice_path)
                    latest = pd.to_datetime(existing["日期"]).max().strftime("%Y-%m-%d")
                    if latest >= target_date:
                        skipped += 1
                        st.mark(code, "skip", reason="已是最新")
                    else:
                        start_dt = (pd.Timestamp(latest) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
                        new_df = None
                        for fetcher, fname in [
                            (lambda c=code, s=start_dt: _fetch_range_from_tushare(c, s, target_date), "Tushare"),
                            (lambda c=code, s=start_dt: (_fetch_range_from_baostock_session(c, s, target_date) if bs_ok else None), "baostock"),
                            (lambda c=code, s=start_dt: _fetch_range_from_akshare(c, s, target_date), "akshare"),
                        ]:
                            new_df = fetcher()
                            if new_df is not None and not new_df.empty:
                                break
                        if new_df is not None and not new_df.empty:
                            new_df = _reject_invalid_rows(new_df, f"quarterly_backfill:{code}")
                            new_df = validate_schema(new_df, "a_stock", symbol=code, source="quarterly_backfill")
                        if new_df is None or new_df.empty:
                            _write_dlq(code, f"所有源失败 ({start_dt}~{target_date})")
                            failed += 1
                            st.mark(code, "fail", reason="所有源失败/数据被写盘防御拒绝")
                        else:
                            combined = pd.concat([existing, new_df], ignore_index=True)
                            combined["日期"] = pd.to_datetime(combined["日期"])
                            combined = combined.drop_duplicates(subset=["日期"]).sort_values("日期")
                            tmp = slice_path + ".tmp"
                            combined.to_parquet(tmp, engine="pyarrow")
                            os.replace(tmp, slice_path)
                            stock_manifest_updates[code] = (
                                combined["日期"].min().strftime("%Y%m%d"),
                                combined["日期"].max().strftime("%Y%m%d"))
                            success += 1
                            st.mark(code, "ok")
                except Exception as e:
                    _write_dlq(code, str(e)[:100])
                    failed += 1
                    st.mark(code, "fail", reason=str(e)[:100])
                if i % 200 == 0:
                    print(f"  进度: {i}/{total} (成功={success}, 跳过={skipped}, 失败={failed})")

        if os.path.isdir(INDEX_SLICES_DIR):
            idx_files = [f for f in os.listdir(INDEX_SLICES_DIR) if f.endswith(".parquet")]
            print(f"\n  回填指数: {len(idx_files)} 只")
            st.set_phase("回填指数切片", total=st.total + len(idx_files))
            for fname in idx_files:
                symbol = fname[:-8]
                if st.is_done(symbol):
                    continue
                idx_path = os.path.join(INDEX_SLICES_DIR, fname)
                try:
                    existing = pd.read_parquet(idx_path)
                    latest = pd.to_datetime(existing["日期"]).max().strftime("%Y-%m-%d")
                    if latest >= target_date:
                        st.mark(symbol, "skip", reason="已是最新")
                        continue
                    start_dt = (pd.Timestamp(latest) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
                    new_df = _fetch_range_from_tushare(symbol, start_dt, target_date, is_index=True)
                    if new_df is not None and not new_df.empty:
                        new_df = _reject_invalid_rows(new_df, f"quarterly_backfill_idx:{symbol}")
                        new_df = validate_schema(new_df, "a_index_etf", symbol=symbol, source="quarterly_backfill_idx")
                    if new_df is not None and not new_df.empty:
                        combined = pd.concat([existing, new_df], ignore_index=True)
                        combined["日期"] = pd.to_datetime(combined["日期"])
                        combined = combined.drop_duplicates(subset=["日期"]).sort_values("日期")
                        tmp = idx_path + ".tmp"
                        combined.to_parquet(tmp, engine="pyarrow")
                        os.replace(tmp, idx_path)
                        index_manifest_updates[symbol] = (
                            combined["日期"].min().strftime("%Y%m%d"),
                            combined["日期"].max().strftime("%Y%m%d"))
                        st.mark(symbol, "ok")
                    else:
                        # 数据源返回空：可能是节假日，也可能是限频/网络抖动，分不清 → fail，允许续跑重试
                        st.mark(symbol, "fail", reason="数据源返回空")
                except Exception as e:
                    print(f"  指数 {symbol} 回填失败: {str(e)[:80]}")
                    st.mark(symbol, "fail", reason=str(e)[:100])
    finally:
        try:
            bs.logout()
        except Exception:
            pass

    stock_lock = FileLock(os.path.join(LOCK_DIR, "slice_manifest.lock"), timeout=10)
    n1 = _sync_manifest_dates(os.path.join(_cfg.QUANT_DATA, "slice_manifest.json"),
                               stock_manifest_updates, lock=stock_lock)
    n2 = _sync_manifest_dates(INDEX_MANIFEST_PATH, index_manifest_updates)
    print(f"  manifest 同步: 个股 {n1 or 0} 条, 指数 {n2 or 0} 条")

    print(f"\n  汇总: 成功={success}, 跳过={skipped}, 失败={failed}")
    if failed > 0:
        print(f"  失败详情: {DLQ_PATH}")
    from a.build import build_from_universe
    print("\n从切片重建宽表...")
    build_from_universe(pool_path=pool_path, save_path=parquet_path)
    st.finish(status="done", message=f"成功={success} 跳过={skipped} 失败={failed}")
    print("季度回填完成。")


# ---- 快速追赶模式 ----

def _print_zombie_report(out_scope):
    """打印"不在当日在市标的集合内"的切片告警：总数 / 按最后更新年份分布 / 最老 20 只清单。
    这批切片大概率是退市/长期停牌股（本次 catch-up 也更新不到），但绝不静默吞掉——
    数据真实性第一，"更新时悄悄跳过一批标的"不可接受，必须让人看见、可核查。
    """
    from collections import Counter
    print(f"  警告: {len(out_scope)} 只本地切片不在当日在市标的集合内（疑似退市/长期停牌），"
          f"不参与起点判定，本次也不会被更新:")
    year_counts = Counter(d.year for d in out_scope.values())
    year_str = ", ".join(f"{y}:{c}" for y, c in sorted(year_counts.items()))
    print(f"    按最后更新年份分布: {year_str}")
    oldest = sorted(out_scope.items(), key=lambda kv: kv[1])[:20]
    print(f"    最老 20 只 (代码: 最后更新日期):")
    for code, d in oldest:
        print(f"      {code}: {d.strftime('%Y-%m-%d')}")
    print(f"    如需核实是否为真退市 vs 管道漏更，核对 quant_data/slice_manifest.json 对应条目，"
          f"并用 Tushare pro.stock_basic(list_status='D'/'L') 交叉比对。")


def _scan_min_latest_date(slices_dir, max_workers=16, alive_codes=None):
    """扫描切片目录，返回 catch-up 补齐起点 (YYYY-MM-DD)。

    为什么必须取最小值而不是中位数/采样：断点重跑后切片新鲜度必然不齐（一半已更新、
    一半没更新）。取中位数会被"新"的那批拉高，真正落后的那些股票的缺口既不报错也不
    记录，被静默跳过——这是永久静默数据污染。取最小值 = 最落后的那只决定起点，
    代价是多数股票会重复请求已有日期（_batch_write_slices 按 existing_dates 去重，
    重复请求会被跳过，不会重复写入），但保证没有股票被漏更。

    为什么起点要限定在 alive_codes（目标日在市标的集合）内，而不是目录里全部文件：
    catch_up_update 靠 pro.daily(trade_date=X) 拉全市场快照来补齐，pro.daily 只返回
    当日在市的标的——退市/长期停牌的标的根本不会出现在返回结果里，_batch_write_slices
    因此永远无法更新它们的切片。如果起点仍由这些"这次调用根本更新不到"的僵尸切片的
    latest_date 决定，会把起点拖回它们各自停更的年份（实测最早 2010-01-25），生成
    上万天的 date_range，把 catch-up 拖垮成全量回填。起点只应由"这次 API 调用理论上
    能更新到"的标的决定，即 alive_codes。alive_codes=None 时退化为对全部切片取 min
    （不建议在 catch-up 语境下使用，会被僵尸切片拖累；仅为其他潜在调用方保留）。

    不在 alive_codes 内、但本地存在切片的文件（僵尸切片）不参与起点计算，但会被计入
    统计并打印结构化告警（见 _print_zombie_report），绝不静默忽略。

    全量扫描 ~5768 个 parquet（每个只读日期列）用 ThreadPoolExecutor 并发 I/O。
    空目录 / 全部读取失败 / 在市集合与本地切片无交集时抛 RuntimeError，不返回假日期
    让上层误判"已是最新"。
    """
    if not os.path.isdir(slices_dir):
        raise RuntimeError(f"切片目录不存在，无法确定 catch-up 起点: {slices_dir}")
    files = [f for f in os.listdir(slices_dir) if f.endswith(".parquet")]
    if not files:
        raise RuntimeError(f"切片目录为空，无法确定 catch-up 起点: {slices_dir}")

    def _read_latest(f):
        try:
            df = pd.read_parquet(os.path.join(slices_dir, f), columns=["日期"])
            if df.empty:
                return None
            return pd.to_datetime(df["日期"]).max()
        except Exception:
            return None

    codes = [f[:-8] for f in files]
    code_dates = {}
    failed = 0
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        for code, d in zip(codes, ex.map(_read_latest, files)):
            if d is None:
                failed += 1
            else:
                code_dates[code] = d

    if not code_dates:
        raise RuntimeError(f"全部 {len(files)} 个切片读取失败，无法确定 catch-up 起点: {slices_dir}")
    if failed:
        print(f"  警告: {failed}/{len(files)} 个切片读取失败（损坏/无日期列），已从计算中排除")

    if alive_codes is None:
        return min(code_dates.values()).strftime("%Y-%m-%d")

    in_scope = {c: d for c, d in code_dates.items() if c in alive_codes}
    out_scope = {c: d for c, d in code_dates.items() if c not in alive_codes}

    if not in_scope:
        raise RuntimeError("在市标的集合与本地切片无交集，无法确定 catch-up 起点")
    if out_scope:
        _print_zombie_report(out_scope)

    return min(in_scope.values()).strftime("%Y-%m-%d")


def _batch_write_slices(updates, slices_dir, date_col="日期"):
    """将按 code 分组的更新批量写入切片，每只只读写一次。
    返回 (written, manifest_updates)，manifest_updates 为 {code: (earliest_ymd, latest_ymd)}，
    供调用方批量同步 manifest（避免逐只读写 json）。

    断档护栏：本函数是 catch_up_update 按天调用的"全市场单日快照"写入模式，正是
    现象B（2109 只 SH 股票 2026-05-14~06-15 同时静默失败）的实际发生场景。个别
    标的续接处出现日历缺口大概率是停牌恢复，一大片标的同时出现同样的缺口才是
    真正的批量管道故障——用 evaluate_gap_batch 的批次占比信号区分，只拦截后者。
    """
    written = skipped = gap_blocked = 0
    manifest_updates = {}

    # 第一遍：只读日期列做断档护栏批量预评估（不影响后面正常合并所需的完整读取）
    candidates = {}
    for code, rows in updates.items():
        fp = os.path.join(slices_dir, f"{code}.parquet")
        if not os.path.exists(fp):
            continue
        try:
            d = pd.read_parquet(fp, columns=[date_col])
            if d.empty:
                continue
            existing_last = pd.to_datetime(d[date_col]).max()
        except Exception:
            continue
        new_first = min(pd.to_datetime(r[date_col]) for r in rows)
        candidates[code] = (existing_last, new_first)
    gapped, is_systemic = evaluate_gap_batch(candidates, market="XSHG")
    if is_systemic:
        sample = sorted(gapped)[:30]
        print(f"  ⚠⚠ [断档护栏] {len(gapped)}/{len(candidates)} 只标的续接处同时出现日历缺口，"
              f"疑似批量管道故障（参考现象B），本次这批标的全部拒绝写入: "
              f"{sample}{' ...' if len(gapped) > 30 else ''}")
    elif gapped:
        print(f"  [断档护栏] {len(gapped)} 只标的续接处出现日历缺口，判定为个别停牌恢复，正常放行")

    for code, rows in updates.items():
        if is_systemic and code in gapped:
            skipped += 1
            gap_blocked += 1
            continue
        fp = os.path.join(slices_dir, f"{code}.parquet")
        if not os.path.exists(fp):
            skipped += 1
            continue
        try:
            existing = pd.read_parquet(fp)
            existing_dates = set(pd.to_datetime(existing[date_col]).dt.strftime("%Y-%m-%d"))
            new_rows = [r for r in rows if r[date_col] not in existing_dates]
            if not new_rows:
                skipped += 1
                continue
            new_df = pd.DataFrame(new_rows)
            new_df = _reject_invalid_rows(new_df, f"batch_write:{code}", date_col=date_col)
            new_df = validate_schema(new_df, "a_stock", symbol=code, source="catch_up_batch")
            if new_df is None or new_df.empty:
                skipped += 1
                continue
            combined = pd.concat([existing, new_df], ignore_index=True)
            combined[date_col] = pd.to_datetime(combined[date_col])
            combined = combined.drop_duplicates(subset=[date_col]).sort_values(date_col)
            tmp = fp + ".tmp"
            combined.to_parquet(tmp, engine="pyarrow")
            os.replace(tmp, fp)
            manifest_updates[code] = (combined[date_col].min().strftime("%Y%m%d"),
                                       combined[date_col].max().strftime("%Y%m%d"))
            written += 1
        except Exception:
            skipped += 1
    gap_note = f" 断档护栏拦截={gap_blocked}" if gap_blocked else ""
    print(f"  写入 {os.path.basename(slices_dir)}: 更新={written} 跳过={skipped}{gap_note}")
    return written, manifest_updates


def catch_up_update(pool_path=None, parquet_path=None, resume=True):
    """快速追赶：用 Tushare 按日全量快照补齐缺失交易日。

    比 quarterly_backfill 快 ~10x：每天 1 次 API 调用（全市场），
    而非 5768 次逐股调用。按天落盘（每天写一次全库），断点安全：
    中途中断时已完成天数的数据已落盘，不会全白干。

    起点判定限定在"目标日仍在市的标的"范围内（而非本地全部切片）：pro.daily 只返回
    当日在市的标的，退市/长期停牌的切片这次调用本来就更新不到，拿它们的 latest_date
    决定起点只会白白拖回补齐区间（详见 _scan_min_latest_date 的说明）。

    checkpoint job="a_catchup"，done 的单位选"某天完成"而不是"标的完成"：
    个股段的真实工作粒度是"按天调一次 pro.daily 全市场快照、批量写盘"，同一个 code
    会在 for day in days 的每一轮里都出现一次，若把 done 标在 code 上，第一天写完
    就会把这只股票标记为"done"，导致后续天数被误跳过——起点本来就已经由
    _scan_min_latest_date 读盘面重新计算，天级 done 只是在此基础上省掉重复的
    pro.daily 调用（网络/限频成本），不影响正确性兜底。指数段沿用逐指数处理，
    天然就是"标的完成"粒度，用 symbol 作为 done key（与个股的 8 位日期字符串
    格式不冲突，可共用同一份 done 集合）。
    """
    if pool_path is None:
        pool_path = POOL_FILE
    if parquet_path is None:
        parquet_path = os.path.join(BASE_DIR, "A_Share_Daily_Close_Wide.parquet")

    import tushare as ts
    pro = ts.pro_api(TUSHARE_TOKEN)
    target = _target_trading_day()
    target_ymd = target.replace("-", "")

    t0 = time.time()
    print(f"\n--- 快速追赶模式 (目标 {target}) ---")

    st = UpdateState(job="a_catchup", target_date=target, total=0, resume=resume)
    if st.resumed:
        print(f"  续跑: 目标交易日 {target} 已有进度，已完成 {st.done_count} 天/标的，将跳过重复处理")

    # 先拉目标日全市场快照：既用于圈定"当日在市标的"集合（起点判定的作用域），
    # 也复用其数据作为按天循环里 target 那天的快照，避免对同一天重复调用 API。
    print(f"  拉取目标日 {target_ymd} 全市场快照（圈定在市标的 + 复用为该天数据）...")
    target_df = pro.daily(trade_date=target_ymd)

    if target_df is None or target_df.empty:
        # 拿不到目标日快照就无法确定"在市标的"集合。若退而求其次扫全目录取 min，
        # 会被僵尸切片拖回它们各自的停更年份（实测最早 2010-01-25），把 catch-up
        # 拖垮成全量回填——这正是本次要修的问题，因此不猜测、不回退，直接中止个股
        # 段并打印明确原因，与本项目"口径不明就拒绝，不擅自降级"的一贯原则一致。
        print(f"  错误: pro.daily(trade_date={target_ymd}) 返回空，无法确定当日在市标的集合。", file=sys.stderr)
        print("  可能原因: 1) 目标日行情尚未发布（Tushare 收盘后数据通常有延迟）"
              " 2) 接口限频 3) target 判定有误（非真实交易日）。", file=sys.stderr)
        print("  本次跳过个股 catch-up（不猜测在市集合、不回退到全目录扫描），请稍后重试；"
              "指数追赶不受影响，继续执行。")
        st.mark(target_ymd, "fail", reason="pro.daily 目标日快照返回空")
    else:
        alive_codes = set(target_df["ts_code"].str.rsplit(".", n=1).str[0])
        print(f"  在市标的: {len(alive_codes)} 只")

        min_latest = _scan_min_latest_date(SLICES_DIR, alive_codes=alive_codes)
        need_stocks = min_latest < target
        print(f"  个股起点: {min_latest} (在市标的集合内最落后), 目标: {target}")

        if need_stocks:
            start_dt = pd.Timestamp(min_latest) + pd.Timedelta(days=1)
            end_dt = pd.Timestamp(target)
            days = pd.date_range(start_dt, end_dt, freq="D")

            # 按天落盘：每拉完一天的全市场快照立即写盘，而非全部攒在内存里最后一次性写。
            # 断点保护——中途断网/被杀时，已完成天数的数据已落盘，重跑时 _scan_min_latest_date
            # 会正确反映"最落后股票"的新起点，不会重复丢失已写入的天数。
            # 代价：N 天 = N 轮全库 5768 只读写（而非 1 轮），I/O 放大 N 倍。
            # 权衡：catch-up 场景 N 通常是 1~10 天（隔几天/长假），全量重写 5768 个小 parquet
            # 的 I/O 开销相对于断点重跑导致的静默数据丢失是可接受的代价，因此选择最简单的
            # "每天写一次"策略，不引入攒批阈值等额外复杂度。
            stock_manifest_updates = {}
            total_written = 0
            st.set_phase("按天补齐个股切片", total=len(days))
            for day in days:
                day_ymd = day.strftime("%Y%m%d")
                date_str = day.strftime("%Y-%m-%d")
                if st.is_done(day_ymd):
                    print(f"  {day_ymd}: 续跑跳过（已完成）")
                    continue
                if day_ymd == target_ymd:
                    df = target_df  # 目标日已在上面拉取过，复用，不重复调用
                else:
                    df = pro.daily(trade_date=day_ymd)
                if df is None or df.empty:
                    print(f"  {day_ymd}: 无数据（非交易日？）")
                    # 空返回可能是周末/节假日，也可能是限频或行情未发布——分不清，
                    # 用 fail 而非 skip：宁可下次多拉一次，也不能把真实缺口静默标记为"完成"
                    st.mark(day_ymd, "fail", reason="pro.daily 当日返回空（节假日或限频，无法区分）")
                    continue
                day_updates = {}
                for _, r in df.iterrows():
                    code = r["ts_code"].rsplit(".", 1)[0]
                    close = float(r["close"])
                    if close == 0:
                        continue
                    day_updates.setdefault(code, []).append({
                        "日期": date_str, "股票代码": code,
                        "开盘": float(r["open"]), "收盘": close,
                        "最高": float(r["high"]), "最低": float(r["low"]),
                        "成交量": float(r["vol"]) * 100,
                        "成交额": float(r["amount"]) * 1000,
                        # 振幅 = (最高-最低)/昨收×100，由 pro.daily 的 pre_close 精确算出。
                        # 原先直接把 pct_chg 塞进振幅列（两者是不同指标），属写入已知错误值。
                        "振幅": _amplitude(r),
                        "涨跌幅": float(r["pct_chg"]) if pd.notna(r.get("pct_chg")) else float("nan"),
                        "涨跌额": float(r["change"]) if pd.notna(r.get("change")) else float("nan"),
                        # pro.daily 不含流通股本，换手率无法计算。填 NaN（未知）而非 0.0
                        # （"零换手"是一个具体且错误的断言，会被下游当作真实值使用）。
                        "换手率": float("nan"), "symbol": code,
                    })
                print(f"  {day_ymd}: 个股 {len(df)}")
                written, day_manifest_updates = _batch_write_slices(day_updates, SLICES_DIR)
                total_written += written
                stock_manifest_updates.update(day_manifest_updates)
                # 每天写完立即同步 manifest，保证中途中断时 manifest 与切片状态一致
                stock_lock = FileLock(os.path.join(LOCK_DIR, "slice_manifest.lock"), timeout=10)
                _sync_manifest_dates(os.path.join(_cfg.QUANT_DATA, "slice_manifest.json"),
                                      day_manifest_updates, lock=stock_lock)
                st.mark(day_ymd, "ok")
            print(f"  个股 API 完成: {len(stock_manifest_updates)} 只涉及更新, 共落盘 {total_written} 次写入 (按天), manifest 已同步")
        else:
            print(f"  个股已是最新 ({min_latest})，跳过")

    # 指数：index_daily 必须传 ts_code，无法按日全量查 → 逐指数区间查询
    if os.path.isdir(INDEX_SLICES_DIR):
        idx_files = [f for f in os.listdir(INDEX_SLICES_DIR) if f.endswith(".parquet")]
        target_ymd = target.replace("-", "")
        idx_ok = idx_skip = idx_fail = 0
        index_manifest_updates = {}
        print(f"\n  指数追赶: {len(idx_files)} 只 → {target}")
        st.set_phase("按标的补齐指数切片", total=st.total + len(idx_files))
        for i, fname in enumerate(idx_files, 1):
            symbol = fname[:-8]
            if st.is_done(symbol):
                continue
            idx_path = os.path.join(INDEX_SLICES_DIR, fname)
            try:
                existing = pd.read_parquet(idx_path)
                latest = pd.to_datetime(existing["日期"]).max().strftime("%Y-%m-%d")
                if latest >= target:
                    idx_skip += 1
                    st.mark(symbol, "skip", reason="已是最新")
                    continue
                start_ymd = (pd.Timestamp(latest) + pd.Timedelta(days=1)).strftime("%Y%m%d")
                time.sleep(0.12)
                # ts_code 由 _index_ts_codes 决定（国证 .CNI 会再试 .SZ，见该函数注释）
                df_idx = _index_daily_try(pro, symbol, start_date=start_ymd, end_date=target_ymd)
                if df_idx is None or df_idx.empty:
                    idx_skip += 1
                    # 数据源返回空：可能是节假日，也可能是限频/网络抖动，分不清 → fail 允许续跑重试
                    st.mark(symbol, "fail", reason="index_daily 返回空")
                    continue
                new_rows = []
                for _, r in df_idx.iterrows():
                    d = str(r["trade_date"])
                    new_rows.append({
                        "日期": f"{d[:4]}-{d[4:6]}-{d[6:]}",
                        "开盘": float(r["open"]), "收盘": float(r["close"]),
                        "最高": float(r["high"]), "最低": float(r["low"]),
                        "成交量": float(r["vol"]), "成交额": float(r["amount"]),
                        "symbol": symbol,
                    })
                new_df = _reject_invalid_rows(pd.DataFrame(new_rows), f"catchup_idx:{symbol}")
                new_df = validate_schema(new_df, "a_index_etf", symbol=symbol, source="catchup_idx")
                if new_df is None or new_df.empty:
                    idx_skip += 1
                    st.mark(symbol, "fail", reason="数据被写盘防御拒绝")
                    continue
                combined = pd.concat([existing, new_df], ignore_index=True)
                combined["日期"] = pd.to_datetime(combined["日期"])
                combined = combined.drop_duplicates(subset=["日期"]).sort_values("日期")
                tmp = idx_path + ".tmp"
                combined.to_parquet(tmp, engine="pyarrow")
                os.replace(tmp, idx_path)
                index_manifest_updates[symbol] = (
                    combined["日期"].min().strftime("%Y%m%d"),
                    combined["日期"].max().strftime("%Y%m%d"))
                idx_ok += 1
                st.mark(symbol, "ok")
            except Exception as e:
                idx_fail += 1
                st.mark(symbol, "fail", reason=str(e)[:100])
            if i % 100 == 0:
                print(f"    {i}/{len(idx_files)} ok={idx_ok} skip={idx_skip} fail={idx_fail}")
        print(f"  指数完成: ok={idx_ok} skip={idx_skip} fail={idx_fail}")
        n2 = _sync_manifest_dates(INDEX_MANIFEST_PATH, index_manifest_updates)
        print(f"  manifest 同步: 指数 {n2 or 0} 条")

    from a.build import build_from_universe
    print("\n从切片重建宽表...")
    build_from_universe(pool_path=pool_path, save_path=parquet_path)
    st.finish(status="done", message=f"耗时 {time.time() - t0:.1f}s")
    print(f"快速追赶完成，总耗时 {time.time() - t0:.1f}s")


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="A股增量更新 (多数据源)")
    p.add_argument("--pool", help="股票池路径 (默认 stock_pool_filtered.json)")
    p.add_argument("--single", metavar="CODE", help="单只股票/指数增量更新")
    p.add_argument("--quarterly-backfill", action="store_true", help="季度全量回填")
    p.add_argument("--catch-up", action="store_true", help="快速追赶（按日快照，比 quarterly 快 ~10x）")
    p.add_argument("--no-resume", action="store_true", help="忽略已有 checkpoint，强制全量重跑")
    args = p.parse_args()
    resume = not args.no_resume
    if args.single:
        ok = update_single_stock(args.single)
        sys.exit(0 if ok else 1)
    elif args.catch_up:
        catch_up_update(pool_path=args.pool, resume=resume)
    elif args.quarterly_backfill:
        quarterly_backfill_update(pool_path=args.pool, resume=resume)
    else:
        daily_incremental_update(pool_path=args.pool, resume=resume)
