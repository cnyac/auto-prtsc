"""日前增量更新 — 多数据源快照 → 从切片重建宽表"""
import pandas as pd
import duckdb
import datetime
import os
import json
import sys
import time
from filelock import FileLock, Timeout
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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


def _write_snapshot_to_slices(snapshot):
    """将快照数据写入各股票切片和 manifest"""
    today_str = datetime.datetime.now().strftime("%Y-%m-%d")
    today_ymd = datetime.datetime.now().strftime("%Y%m%d")
    updated = skipped = 0

    for code, row in snapshot.items():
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
                        continue
                    new_row = pd.DataFrame([{"日期": today_str, "开盘": row["open"],
                                            "收盘": row["close"], "最高": row["high"],
                                            "最低": row["low"], "成交量": row["volume"],
                                            "成交额": row["amount"], "symbol": code}])
                    combined = pd.concat([existing, new_row], ignore_index=True)
                    combined["日期"] = pd.to_datetime(combined["日期"])
                    combined = combined.drop_duplicates(subset=["日期"]).sort_values("日期")
                else:
                    combined = pd.DataFrame([{"日期": today_str, "开盘": row["open"],
                                            "收盘": row["close"], "最高": row["high"],
                                            "最低": row["low"], "成交量": row["volume"],
                                            "成交额": row["amount"], "symbol": code}])
                    combined["日期"] = pd.to_datetime(combined["日期"])

                # 原子写入
                tmp = fp + ".tmp"
                combined.to_parquet(tmp, engine="pyarrow")
                os.replace(tmp, fp)
                updated += 1
        except Timeout:
            skipped += 1
        except Exception:
            pass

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
            # sh/sz开头: sh000001 → 000001.SH；否则直接用文件名作为ts_code (如 980018.CNI)
            if symbol[:2] in ("sh", "sz"):
                ts_code = f"{symbol[2:]}.{symbol[:2].upper()}"
            else:
                ts_code = symbol

            try:
                df = pro.index_daily(ts_code=ts_code, trade_date=today_ymd)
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


def _write_index_snapshot_to_slices(snapshot):
    """将指数快照写入 index_slices 并更新 manifest"""
    today_str = datetime.datetime.now().strftime("%Y-%m-%d")
    today_ymd = datetime.datetime.now().strftime("%Y%m%d")
    updated = skipped = 0

    os.makedirs(INDEX_SLICES_DIR, exist_ok=True)

    for symbol, row in snapshot.items():
        fp = os.path.join(INDEX_SLICES_DIR, f"{symbol}.parquet")
        try:
            if os.path.exists(fp):
                existing = pd.read_parquet(fp)
                existing_dates = set(pd.to_datetime(existing["日期"]).dt.strftime("%Y-%m-%d"))
                if today_str in existing_dates:
                    skipped += 1
                    continue
                new_row = pd.DataFrame([{"日期": today_str, "开盘": row["open"],
                                        "收盘": row["close"], "最高": row["high"],
                                        "最低": row["low"], "成交量": row["volume"],
                                        "成交额": row["amount"], "symbol": symbol}])
                combined = pd.concat([existing, new_row], ignore_index=True)
                combined["日期"] = pd.to_datetime(combined["日期"])
                combined = combined.drop_duplicates(subset=["日期"]).sort_values("日期")
            else:
                # 没有历史切片的跳过（指数尚未爬取历史数据）
                skipped += 1
                continue
            tmp = fp + ".tmp"
            combined.to_parquet(tmp, engine="pyarrow")
            os.replace(tmp, fp)
            updated += 1
        except Exception:
            pass

    print(f"  指数快照写入: 更新 {updated} 只 | 已有/无切片 {skipped} | 总计 {len(snapshot)}")

    # 更新 manifest
    try:
        with open(INDEX_MANIFEST_PATH, "r", encoding="utf-8") as f:
            manifest = json.load(f)
    except Exception:
        manifest = {}
    changed = 0
    for symbol in snapshot:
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


def daily_incremental_update(parquet_path=None, pool_path=None):
    """增量更新：多数据源快照 → 写入切片 → 重建池子宽表"""
    if parquet_path is None:
        parquet_path = os.path.join(BASE_DIR, "A_Share_Daily_Close_Wide.parquet")
    if pool_path is None:
        pool_path = POOL_FILE

    print("\n--- 快照更新切片 (多数据源) ---")
    snapshot = _fetch_snapshot()
    if snapshot:
        _write_snapshot_to_slices(snapshot)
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
        _write_index_snapshot_to_slices(idx_snapshot)
    else:
        print("指数快照失败，跳过")

    from a.build import build_from_universe
    print("\n从切片重建宽表 (pool only)...")
    build_from_universe(pool_path=pool_path, save_path=parquet_path)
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
            if code.startswith("sh"):
                ts_code = code[2:] + ".SH"
            elif code.startswith("sz"):
                ts_code = code[2:] + ".SZ"
            else:
                ts_code = code
            df = pro.index_daily(ts_code=ts_code, start_date=date_ymd, end_date=date_ymd)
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
        df = ak.stock_zh_a_hist(symbol=code, start_date=date_ymd, end_date=date_ymd,
                                adjust="qfq")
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
            if code.startswith("sh"):
                ts_code = code[2:] + ".SH"
            elif code.startswith("sz"):
                ts_code = code[2:] + ".SZ"
            else:
                ts_code = code
            df = pro.index_daily(ts_code=ts_code, start_date=s, end_date=e)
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
        df = ak.stock_zh_a_hist(symbol=code,
                                start_date=start_str.replace("-", ""),
                                end_date=end_str.replace("-", ""),
                                adjust="qfq")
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


