"""
修复切片中因 baostock ×100 bug 导致的成交量/成交额膨胀。

原理：baostock 返回的 vol 单位已是"股"，但旧代码额外 ×100，
导致这批行的成交量比 Tushare 来源的行大约 100x。
本脚本找到每个切片中的 "突变点"（相邻两行比值 >50x），
将膨胀侧（较大一侧）的行 ÷100（成交量）/÷1000（成交额），
恢复正确单位。

用法：
    python scripts/fix_volume_units.py [--dry-run] [--threshold 50]

    --dry-run   只打印会修改的文件和行数，不实际写入
    --threshold  相邻行比值阈值，超过视为突变（默认 50）
"""
import os, sys, argparse, shutil
import pandas as pd

BASE_DIR   = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SLICES_DIR = os.path.join(BASE_DIR, "quant_data", "slices")
INDEX_DIR  = os.path.join(BASE_DIR, "quant_data", "index_slices")


def find_break_idx(vol_series, threshold):
    """
    在 vol_series（已按时间排序，index 重置为 0..N-1）中
    找到第一个"突变点"：i 处 val[i] / val[i-1] > threshold（向上跳）
    或 val[i-1] / val[i] > threshold（向下掉，意味着 i-1 是膨胀段最后一行）
    返回 (break_pos, direction)：
        direction='up'   → rows >= break_pos 需要 ÷100（大值在后）
        direction='down' → rows < break_pos  需要 ÷100（大值在前）
    None 表示未找到突变。
    """
    nonzero = vol_series.replace(0, pd.NA).dropna()
    if len(nonzero) < 2:
        return None, None

    # Build mapping from original positional index back to series index
    for i in range(1, len(nonzero)):
        prev_val = nonzero.iloc[i - 1]
        curr_val = nonzero.iloc[i]
        if prev_val <= 0:
            continue
        ratio = curr_val / prev_val
        if ratio > threshold:
            # sudden upward jump at position i
            # The large (baostock) rows start at nonzero.index[i]
            return nonzero.index[i], 'up'
        if ratio < 1 / threshold:
            # sudden downward drop at position i → rows before i are large
            return nonzero.index[i], 'down'
    return None, None


def fix_file(path, threshold, dry_run, is_index):
    df = pd.read_parquet(path)
    vol_col = '成交量' if '成交量' in df.columns else 'volume'
    amt_col = '成交额' if '成交额' in df.columns else 'amount'
    date_col = '日期' if '日期' in df.columns else 'date'

    if vol_col not in df.columns:
        return False, 0

    # Sort by date, reset positional index for break detection
    df_sorted = df.sort_values(date_col).reset_index(drop=True)
    break_pos, direction = find_break_idx(df_sorted[vol_col], threshold)

    if break_pos is None:
        return False, 0

    if direction == 'up':
        mask = df_sorted.index >= break_pos
    else:  # 'down'
        mask = df_sorted.index < break_pos

    n_rows = mask.sum()
    if n_rows == 0:
        return False, 0

    if dry_run:
        print(f"  {'INDEX' if is_index else 'stock':5s}  {os.path.basename(path):30s}  "
              f"direction={direction}  rows_to_fix={n_rows}")
        return True, n_rows

    # Apply correction
    df_sorted.loc[mask, vol_col] = df_sorted.loc[mask, vol_col] / 100
    if amt_col in df_sorted.columns:
        df_sorted.loc[mask, amt_col] = df_sorted.loc[mask, amt_col] / 1000

    # Atomic write
    tmp = path + ".tmp"
    df_sorted.to_parquet(tmp, index=False)
    os.replace(tmp, path)
    return True, n_rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true",
                        help="只打印将要修改的内容，不写文件")
    parser.add_argument("--threshold", type=float, default=50.0,
                        help="相邻行成交量比值阈值，超过视为单位突变（默认 50）")
    parser.add_argument("--only-indexes", action="store_true",
                        help="只处理指数切片")
    parser.add_argument("--only-stocks", action="store_true",
                        help="只处理股票切片")
    args = parser.parse_args()

    dirs = []
    if not args.only_indexes:
        dirs.append((SLICES_DIR, False))
    if not args.only_stocks:
        dirs.append((INDEX_DIR, True))

    total_files = 0
    total_rows = 0

    for directory, is_index in dirs:
        if not os.path.isdir(directory):
            continue
        label = "指数切片" if is_index else "股票切片"
        files = [f for f in os.listdir(directory) if f.endswith(".parquet")]
        print(f"\n处理 {label} ({directory}), {len(files)} 个文件 ...", file=sys.stderr)
        fixed = 0
        for i, fname in enumerate(files, 1):
            path = os.path.join(directory, fname)
            try:
                changed, n = fix_file(path, args.threshold, args.dry_run, is_index)
                if changed:
                    fixed += 1
                    total_files += 1
                    total_rows += n
            except Exception as e:
                print(f"  [error] {fname}: {e}", file=sys.stderr)
            if i % 1000 == 0:
                print(f"  {i}/{len(files)} ...", file=sys.stderr)
        print(f"  → {fixed} 个文件{'将被' if args.dry_run else '已'}修复", file=sys.stderr)

    mode = "（dry-run）" if args.dry_run else ""
    print(f"\n完成{mode}：共修复 {total_files} 个文件，{total_rows} 行数据")


if __name__ == "__main__":
    main()
