"""
扫描所有切片，输出成交量中位数可疑（疑似 baostock ×100 污染）的文件列表。

用法：
    python scripts/check_volume_units.py [--threshold N]

默认阈值：成交量中位数 > 10,000,000 股 视为异常。
正常股票个股中位数约 5万~200万股；正常指数（手）约 100~100万手。
baostock 污染后数值会 ×100，因此阈值设在 1000 万可有效区分。
"""
import os, sys, argparse
import pandas as pd

BASE_DIR   = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SLICES_DIR = os.path.join(BASE_DIR, "quant_data", "slices")
INDEX_DIR  = os.path.join(BASE_DIR, "quant_data", "index_slices")


def scan_dir(directory, threshold):
    results = []
    if not os.path.isdir(directory):
        return results
    files = [f for f in os.listdir(directory) if f.endswith(".parquet")]
    for i, fname in enumerate(files, 1):
        path = os.path.join(directory, fname)
        try:
            df = pd.read_parquet(path, columns=None)
            col = next((c for c in ["成交量", "volume"] if c in df.columns), None)
            if col is None:
                continue
            med = df[col].replace(0, pd.NA).dropna().median()
            if pd.isna(med):
                continue
            if med > threshold:
                results.append({
                    "file": path,
                    "name": fname,
                    "median_vol": int(med),
                    "rows": len(df),
                    "col": col,
                })
        except Exception as e:
            print(f"  [skip] {fname}: {e}", file=sys.stderr)
        if i % 1000 == 0:
            print(f"  扫描中 {i}/{len(files)} ...", file=sys.stderr)
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--threshold", type=int, default=10_000_000,
                        help="成交量中位数阈值，超过即列为可疑（默认 10,000,000）")
    args = parser.parse_args()

    print(f"阈值: {args.threshold:,}\n", file=sys.stderr)

    suspicious = []
    for label, d in [("股票切片", SLICES_DIR), ("指数切片", INDEX_DIR)]:
        print(f"扫描 {label} ({d}) ...", file=sys.stderr)
        found = scan_dir(d, args.threshold)
        for item in found:
            item["category"] = label
        suspicious.extend(found)
        print(f"  → {len(found)} 个可疑文件", file=sys.stderr)

    if not suspicious:
        print("\n未发现可疑文件。")
        return

    suspicious.sort(key=lambda x: x["median_vol"], reverse=True)
    print(f"\n{'中位数成交量':>16}  {'类别':8}  {'文件名'}")
    print("-" * 70)
    for s in suspicious:
        print(f"{s['median_vol']:>16,}  {s['category']:8}  {s['name']}")
    print(f"\n共 {len(suspicious)} 个可疑文件")


if __name__ == "__main__":
    main()