def quarterly_backfill_update(pool_path=None, parquet_path=None):
    """季度全量回填：逐切片补齐到目标交易日 → 重建宽表。
    替代 daily_incremental_update（其只写今日快照，不回溯缺失日）。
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
            for i, code in enumerate(codes, 1):
                slice_path = os.path.join(SLICES_DIR, f"{code}.parquet")
                try:
                    existing = pd.read_parquet(slice_path)
                    latest = pd.to_datetime(existing["日期"]).max().strftime("%Y-%m-%d")
                    if latest >= target_date:
                        skipped += 1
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
                        if new_df is None or new_df.empty:
                            _write_dlq(code, f"所有源失败 ({start_dt}~{target_date})")
                            failed += 1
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
                except Exception as e:
                    _write_dlq(code, str(e)[:100])
                    failed += 1
                if i % 200 == 0:
                    print(f"  进度: {i}/{total} (成功={success}, 跳过={skipped}, 失败={failed})")

        if os.path.isdir(INDEX_SLICES_DIR):
            idx_files = [f for f in os.listdir(INDEX_SLICES_DIR) if f.endswith(".parquet")]
            print(f"\n  回填指数: {len(idx_files)} 只")
            for fname in idx_files:
                symbol = fname[:-8]
                idx_path = os.path.join(INDEX_SLICES_DIR, fname)
                try:
                    existing = pd.read_parquet(idx_path)
                    latest = pd.to_datetime(existing["日期"]).max().strftime("%Y-%m-%d")
                    if latest >= target_date:
                        continue
                    start_dt = (pd.Timestamp(latest) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
                    new_df = _fetch_range_from_tushare(symbol, start_dt, target_date, is_index=True)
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
                except Exception as e:
                    print(f"  指数 {symbol} 回填失败: {str(e)[:80]}")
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
    print("季度回填完成。")


# ---- 快速追赶模式 ----

def _sample_latest_date(slices_dir, n=30):
    """从切片目录采样 n 个文件，返回中位最新日期 (YYYY-MM-DD)。"""
    files = sorted(f for f in os.listdir(slices_dir) if f.endswith(".parquet"))
    step = max(1, len(files) // n)
    sampled = files[::step][:n]
    dates = []
    for f in sampled:
        df = pd.read_parquet(os.path.join(slices_dir, f), columns=["日期"])
        dates.append(pd.to_datetime(df["日期"]).max())
    return sorted(dates)[len(dates) // 2].strftime("%Y-%m-%d")


def _batch_write_slices(updates, slices_dir, date_col="日期"):
    """将按 code 分组的更新批量写入切片，每只只读写一次。
    返回 (written, manifest_updates)，manifest_updates 为 {code: (earliest_ymd, latest_ymd)}，
    供调用方批量同步 manifest（避免逐只读写 json）。
    """
    written = skipped = 0
    manifest_updates = {}
    for code, rows in updates.items():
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
    print(f"  写入 {os.path.basename(slices_dir)}: 更新={written} 跳过={skipped}")
    return written, manifest_updates


def catch_up_update(pool_path=None, parquet_path=None):
    """快速追赶：用 Tushare 按日全量快照补齐缺失交易日。

    比 quarterly_backfill 快 ~10x：每天 1~2 次 API 调用（全市场），
    而非 5768 次逐股调用。每只股票只读写一次。
    """
    if pool_path is None:
        pool_path = POOL_FILE
    if parquet_path is None:
        parquet_path = os.path.join(BASE_DIR, "A_Share_Daily_Close_Wide.parquet")

    import tushare as ts
    pro = ts.pro_api(TUSHARE_TOKEN)
    target = _target_trading_day()

    t0 = time.time()
    sample_latest = _sample_latest_date(SLICES_DIR)
    need_stocks = sample_latest < target

    print(f"\n--- 快速追赶模式 (个股 {sample_latest}, 目标 {target}) ---")

    if need_stocks:
        start_dt = pd.Timestamp(sample_latest) + pd.Timedelta(days=1)
        end_dt = pd.Timestamp(target)
        days = pd.date_range(start_dt, end_dt, freq="D")

        stock_updates = {}
        for day in days:
            day_ymd = day.strftime("%Y%m%d")
            date_str = day.strftime("%Y-%m-%d")
            df = pro.daily(trade_date=day_ymd)
            if df is not None and not df.empty:
                for _, r in df.iterrows():
                    code = r["ts_code"].rsplit(".", 1)[0]
                    close = float(r["close"])
                    if close == 0:
                        continue
                    stock_updates.setdefault(code, []).append({
                        "日期": date_str, "股票代码": code,
                        "开盘": float(r["open"]), "收盘": close,
                        "最高": float(r["high"]), "最低": float(r["low"]),
                        "成交量": float(r["vol"]) * 100,
                        "成交额": float(r["amount"]) * 1000,
                        "振幅": float(r["pct_chg"]) if pd.notna(r.get("pct_chg")) else 0.0,
                        "涨跌幅": float(r["pct_chg"]) if pd.notna(r.get("pct_chg")) else 0.0,
                        "涨跌额": float(r["change"]) if pd.notna(r.get("change")) else 0.0,
                        "换手率": 0.0, "symbol": code,
                    })
                print(f"  {day_ymd}: 个股 {len(df)}")
        print(f"  个股 API 完成: {len(stock_updates)} 只")
        _, stock_manifest_updates = _batch_write_slices(stock_updates, SLICES_DIR)
        stock_lock = FileLock(os.path.join(LOCK_DIR, "slice_manifest.lock"), timeout=10)
        n1 = _sync_manifest_dates(os.path.join(_cfg.QUANT_DATA, "slice_manifest.json"),
                                   stock_manifest_updates, lock=stock_lock)
        print(f"  manifest 同步: 个股 {n1 or 0} 条")
    else:
        print(f"  个股已是最新 ({sample_latest})，跳过")

    # 指数：index_daily 必须传 ts_code，无法按日全量查 → 逐指数区间查询
    if os.path.isdir(INDEX_SLICES_DIR):
        idx_files = [f for f in os.listdir(INDEX_SLICES_DIR) if f.endswith(".parquet")]
        target_ymd = target.replace("-", "")
        idx_ok = idx_skip = idx_fail = 0
        index_manifest_updates = {}
        print(f"\n  指数追赶: {len(idx_files)} 只 → {target}")
        for i, fname in enumerate(idx_files, 1):
            symbol = fname[:-8]
            idx_path = os.path.join(INDEX_SLICES_DIR, fname)
            try:
                existing = pd.read_parquet(idx_path)
                latest = pd.to_datetime(existing["日期"]).max().strftime("%Y-%m-%d")
                if latest >= target:
                    idx_skip += 1
                    continue
                start_ymd = (pd.Timestamp(latest) + pd.Timedelta(days=1)).strftime("%Y%m%d")
                if symbol[:2] in ("sh", "sz"):
                    ts_code = f"{symbol[2:]}.{symbol[:2].upper()}"
                else:
                    ts_code = symbol
                time.sleep(0.12)
                df_idx = pro.index_daily(ts_code=ts_code, start_date=start_ymd, end_date=target_ymd)
                if df_idx is None or df_idx.empty:
                    idx_skip += 1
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
                combined = pd.concat([existing, pd.DataFrame(new_rows)], ignore_index=True)
                combined["日期"] = pd.to_datetime(combined["日期"])
                combined = combined.drop_duplicates(subset=["日期"]).sort_values("日期")
                tmp = idx_path + ".tmp"
                combined.to_parquet(tmp, engine="pyarrow")
                os.replace(tmp, idx_path)
                index_manifest_updates[symbol] = (
                    combined["日期"].min().strftime("%Y%m%d"),
                    combined["日期"].max().strftime("%Y%m%d"))
                idx_ok += 1
            except Exception:
                idx_fail += 1
            if i % 100 == 0:
                print(f"    {i}/{len(idx_files)} ok={idx_ok} skip={idx_skip} fail={idx_fail}")
        print(f"  指数完成: ok={idx_ok} skip={idx_skip} fail={idx_fail}")
        n2 = _sync_manifest_dates(INDEX_MANIFEST_PATH, index_manifest_updates)
        print(f"  manifest 同步: 指数 {n2 or 0} 条")

    from a.build import build_from_universe
    print("\n从切片重建宽表...")
    build_from_universe(pool_path=pool_path, save_path=parquet_path)
    print(f"快速追赶完成，总耗时 {time.time() - t0:.1f}s")


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="A股增量更新 (多数据源)")
    p.add_argument("--pool", help="股票池路径 (默认 stock_pool_filtered.json)")
    p.add_argument("--single", metavar="CODE", help="单只股票/指数增量更新")
    p.add_argument("--quarterly-backfill", action="store_true", help="季度全量回填")
    p.add_argument("--catch-up", action="store_true", help="快速追赶（按日快照，比 quarterly 快 ~10x）")
    args = p.parse_args()
    if args.single:
        ok = update_single_stock(args.single)
        sys.exit(0 if ok else 1)
    elif args.catch_up:
        catch_up_update(pool_path=args.pool)
    elif args.quarterly_backfill:
        quarterly_backfill_update(pool_path=args.pool)
    else:
        daily_incremental_update(pool_path=args.pool)
