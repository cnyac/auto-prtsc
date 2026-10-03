# -*- coding: utf-8 -*-
"""向美股池增量补充标的 —— 命令行传 ticker，不用改代码。

    python scripts/maintenance/add_us_tickers.py "^KS11:韩国综合指数" "DRAM:Roundhill内存ETF"
    python scripts/maintenance/add_us_tickers.py --rebuild "XAUUSD:伦敦金现货"

对每个 ticker 调 update_single_stock_us 拉全量历史（外盘标的自动走 _FOREIGN_HIST_SYMBOLS
路径），成功的写进 stock_pool_filtered.json 与 slice_manifest.json。--rebuild 追加重建宽表。

幂等：已在池中的 ticker 只补名字与切片，不会重复 append。
"""
import os
import sys
import json
import argparse

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
import config as _cfg

POOL_PATH = os.path.join(_cfg.US_DATA_DIR, "stock_pool_filtered.json")
SLICES_DIR = os.path.join(_cfg.QUANT_DATA, "us", "slices")
MANIFEST_PATH = os.path.join(_cfg.QUANT_DATA, "us", "slice_manifest.json")


def parse_spec(spec):
    """'CODE:名称' → (code, name)；没写名称就用 code 自己。

    分隔符用 ':' 而不是 '='，因为 yfinance 的期货/外汇 ticker 自带 '='（GC=F、XAUUSD=X），
    用 '=' 分隔会把 'GC=F:黄金期货' 切成 code='GC'。美股 ticker 字符集不含 ':'。
    """
    code, sep, name = spec.partition(":")
    return code.strip(), (name.strip() if sep and name.strip() else code.strip())


def main():
    ap = argparse.ArgumentParser(description="向美股池增量补充标的")
    ap.add_argument("specs", nargs="+", help="ticker 或 'ticker:中文名'")
    ap.add_argument("--rebuild", action="store_true", help="完成后重建美股宽表")
    args = ap.parse_args()

    targets = [parse_spec(s) for s in args.specs]

    with open(POOL_PATH, "r", encoding="utf-8") as f:
        pool = json.load(f)
    by_code = {s["code"]: s for s in pool["stocks"]}
    print(f"现有池子: {len(by_code)} 只")

    from us.update import update_single_stock_us

    succeeded, failed = [], []
    for i, (code, name) in enumerate(targets, 1):
        print(f"\n[{i}/{len(targets)}] {code} ({name}) 拉取中...")
        try:
            ok = update_single_stock_us(code)
        except Exception as e:
            print(f"  ✗ 异常: {type(e).__name__}: {e}")
            ok = False
        slice_path = os.path.join(SLICES_DIR, f"{code}.parquet")
        if not ok or not os.path.exists(slice_path):
            print("  ✗ 拉取失败或切片未生成")
            failed.append(code)
            continue
        try:
            df = pd.read_parquet(slice_path)
        except Exception as e:
            print(f"  ✗ 切片读取失败: {e}")
            failed.append(code)
            continue
        if df.empty:
            print("  ✗ 切片为空")
            failed.append(code)
            continue
        print(f"  ✓ {len(df)} 行, {df['date'].min().date()} → {df['date'].max().date()}")
        succeeded.append((code, name, df))

    # 写回池子与 manifest
    manifest = {}
    if os.path.exists(MANIFEST_PATH):
        with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
            manifest = json.load(f)

    added, renamed = 0, 0
    for code, name, df in succeeded:
        if code in by_code:
            if by_code[code].get("name") != name:
                by_code[code]["name"] = name
                renamed += 1
        else:
            pool["stocks"].append({"code": code, "name": name, "market": "US"})
            added += 1
        manifest[code] = {
            "earliest_date": df["date"].min().strftime("%Y%m%d"),
            "latest_date": df["date"].max().strftime("%Y%m%d"),
        }

    with open(POOL_PATH, "w", encoding="utf-8") as f:
        json.dump(pool, f, ensure_ascii=False, indent=2)
    with open(MANIFEST_PATH, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    print("\n========== 汇总 ==========")
    print(f"新增: {added} 只 | 改名: {renamed} 只 | 失败: {len(failed)} → {failed}")
    print(f"池子总数: {len(pool['stocks'])}")

    if args.rebuild and succeeded:
        print("\n重建美股宽表...")
        from us.build import build_from_universe
        build_from_universe(pool_path=POOL_PATH)

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
