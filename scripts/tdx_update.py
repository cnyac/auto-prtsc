"""TDX 库每日增量更新——重叠校验增量，自动探测除权触发全量重拉。

设计（见 CLAUDE.md §10）：
- 对每只标的：增量拉取 start=库内最后日期前几根 bar，end=今天（前复权必须 end=今天）。
- 与库内重叠日期逐值比对收盘价（相对容差 1e-3）：
  对得上 → 只追加新行；对不上 → 该股发生除权/修正 → 全量重拉（start=20100101）原子覆盖。
- 美股不用 TDX（通达信美股无复权），逻辑=现有源副本同步（mtime 更新则覆盖）。

隔离边界：不 import a/update.py，自行用 trade_cal.py 判定目标交易日。

用法（前台 PowerShell，主项目目录）：
    python scripts/tdx_update.py                       # 全部 kind
    python scripts/tdx_update.py --kinds stock index    # 只跑指定 kind
    python scripts/tdx_update.py --codes 000001 600519  # 调试单只
    python scripts/tdx_update.py --limit 20 --db-root <sandbox>  # 沙箱验证

输出：tdx_db/dlq.jsonl（追加）、tdx_db/provenance.json（更新）、
      tdx_db/update_summary_<ts>.json
"""
import os
import sys
import json
import time
import shutil
import argparse
import datetime as dt
import glob
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import tdx_fetchers as tf
import trade_cal

REL_CLOSE_TOL = 1e-3  # 重叠校验收盘价相对容差

SRC_SLICES = {
    ("A", "stock"): os.path.join(ROOT, "quant_data", "slices"),
    ("A", "index"): os.path.join(ROOT, "quant_data", "index_slices"),
    ("A", "etf"):   os.path.join(ROOT, "quant_data", "etf_slices"),
    ("US", "stock"): os.path.join(ROOT, "quant_data", "us", "slices"),
}
OUT_SUBDIR = {
    ("A", "stock"): os.path.join("quant_data", "slices"),
    ("A", "index"): os.path.join("quant_data", "index_slices"),
    ("A", "etf"):   os.path.join("quant_data", "etf_slices"),
    ("US", "stock"): os.path.join("quant_data", "us", "slices"),
}
KIND_KEYS = {
    "stock": ("A", "stock"),
    "index": ("A", "index"),
    "etf":   ("A", "etf"),
    "us":    ("US", "stock"),
}


def target_trading_day():
    """15:30 前 → 上一交易日；之后 → 今日若为交易日否则上一交易日。"""
    now = dt.datetime.now()
    today = now.date()
    cutoff = now.replace(hour=15, minute=30, second=0, microsecond=0)
    if now < cutoff:
        d = pd.Timestamp(today) - pd.Timedelta(days=1)
    else:
        d = pd.Timestamp(today)
    while not trade_cal.is_trading_day(d, "XSHG"):
        d = d - pd.Timedelta(days=1)
    return d.normalize()


def list_codes(market, kind):
    src = SRC_SLICES[(market, kind)]
    files = glob.glob(os.path.join(src, "*.parquet"))
    return sorted(os.path.splitext(os.path.basename(f))[0] for f in files)


def atomic_write(df, path):
    tmp = path + ".tmp"
    df.to_parquet(tmp, index=False)
    os.replace(tmp, path)


def _date_col(market):
    return "date" if market == "US" else "日期"


def _drop_incomplete_today(df, market, target_day):
    """凡日期 > 目标交易日的行一律丢弃（防盘中半根 bar 落库）。"""
    if df is None or df.empty:
        return df
    dc = _date_col(market)
    return df[pd.to_datetime(df[dc]) <= target_day].reset_index(drop=True)


def overlap_check_and_merge(existing, fresh, market):
    """fresh 与 existing 重叠日期逐值比对收盘价。

    返回 (merged_df_or_None, matched_bool)。
    matched=True → merged 为 existing+fresh 去重后结果（增量追加）。
    matched=False → merged=None，调用方应触发全量重拉。
    """
    dc = _date_col(market)
    close_col = "close" if market == "US" else "收盘"
    ex = existing.set_index(pd.to_datetime(existing[dc]))
    fr = fresh.set_index(pd.to_datetime(fresh[dc]))
    common = ex.index.intersection(fr.index)
    if len(common) > 0:
        ex_close = pd.to_numeric(ex.loc[common, close_col], errors="coerce")
        fr_close = pd.to_numeric(fr.loc[common, close_col], errors="coerce")
        rel_diff = (ex_close - fr_close).abs() / ex_close.abs().replace(0, pd.NA)
        if rel_diff.isna().any() or (rel_diff > REL_CLOSE_TOL).any():
            return None, False
    merged = pd.concat([existing, fresh], ignore_index=True)
    merged[dc] = pd.to_datetime(merged[dc])
    merged = merged.drop_duplicates(subset=[dc], keep="last").sort_values(dc).reset_index(drop=True)
    return merged, True


