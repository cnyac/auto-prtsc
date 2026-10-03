"""TDX 全量回填（Phase 2）——只写隔离的 tdx_db/，现有库零改动。

用法（前台 PowerShell，主项目目录）：
    # 小批量验证（前 20 只，不覆盖已存在）
    python scripts/tdx/tdx_backfill.py --market A --kind stock --limit 20
    # 全量 A 股个股
    python scripts/tdx/tdx_backfill.py --market A --kind stock
    # 指定代码
    python scripts/tdx/tdx_backfill.py --market A --kind stock --codes 000001 600519
    # 强制覆盖重拉
    python scripts/tdx/tdx_backfill.py --market A --kind stock --force
    # 周K回填（TDX 原生周线，仅 A 股 stock/index → slices_weekly/index_slices_weekly）
    python scripts/tdx/tdx_backfill.py --market A --kind stock --freq week --force
    python scripts/tdx/tdx_backfill.py --market A --kind index --freq week --force

代码清单来源：默认取现有切片目录的全部裸代码（保证 TDX 库覆盖面与现有库一致）。
输出：tdx_db/quant_data/slices/{code}.parquet（原子写入 .tmp 替换）
失败：tdx_db/dlq.jsonl    汇总：tdx_db/backfill_summary_<ts>.json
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

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from sonetto import tdx_fetchers as tf

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TDX_DB = os.path.join(ROOT, "tdx_db")

# 各 (market, kind) 的源代码目录（取裸代码清单）与输出切片目录
SRC_SLICES = {
    ("A", "stock"): os.path.join(ROOT, "quant_data", "slices"),
    ("A", "index"): os.path.join(ROOT, "quant_data", "index_slices"),
    ("A", "etf"):   os.path.join(ROOT, "quant_data", "etf_slices"),
    ("US", "stock"): os.path.join(ROOT, "quant_data", "us", "slices"),
}
OUT_SLICES = {
    ("A", "stock"): os.path.join(TDX_DB, "quant_data", "slices"),
    ("A", "index"): os.path.join(TDX_DB, "quant_data", "index_slices"),
    ("A", "etf"):   os.path.join(TDX_DB, "quant_data", "etf_slices"),
    ("US", "stock"): os.path.join(TDX_DB, "quant_data", "us", "slices"),
}
# 周K（TDX 原生 period='1w'）输出目录——契约路径，供「周K目标→日K库」跨周期匹配读取
OUT_SLICES_WEEKLY = {
    ("A", "stock"): os.path.join(TDX_DB, "quant_data", "slices_weekly"),
    ("A", "index"): os.path.join(TDX_DB, "quant_data", "index_slices_weekly"),
}


def list_codes(market, kind):
    src = SRC_SLICES[(market, kind)]
    files = glob.glob(os.path.join(src, "*.parquet"))
    return sorted(os.path.splitext(os.path.basename(f))[0] for f in files)


def atomic_write(df, path):
    tf.atomic_write_parquet(df, path, index=False)


def sync_index_manifest():
    """同步指数中文名 manifest 到 tdx_db（仅供名称映射用，日期字段不准确，忽略即可）。

    开发机：quant_data/index_slice_manifest.json 存在 → 复制覆盖 tdx_db 内的副本。
    端用户机：源不存在 → 保留 tdx_db 内已有副本，不报错。
    """
    src = os.path.join(ROOT, "quant_data", "index_slice_manifest.json")
    if not os.path.exists(src):
        return
    dst_dir = os.path.join(TDX_DB, "quant_data")
    os.makedirs(dst_dir, exist_ok=True)
    shutil.copy2(src, os.path.join(dst_dir, "index_slice_manifest.json"))


def normalize_legacy(df, market, kind):
    """把现有源切片归一到该 (market,kind) 的目标 schema：对齐列序 + 统一 dtype。

    仅重排列 + 转 dtype，不改数值。用于退市股/TDX无的标的回退。
    """
    cols = tf.target_columns(market, kind)
    df = df.reindex(columns=cols)
    datecol = "date" if market == "US" else "日期"
    df[datecol] = pd.to_datetime(df[datecol]).astype("datetime64[ns]")
    strcols = [c for c in ("symbol", "股票代码") if c in cols]
    for c in strcols:
        df[c] = df[c].astype(str)
    for c in cols:
        if c not in strcols and c != datecol:
            df[c] = pd.to_numeric(df[c], errors="coerce").astype("float64")
    return df.reset_index(drop=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--market", default="A", choices=["A", "US"])
    ap.add_argument("--kind", default="stock", choices=["stock", "index", "etf"])
    ap.add_argument("--codes", nargs="*", help="指定裸代码；缺省=源目录全部")
    ap.add_argument("--limit", type=int, default=0, help=">0 时只处理前 N 只（验证用）")
    ap.add_argument("--force", action="store_true", help="覆盖已存在的输出切片")
    ap.add_argument("--start", default="20100101")
    ap.add_argument("--freq", default="day", choices=["day", "week"],
                    help="day=日线（默认）；week=TDX 原生周线（仅 A 股 stock/index）")
    args = ap.parse_args()

    key = (args.market, args.kind)
    weekly = (args.freq == "week")
    if weekly and key not in OUT_SLICES_WEEKLY:
        print(f"[错误] --freq week 仅支持 --market A --kind stock/index"
              f"（got market={args.market} kind={args.kind}）", file=sys.stderr)
        sys.exit(2)
    out_dir = OUT_SLICES_WEEKLY[key] if weekly else OUT_SLICES[key]
    src_dir = SRC_SLICES[key]
    os.makedirs(out_dir, exist_ok=True)
    dlq_path = os.path.join(TDX_DB, "dlq.jsonl")
    prov_path = os.path.join(TDX_DB, "provenance.json")
    os.makedirs(TDX_DB, exist_ok=True)

    # provenance：code -> "tdx" | "legacy_fallback"（跨分段续传需先载入已有）
    provenance = {}
    if os.path.exists(prov_path):
        try:
            provenance = json.load(open(prov_path, encoding="utf-8"))
        except Exception:
            provenance = {}

    if args.market == "A" and args.kind == "index":
        sync_index_manifest()

    codes = args.codes or list_codes(*key)
    if args.limit > 0:
        codes = codes[:args.limit]

    end = dt.date.today().strftime("%Y%m%d")
    ok = skip = fail = fallback = 0
    failed = []
    t0 = time.time()
    print(f"[TDX回填] market={args.market} kind={args.kind} freq={args.freq} "
          f"标的={len(codes)} 输出={out_dir}")

    for i, code in enumerate(codes, 1):
        out_path = os.path.join(out_dir, f"{code}.parquet")
        if os.path.exists(out_path) and not args.force:
            skip += 1
            continue
        # 周线：退市股（日线 provenance=legacy_fallback，TDX 无数据）没有周线对应源，直接跳过
        if weekly and not args.codes and provenance.get(code) == "legacy_fallback":
            skip += 1
            continue
        # 美股：通达信美股无复权(none/front/back相同,有拆股跳空)不可用于匹配 →
        # 用户决定统一用现有源(FMP已复权)，verbatim 拷贝保留完整 schema，不调 TDX。
        if args.market == "US":
            src_path = os.path.join(src_dir, f"{code}.parquet")
            if os.path.exists(src_path):
                shutil.copyfile(src_path, out_path)
                provenance[code] = "existing_source"
                fallback += 1
            else:
                fail += 1
                rec = {"code": code, "reason": "us_no_existing", "ts": end}
                failed.append(rec)
                with open(dlq_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            if i % 50 == 0 or i == len(codes):
                pass
            continue

        # A股个股/指数/ETF：通达信前复权（与现有 qfq 口径一致）
        df = pd.DataFrame()
        tdx_err = None
        try:
            if weekly:
                df = tf.fetch_weekly(code, start=args.start, end=end,
                                     market=args.market, kind=args.kind)
            else:
                df = tf.fetch_daily(code, start=args.start, end=end,
                                    market=args.market, kind=args.kind)
        except Exception as e:
            tdx_err = f"{type(e).__name__}: {e}"  # 取数异常也走回退

        if df is not None and not df.empty:
            atomic_write(df, out_path)
            provenance[f"{code}@w" if weekly else code] = "tdx"
            ok += 1
        elif weekly:
            # 周线无现有源可回退（现有库只有日线）→ 直接进 DLQ
            fail += 1
            rec = {"code": code, "freq": "week", "kind": args.kind,
                   "reason": tdx_err or "empty_no_weekly", "ts": end}
            failed.append(rec)
            with open(dlq_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        else:
            # TDX 取空/异常（多为退市股）→ 若现有库有该切片，归一回退；否则进 DLQ
            src_path = os.path.join(src_dir, f"{code}.parquet")
            if os.path.exists(src_path):
                atomic_write(normalize_legacy(pd.read_parquet(src_path), args.market, args.kind), out_path)
                provenance[code] = "legacy_fallback"
                fallback += 1
            else:
                fail += 1
                rec = {"code": code, "reason": tdx_err or "empty_no_legacy", "ts": end}
                failed.append(rec)
                with open(dlq_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if i % 50 == 0 or i == len(codes):
            el = time.time() - t0
            rate = i / el if el else 0
            print(f"  {i}/{len(codes)}  ok={ok} fallback={fallback} skip={skip} fail={fail}  "
                  f"{rate:.1f}/s  eta={ (len(codes)-i)/rate/60:.1f}min" if rate else f"  {i}/{len(codes)}")

    # 写 provenance（含本次累计）
    tf.atomic_write_json(provenance, prov_path, ensure_ascii=False, indent=0)

    summary = {
        "ts": dt.datetime.now().isoformat(timespec="seconds"),
        "market": args.market, "kind": args.kind, "freq": args.freq,
        "total": len(codes), "ok": ok, "fallback": fallback, "skip": skip, "fail": fail,
        "elapsed_sec": round(time.time() - t0, 1),
        "failed_sample": failed[:20],
    }
    sp = os.path.join(TDX_DB, f"backfill_summary_{dt.datetime.now():%Y%m%d_%H%M%S}.json")
    tf.atomic_write_json(summary, sp, ensure_ascii=False, indent=2)
    print(f"[完成] ok={ok} fallback={fallback} skip={skip} fail={fail}  "
          f"耗时={summary['elapsed_sec']}s  汇总={sp}")


if __name__ == "__main__":
    main()
