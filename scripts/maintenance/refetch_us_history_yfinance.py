"""用 yfinance 全量重拉「切片里有非正收盘」的美股，整只替换（修旧源减法前复权留下的负价格）。

背景（docs/数据待办.md 第 9 条）：406 只美股切片早年段有负价格，多截止 2009-12-31 —— 旧源的前复权按
「减分红」做，历史越长减成负数；yfinance auto_adjust 是乘法复权，不会为负。另有代码复用污染：
SN 切片 2011~2019 是已退市的 Sanchez Energy，2023 起才是 SharkNinja。

为什么整只替换而不只换 2010 前那段：两段复权锚点不同，拼接处会凭空跳一下。
代价：2010 后（宽表范围）的值也会随新锚点小幅变化 —— 诊断报告里给出幅度。

默认只诊断；--apply 才写盘，写前整份备份到 quant_data/us/_backup_refetch_<时间戳>/ 并逐个校验。
写入条件（不满足的整只跳过并列出）：新数据无非正收盘、末日不早于旧切片末日 5 天以上。

    python scripts/maintenance/refetch_us_history_yfinance.py            # 诊断
    python scripts/maintenance/refetch_us_history_yfinance.py --apply    # 备份后替换
    python scripts/maintenance/refetch_us_history_yfinance.py --only SN AAPL
"""
import argparse
import datetime
import glob
import json
import os
import shutil
import sys
import time

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from config import QUANT_DATA  # noqa: E402
from sonetto.slice_schema import validate_schema  # noqa: E402
from sonetto.storage_io import atomic_write_parquet  # noqa: E402
from us.update import _fetch_us_range_yfinance, _us_target_trading_day  # noqa: E402

SLICES = os.path.join(QUANT_DATA, "us", "slices")
FORCE_SHORT = False


def targets(only):
    out = []
    for f in sorted(glob.glob(os.path.join(SLICES, "*.parquet"))):
        t = os.path.basename(f)[:-8]
        if only and t not in only:
            continue
        if only or (pd.read_parquet(f, columns=["close"])["close"] <= 0).any():
            out.append(t)
    return out


def diagnose(t, target_day):
    old = pd.read_parquet(os.path.join(SLICES, f"{t}.parquet"))
    old["date"] = pd.to_datetime(old["date"]).dt.normalize()
    new = _fetch_us_range_yfinance(t, "1900-01-01", target_day)
    r = {"ticker": t, "old_rows": len(old), "old_start": str(old["date"].min().date()),
         "old_end": str(old["date"].max().date()), "old_nonpos": int((old["close"] <= 0).sum())}
    if new is None or new.empty:
        r["status"] = "no_data"
        return r, None
    new["date"] = pd.to_datetime(new["date"]).dt.normalize()
    m = old.merge(new, on="date", suffixes=("_o", "_n"))
    post = m[m["date"] >= "2010-01-01"]
    rel = ((post["close_o"] - post["close_n"]).abs() / post["close_n"].abs())
    r.update({"new_rows": len(new), "new_start": str(new["date"].min().date()),
              "new_end": str(new["date"].max().date()), "new_nonpos": int((new["close"] <= 0).sum()),
              "old_only_rows": int((~old["date"].isin(new["date"])).sum()),
              "post2010_median_rel": float(rel.median()) if len(rel) else None,
              "post2010_max_rel": float(rel.max()) if len(rel) else None})
    ok = r["new_nonpos"] == 0 and pd.Timestamp(r["new_end"]) >= pd.Timestamp(r["old_end"]) - pd.Timedelta(days=5)
    # 新历史起点晚一年以上：可能是代码复用（旧段属另一家公司，应删，如 SN），也可能是改名后旧代码只剩残段
    # （如 EQR→VMRK，替换会删光历史）—— 程序分不清，不自动替换，列出人工复核后用 --only --force-short 处理
    short = pd.Timestamp(r["new_start"]) > pd.Timestamp(r["old_start"]) + pd.Timedelta(days=365)
    r["status"] = "reject" if not ok else ("review" if short and not FORCE_SHORT else "ok")
    return r, (new if r["status"] == "ok" else None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--only", nargs="+")
    ap.add_argument("--force-short", action="store_true", help="复核确认后，允许新历史明显短于旧切片的整只替换")
    args = ap.parse_args()
    global FORCE_SHORT
    FORCE_SHORT = args.force_short
    target_day = _us_target_trading_day()
    todo = targets(set(args.only or []))
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    results, ready = [], {}
    for i, t in enumerate(todo, 1):
        try:
            r, new = diagnose(t, target_day)
        except Exception as e:
            r, new = {"ticker": t, "status": "error", "error": str(e)[:120]}, None
        results.append(r)
        if new is not None:
            ready[t] = new
        if i % 50 == 0:
            print(f"  诊断 {i}/{len(todo)}，可替换 {len(ready)}", flush=True)
        time.sleep(0.3)
    rep = os.path.join(QUANT_DATA, "us", f"refetch_report_{stamp}.json")
    with open(rep, "w", encoding="utf-8") as fh:
        json.dump(results, fh, ensure_ascii=False, indent=1)
    d = pd.DataFrame(results)
    print(f"\n诊断 {len(todo)} 只 | 状态 {d['status'].value_counts().to_dict()} | 报告 {rep}")
    rv = d[d["status"] == "review"]
    if len(rv):
        print(f"  待人工复核（新历史起点晚一年以上，未替换）{len(rv)} 只：")
        print(rv[["ticker", "old_start", "old_end", "new_start", "new_end", "old_only_rows"]].to_string(index=False))
    if "post2010_median_rel" in d:
        ok = d[d["status"] == "ok"]
        print(f"  2010 后收盘相对差：中位数的中位 {ok['post2010_median_rel'].median():.4%}，"
              f"单只最大差的中位 {ok['post2010_max_rel'].median():.4%}，最大 {ok['post2010_max_rel'].max():.2%}")
        print(f"  旧切片独有行（将随整只替换丢弃）合计 {int(ok['old_only_rows'].sum())}")
        big = ok.sort_values("post2010_max_rel", ascending=False).head(8)
        print(big[["ticker", "old_start", "new_start", "old_nonpos", "old_only_rows", "post2010_max_rel"]].to_string(index=False))
    rej = d[~d["status"].isin(["ok", "review"])]
    if len(rej):
        print("  跳过：", rej[["ticker", "status"]].to_dict("records"))
    if not args.apply or not ready:
        return
    bk = os.path.join(QUANT_DATA, "us", f"_backup_refetch_{stamp}")
    os.makedirs(bk)
    for t in ready:
        src = os.path.join(SLICES, f"{t}.parquet")
        shutil.copy2(src, bk)
        assert pd.read_parquet(src).equals(pd.read_parquet(os.path.join(bk, f"{t}.parquet")))
    n = 0
    for t, new in ready.items():
        df = validate_schema(new.sort_values("date").reset_index(drop=True), "us_stock", symbol=t,
                             source="refetch_us_history_yfinance")
        if df is None or df.empty:
            print(f"  跳过 {t}：schema 校验未通过")
            continue
        atomic_write_parquet(os.path.join(SLICES, f"{t}.parquet"), df, index=False)
        n += 1
    print(f"已替换 {n}/{len(ready)} 只；备份 {bk}")


if __name__ == "__main__":
    main()