def update_one(code, market, kind, out_path, target_day, args):
    """返回状态字符串: ok_new / append / refetch / skip_uptodate / skip_empty / fail"""
    if os.path.exists(out_path):
        try:
            existing = pd.read_parquet(out_path)
        except Exception as e:
            # 切片损坏（如写入被中断）→ 视同新标的走全量重拉，自愈
            print(f"  [警告] {code} 切片损坏({type(e).__name__})，全量重拉")
            existing = None
    else:
        existing = None

    dc = _date_col(market)

    if existing is None or existing.empty:
        # 新标的（tdx_db 无该切片）→ 全量拉取
        df = tf.fetch_daily(code, start="20100101", end=target_day.strftime("%Y%m%d"),
                             market=market, kind=kind)
        df = _drop_incomplete_today(df, market, target_day)
        if df is None or df.empty:
            return "skip_empty", None
        atomic_write(df, out_path)
        return "ok_new", "tdx"

    last_date = pd.to_datetime(existing[dc]).max().normalize()
    if last_date >= target_day:
        return "skip_uptodate", None

    # 重叠校验增量：start 设在库内最后日期前几根 bar
    start = (last_date - pd.Timedelta(days=10)).strftime("%Y%m%d")
    end = target_day.strftime("%Y%m%d")
    fresh = tf.fetch_daily(code, start=start, end=end, market=market, kind=kind)
    fresh = _drop_incomplete_today(fresh, market, target_day)
    if fresh is None or fresh.empty:
        return "skip_empty", None

    merged, matched = overlap_check_and_merge(existing, fresh, market)
    if matched:
        atomic_write(merged, out_path)
        return "append", "tdx"

    # 重叠校验不通过 → 全量重拉整体原子覆盖（除权/数据修正）
    full = tf.fetch_daily(code, start="20100101", end=end, market=market, kind=kind)
    full = _drop_incomplete_today(full, market, target_day)
    if full is None or full.empty:
        return "fail", None
    atomic_write(full, out_path)
    return "refetch", "tdx"


def sync_us_one(code, src_dir, out_dir):
    """美股：不调 TDX，现有源副本比 tdx_db 副本新则覆盖。"""
    src_path = os.path.join(src_dir, f"{code}.parquet")
    out_path = os.path.join(out_dir, f"{code}.parquet")
    if not os.path.exists(src_path):
        return "skip_empty"
    if os.path.exists(out_path) and os.path.getmtime(out_path) >= os.path.getmtime(src_path):
        return "skip_uptodate"
    shutil.copyfile(src_path, out_path)
    return "append"


