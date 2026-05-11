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
POOL_FILE = os.path.join(BASE_DIR, "stock_pool_filtered.json")
SLICES_DIR = os.path.join(ROOT, "quant_data", "slices")
LOCK_DIR = os.path.join(ROOT, "quant_data", ".locks")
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
                "volume": (float(row[5]) if row[5] else 0) * 100,  # 手 → 股
                "amount": (float(row[6]) if row[6] else 0) * 1000,  # 千元 → 元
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
    manifest_path = os.path.join(ROOT, "quant_data", "slice_manifest.json")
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
        final_file = os.path.join(ROOT, "quant_data", "A_Share_Universe.parquet")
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

INDEX_SLICES_DIR = os.path.join(ROOT, "quant_data", "index_slices")
INDEX_MANIFEST_PATH = os.path.join(ROOT, "quant_data", "index_slice_manifest.json")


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


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="A股增量更新 (多数据源)")
    p.add_argument("--pool", help="股票池路径 (默认 stock_pool_filtered.json)")
    args = p.parse_args()
    daily_incremental_update(pool_path=args.pool)
