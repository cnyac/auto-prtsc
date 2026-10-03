"""
一次性维护脚本：清理 quant_data/slices/ 中的 NaT 脏行。

Owner: 项目维护者。安全默认：只扫描，不带 --apply 不写盘。
移除条件：NaT 根因确认修复、全库只读复查无残留，并确认事故备份可恢复后退役。
2026-10-03 整理：尚无完整结案证据，保留；不因目录整理运行此脚本。

背景：约 262 个 A 股个股切片各含 1 行垃圾数据——日期列为 NaT，
开盘/收盘/最高/最低/成交量/成交额/振幅/涨跌幅/涨跌额/换手率 全为 NaN，
股票代码为 None，只有 symbol 列有值。根因未定位，本脚本只做清理。

用法：
    python scripts/maintenance/clean_nat_rows.py --scan            # 只扫描，打印清单，不写任何文件
    python scripts/maintenance/clean_nat_rows.py --dry-run          # 默认动作，等价于 --scan + 详细报告
    python scripts/maintenance/clean_nat_rows.py --apply            # 实际执行：备份 -> 清理 -> 逐文件校验

安全设计：
- 默认 --dry-run，不加 --apply 绝不写数据。
- --apply 前先把所有将被修改的文件备份到 quant_data/.backup_nat_<timestamp>/，
  并逐个校验备份可读、行数一致，校验不过整体中止。
- 清理后逐文件校验：行数减少量恰好等于脏行数、无残留脏行、
  其余行与备份逐值相同（DataFrame.equals）、列集合与 dtype 不变。
  任一校验失败 -> 立即从备份恢复该文件并中止，报告失败原因。
- 只删脏行，不 reset_index、不排序、不改列/dtype（保留既存的非单调索引）。
"""

import argparse
import shutil
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT))
from config import QUANT_DATA
SLICES_DIR = Path(QUANT_DATA) / "slices"

# OHLC 及相关数值列 —— 若日期为 NaT 或这些列全为 NaN，判定为脏行
NUMERIC_COLS = [
    "开盘", "收盘", "最高", "最低", "成交量", "成交额", "振幅", "涨跌幅", "涨跌额", "换手率",
]


def find_bad_rows(df: pd.DataFrame) -> pd.Index:
    """返回脏行的 index label 集合：日期为 NaT 或数值列全为 NaN。"""
    date_nat = df["日期"].isna()
    numeric_all_nan = df[NUMERIC_COLS].isna().all(axis=1)
    bad_mask = date_nat | numeric_all_nan
    return df.index[bad_mask]


def scan(verbose: bool = True):
    """扫描全库，返回 {code: bad_index_labels} 字典（只含有脏行的文件）。"""
    files = sorted(SLICES_DIR.glob("*.parquet"))
    results = {}
    errors = []
    for fp in files:
        try:
            df = pd.read_parquet(fp)
        except Exception as e:
            errors.append((fp.name, str(e)))
            continue
        bad_idx = find_bad_rows(df)
        if len(bad_idx) > 0:
            results[fp.stem] = {
                "path": fp,
                "bad_index_labels": list(bad_idx),
                "n_rows_total": len(df),
                "n_bad": len(bad_idx),
            }
    if verbose:
        print(f"扫描完成：共 {len(files)} 个切片文件")
        print(f"含脏行的文件数：{len(results)}")
        total_bad = sum(v["n_bad"] for v in results.values())
        print(f"脏行总数：{total_bad}")
        multi_bad = {k: v for k, v in results.items() if v["n_bad"] != 1}
        if multi_bad:
            print(f"⚠️ 脏行数 != 1 的文件（{len(multi_bad)} 个）：")
            for k, v in multi_bad.items():
                print(f"    {k}: {v['n_bad']} 行, index={v['bad_index_labels']}")
        if errors:
            print(f"⚠️ 读取失败的文件（{len(errors)} 个）：")
            for name, err in errors:
                print(f"    {name}: {err}")
    return results, errors


def load_reference_list(ref_path: Path) -> set:
    codes = set()
    if not ref_path.exists():
        return codes
    for line in ref_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        # 参考清单里数据行前面带行号+tab（cat -n 格式）或纯代码；只取纯 6 位数字代码行
        parts = line.split()
        candidate = parts[-1] if parts else ""
        if candidate.isdigit() and len(candidate) == 6:
            codes.add(candidate)
    return codes


def do_backup(codes_to_files: dict, backup_dir: Path) -> bool:
    """备份所有将被修改的文件，逐个校验行数一致。返回是否全部通过。"""
    backup_dir.mkdir(parents=True, exist_ok=False)
    print(f"备份目录：{backup_dir}")
    all_ok = True
    for code, info in codes_to_files.items():
        src = info["path"]
        dst = backup_dir / src.name
        shutil.copy2(src, dst)
        # 校验：可读 + 行数一致
        try:
            orig_df = pd.read_parquet(src)
            backup_df = pd.read_parquet(dst)
        except Exception as e:
            print(f"❌ 备份校验失败（读取异常） {code}: {e}")
            all_ok = False
            continue
        if len(orig_df) != len(backup_df):
            print(f"❌ 备份校验失败（行数不一致） {code}: 原始={len(orig_df)} 备份={len(backup_df)}")
            all_ok = False
            continue
        if not orig_df.equals(backup_df):
            print(f"❌ 备份校验失败（内容不一致） {code}")
            all_ok = False
            continue
    if all_ok:
        print(f"备份校验通过：{len(codes_to_files)} 个文件全部可读、行数/内容一致")
    return all_ok