def run_kind(kind, args, db_root, target_day, provenance, dlq_path):
    market, k = KIND_KEYS[kind]
    src_dir = SRC_SLICES[(market, k)]
    out_dir = os.path.join(db_root, OUT_SUBDIR[(market, k)])
    os.makedirs(out_dir, exist_ok=True)

    codes = args.codes or list_codes(market, k)
    if args.limit > 0:
        codes = codes[:args.limit]

    counts = {"ok_new": 0, "append": 0, "refetch": 0, "skip_uptodate": 0,
              "skip_empty": 0, "skip_provenance": 0, "fail": 0}
    failed = []
    t0 = time.time()
    print(f"[TDX增量] kind={kind} 标的={len(codes)} 输出={out_dir}")

    for i, code in enumerate(codes, 1):
        prov = provenance.get(code)
        if not args.codes and kind != "us" and prov not in (None, "tdx"):
            # legacy_fallback/existing_source 默认跳过（退市股，TDX 无数据）；
            # us 除外——US 副本 provenance 即为 existing_source，同步靠 mtime 判断
            counts["skip_provenance"] += 1
            continue

        out_path = os.path.join(out_dir, f"{code}.parquet")

        if kind == "us":
            try:
                status = sync_us_one(code, src_dir, out_dir)
            except Exception as e:
                status = "fail"
                failed.append({"code": code, "kind": kind, "reason": f"{type(e).__name__}: {e}"})
            counts[status] = counts.get(status, 0) + 1
            continue

        try:
            status, new_prov = update_one(code, market, k, out_path, target_day, args)
            if new_prov:
                provenance[code] = new_prov
        except Exception as e:
            status = "fail"
            failed.append({"code": code, "kind": kind, "reason": f"{type(e).__name__}: {e}"})
        counts[status] = counts.get(status, 0) + 1

        if i % 50 == 0 or i == len(codes):
            el = time.time() - t0
            rate = i / el if el else 0
            eta = (len(codes) - i) / rate / 60 if rate else 0
            print(f"  {i}/{len(codes)}  {counts}  {rate:.1f}/s  eta={eta:.1f}min")

    for rec in failed:
        rec["ts"] = dt.datetime.now().isoformat(timespec="seconds")
        with open(dlq_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    elapsed = round(time.time() - t0, 1)
    print(f"[{kind}] 完成 {counts}  耗时={elapsed}s")
    return {"kind": kind, "total": len(codes), "elapsed_sec": elapsed, **counts,
            "failed_sample": failed[:20]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kinds", nargs="*", default=["stock", "index", "etf", "us"],
                     choices=["stock", "index", "etf", "us"])
    ap.add_argument("--codes", nargs="*", help="指定裸代码（调试用）；缺省=按 kind 全量")
    ap.add_argument("--limit", type=int, default=0, help=">0 时每个 kind 只处理前 N 只（验证用）")
    ap.add_argument("--db-root", default=None, help="默认项目根下 tdx_db；测试时指向沙箱目录")
    ap.add_argument("--no-build", action="store_true", help="跳过宽表重建")
    args = ap.parse_args()

    db_root = args.db_root or os.path.join(ROOT, "tdx_db")
    is_default_root = (os.path.abspath(db_root) == os.path.join(ROOT, "tdx_db"))
    if not is_default_root and not args.no_build:
        print(f"[提示] --db-root 非默认({db_root})，强制 --no-build（tdx_build.py 硬编码写生产 tdx_db，不安全）")
        args.no_build = True

    # 客户端在线探测（早失败，明确报错）
    try:
        tf._ensure_tq()
    except Exception as e:
        print(f"[错误] 通达信客户端未启动或未登录，请先启动并登录通达信客户端。({type(e).__name__}: {e})",
              file=sys.stderr)
        sys.exit(1)

    os.makedirs(db_root, exist_ok=True)
    dlq_path = os.path.join(db_root, "dlq.jsonl")
    prov_path = os.path.join(db_root, "provenance.json")
    provenance = {}
    if os.path.exists(prov_path):
        try:
            provenance = json.load(open(prov_path, encoding="utf-8"))
        except Exception:
            provenance = {}

    target_day = target_trading_day()
    print(f"[TDX增量] 目标交易日={target_day.strftime('%Y-%m-%d')} db_root={db_root}")

    t0 = time.time()
    results = []
    for kind in args.kinds:
        results.append(run_kind(kind, args, db_root, target_day, provenance, dlq_path))

    with open(prov_path, "w", encoding="utf-8") as f:
        json.dump(provenance, f, ensure_ascii=False, indent=0)

    if not args.no_build:
        print("\n===== 重建宽表 =====")
        import tdx_build
        for name, fn in [("A", tdx_build.build_a), ("US", tdx_build.build_us), ("ETF", tdx_build.build_etf)]:
            try:
                fn()
            except Exception as e:
                print(f"[宽表重建失败] {name}: {type(e).__name__}: {e}")

    total_elapsed = round(time.time() - t0, 1)
    summary = {
        "ts": dt.datetime.now().isoformat(timespec="seconds"),
        "target_trading_day": target_day.strftime("%Y-%m-%d"),
        "db_root": db_root,
        "results": results,
        "total_elapsed_sec": total_elapsed,
    }
    sp = os.path.join(db_root, f"update_summary_{dt.datetime.now():%Y%m%d_%H%M%S}.json")
    with open(sp, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print(f"\n[全部完成] 耗时={total_elapsed}s  汇总={sp}")


if __name__ == "__main__":
    main()
