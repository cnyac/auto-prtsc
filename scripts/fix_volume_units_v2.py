"""
修复 fix_volume_units.py 引入的双侧误差，同时修正历史错误。

问题：v1 脚本在检测突变时，如果近零值（vol < 1）出现在数据中间，
会错误地将突变点前的正确 Tushare 数据÷100，而把后面的 baostock 膨胀数据留着。
结果：前段÷100（太小）+ 后段×100（太大）= 双侧错误。

本脚本对每个有突变的切片：
1. 过滤掉近零值（< 1.0）再检测突变
2. 根据突变比值判断哪侧是错的：
   - ratio > 1000x "up"：双侧都错 → 前×100 + 后÷100
   - ratio 50-1000x "up"：只有后侧错（baostock） → 后÷100
   - ratio > 1000x "down"：双侧都错 → 前÷100 + 后×100
   - ratio 50-1000x "down"：只有前侧错（baostock） → 前÷100

用法：
    python scripts/fix_volume_units_v2.py [--dry-run] [--threshold 50]
"""
import os, sys, argparse
import pandas as pd

BASE_DIR   = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SLICES_DIR = os.path.join(BASE_DIR, "quant_data", "slices")
INDEX_DIR  = os.path.join(BASE_DIR, "quant_data", "index_slices")

NEAR_ZERO = 1.0   # 视为近零，跳过比值计算


def find_break(vol_series, threshold):
    """
    在非近零的 vol 序列中找第一个突变。
    返回 (break_pos_in_original, direction, ratio) 或 None。
    break_pos: 突变后第一行在原始排序 DataFrame 的位置索引。
    """
    valid = vol_series[vol_series >= NEAR_ZERO]
    if len(valid) < 2:
        return None
    for i in range(1, len(valid)):
        prev = valid.iloc[i - 1]
        curr = valid.iloc[i]
        ratio = curr / prev
        if ratio > threshold:
            return valid.index[i], 'up', ratio
        if ratio < 1 / threshold:
            return valid.index[i], 'down', prev / curr
    return None


def fix_file(path, threshold, dry_run):
    df = pd.read_parquet(path)
    vol_col = '成交量' if '成交量' in df.columns else 'volume'
    amt_col = '成交额' if '成交额' in df.columns else 'amount'
    date_col = '日期' if '日期' in df.columns else 'date'
    if vol_col not in df.columns:
        return False

    df_s = df.sort_values(date_col).reset_index(drop=True)
    result = find_break(df_s[vol_col], threshold)
    if result is None:
        return False

    break_pos, direction, ratio = result
    mask_post = df_s.index >= break_pos
    mask_pre  = df_s.index < break_pos

    if direction == 'up':
        if ratio > 1000:
            # 双侧错误：pre÷100导致太小，post baostock太大
            pre_action, post_action = 100, -100   # ×100 and ÷100
        else:
            # 只有 post 是 baostock 膨胀
            pre_action, post_action = 0, -100
    else:  # 'down'
        if ratio > 1000:
            # 双侧错误：pre baostock太大，post÷100太小（不常见但可能）
            pre_action, post_action = -100, 100
        else:
            # 只有 pre 是 baostock 膨胀
            pre_action, post_action = -100, 0

    if dry_run:
        fname = os.path.basename(path)
        print(f"  {fname:30s}  dir={direction}  ratio={ratio:.0f}x  "
              f"pre{'×100' if pre_action>0 else ('÷100' if pre_action<0 else ''):5s}  "
              f"post{'×100' if post_action>0 else ('÷100' if post_action<0 else ''):5s}")
        return True

    # Apply corrections
    if pre_action != 0:
        factor = 100 if pre_action > 0 else 1/100
        df_s.loc[mask_pre, vol_col] = df_s.loc[mask_pre, vol_col] * factor
        if amt_col in df_s.columns:
            amt_factor = 1000 if pre_action > 0 else 1/1000
            df_s.loc[mask_pre, amt_col] = df_s.loc[mask_pre, amt_col] * amt_factor

    if post_action != 0:
        factor = 100 if post_action > 0 else 1/100
        df_s.loc[mask_post, vol_col] = df_s.loc[mask_post, vol_col] * factor
        if amt_col in df_s.columns:
            amt_factor = 1000 if post_action > 0 else 1/1000
            df_s.loc[mask_post, amt_col] = df_s.loc[mask_post, amt_col] * amt_factor

    tmp = path + ".tmp"
    df_s.to_parquet(tmp, index=False)
    os.replace(tmp, path)
    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--threshold", type=float, default=50.0)
    parser.add_argument("--only-stocks", action="store_true")
    parser.add_argument("--only-indexes", action="store_true")
    args = parser.parse_args()

    dirs = []
    if not args.only_indexes:
        dirs.append((SLICES_DIR, "股票"))
    if not args.only_stocks:
        dirs.append((INDEX_DIR, "指数"))

    total = 0
    for directory, label in dirs:
        if not os.path.isdir(directory):
            continue
        files = [f for f in os.listdir(directory) if f.endswith(".parquet")]
        print(f"\n处理 {label}切片 ({len(files)} 个) ...", file=sys.stderr)
        fixed = 0
        for i, fname in enumerate(files, 1):
            path = os.path.join(directory, fname)
            try:
                if fix_file(path, args.threshold, args.dry_run):
                    fixed += 1
            except Exception as e:
                print(f"  [err] {fname}: {e}", file=sys.stderr)
            if i % 1000 == 0:
                print(f"  {i}/{len(files)} ...", file=sys.stderr)
        print(f"  → {fixed} 个文件{'将被' if args.dry_run else '已'}处理", file=sys.stderr)
        total += fixed

    print(f"\n完成：共 {total} 个文件")


if __name__ == "__main__":
    main()