def clean_one_file(code: str, info: dict, backup_dir: Path) -> tuple:
    """清理单个文件，返回 (success: bool, message: str)。"""
    src = info["path"]
    backup_path = backup_dir / src.name

    orig_df = pd.read_parquet(src)
    bad_idx = find_bad_rows(orig_df)
    n_bad_before = len(bad_idx)
    expected_rows_after = len(orig_df) - n_bad_before

    cleaned_df = orig_df.drop(index=bad_idx)

    # 原子写
    tmp_path = src.with_suffix(".parquet.tmp")
    cleaned_df.to_parquet(tmp_path)
    import os
    os.replace(tmp_path, src)

    # ---- 逐文件校验 ----
    new_df = pd.read_parquet(src)

    # 1) 行数恰好减少预期数量
    if len(new_df) != expected_rows_after:
        return False, f"行数校验失败：预期 {expected_rows_after}，实际 {len(new_df)}"

    # 2) 无残留脏行
    remaining_bad = find_bad_rows(new_df)
    if len(remaining_bad) > 0:
        return False, f"仍有 {len(remaining_bad)} 行脏行残留"

    # 3) 其余行逐值不变：backup 去掉脏行后应与 new_df 完全相同（含 index）
    backup_df = pd.read_parquet(backup_path)
    backup_cleaned = backup_df.drop(index=bad_idx)
    if not backup_cleaned.equals(new_df):
        return False, "其余行内容与备份不一致（非脏行被意外改动）"

    # 4) 列集合、dtype 未变
    if list(backup_df.columns) != list(new_df.columns):
        return False, f"列集合改变：备份={list(backup_df.columns)} 新={list(new_df.columns)}"
    if not backup_cleaned.dtypes.equals(new_df.dtypes):
        return False, f"dtype 改变：备份={backup_cleaned.dtypes.to_dict()} 新={new_df.dtypes.to_dict()}"

    return True, f"OK：{n_bad_before} 行脏行已删除，剩余 {len(new_df)} 行，逐值校验通过"


def main():
    parser = argparse.ArgumentParser(description="清理 quant_data/slices/ 中的 NaT 脏行")
    parser.add_argument("--apply", action="store_true", help="实际执行备份+清理（默认只扫描/dry-run）")
    parser.add_argument("--scan", action="store_true", help="只扫描，等价于不加 --apply")
    parser.add_argument(
        "--reference",
        type=str,
        default=None,
        help="参考清单路径（可选），用于扫描结果比对差异",
    )
    args = parser.parse_args()

    print(f"切片目录：{SLICES_DIR}")
    results, errors = scan(verbose=True)

    if args.reference:
        ref_codes = load_reference_list(Path(args.reference))
        found_codes = set(results.keys())
        only_in_ref = ref_codes - found_codes
        only_in_scan = found_codes - ref_codes
        print(f"\n参考清单数量：{len(ref_codes)}；本次扫描数量：{len(found_codes)}")
        if only_in_ref:
            print(f"仅在参考清单、本次未发现（{len(only_in_ref)}）：{sorted(only_in_ref)}")
        if only_in_scan:
            print(f"本次新发现、不在参考清单（{len(only_in_scan)}）：{sorted(only_in_scan)}")
        if not only_in_ref and not only_in_scan:
            print("扫描结果与参考清单完全一致。")

    if not args.apply:
        print("\n[dry-run] 未加 --apply，不做任何写入。")
        return 0

    if not results:
        print("\n没有需要清理的文件，退出。")
        return 0

    # ---- 备份 ----
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = Path(QUANT_DATA) / f".backup_nat_{ts}"
    print(f"\n开始备份 {len(results)} 个文件...")
    backup_ok = do_backup(results, backup_dir)
    if not backup_ok:
        print("\n❌ 备份校验未全部通过，中止任务，不做任何清理。")
        return 1

    # ---- 清理 + 逐文件校验 ----
    print(f"\n开始清理 {len(results)} 个文件...")
    success_count = 0
    fail_list = []
    for code, info in results.items():
        ok, msg = clean_one_file(code, info, backup_dir)
        if ok:
            success_count += 1
            print(f"  [OK] {code}: {msg}")
        else:
            print(f"  [FAIL] {code}: {msg} —— 正在从备份恢复...")
            shutil.copy2(backup_dir / info["path"].name, info["path"])
            fail_list.append((code, msg))
            print(f"  [RESTORED] {code} 已从备份恢复")

    print(f"\n清理完成：成功 {success_count} / {len(results)}，失败 {len(fail_list)}")
    if fail_list:
        print("失败清单：")
        for code, msg in fail_list:
            print(f"  {code}: {msg}")
        print("\n任务未完全成功，请检查失败文件（已恢复原状）。")
        return 1

    print(f"\n全部成功。备份目录：{backup_dir}")
    print("回滚命令（如需整体撤销）：")
    print(f'  Copy-Item "{backup_dir}\\*" "{SLICES_DIR}\\" -Force')
    return 0


if __name__ == "__main__":
    sys.exit(main())
