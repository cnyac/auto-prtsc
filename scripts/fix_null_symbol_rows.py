"""
维护脚本：补回切片里 `symbol` 为空的行的标的标签。

背景：部分切片存在 `symbol=None` 的行（A 股这些行 `股票代码` 也是 None）。
行本身的日期与 OHLCV 都是**真实有效**的行情，缺的只是标的标签，所以要**补标签，不是删行**
——删了会在库里挖出一段真空。

危害：建宽表时 `pivot(columns='code')` 把这些无名行汇成**一列名为 NaN 的幽灵标的**
（A/美股的日线与周线宽表都中招）。它会照常参与滑窗匹配，可能作为一条无名代码的
"相似标的"出现在报告里；`pandas.to_parquet` 也会为此告警
`DataFrame has column names of mixed type`。

**当前写盘路径已不会再产生这种行**（`us/update.py:_merge_to_slices` 无条件
`sd["symbol"] = sym`，且 `slice_schema.validate_schema` 会剔除多余列，已实测验证），
故本脚本是一次性存量修复，不附带新护栏。

用法：
    python scripts/fix_null_symbol_rows.py            # 默认 dry-run，只统计
    python scripts/fix_null_symbol_rows.py --apply    # 备份 -> 补标签 -> 逐文件校验
    python scripts/fix_null_symbol_rows.py --dir quant_data/us/slices --apply   # 只修一个库

安全设计：
- 默认 dry-run，不加 --apply 绝不写文件。
- 标签取值优先用**该文件自己已有的非空 symbol**（最忠实的修复），整列全空时才回落文件名。
- 若文件已有的非空 symbol 与文件名不一致 -> 该文件属"文件名/内容不匹配"的另一类问题，
  跳过并报告，不猜。
- --apply 前逐文件备份到 <库根>/.backup_null_symbol_<ts>/。
- 写后逐文件校验：行数不变、列集合与 dtype 不变、**除 symbol/股票代码 外所有列逐值相同**、
  无残留空标签。任一条不过即从备份恢复该文件并中止。
"""

import argparse
import shutil
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent

# 已实测确认受影响的库；index/etf 与 tdx_db 的 A 股库本来就干净，列在这里也无妨（0 命中）
DEFAULT_DIRS = [
    ROOT / "quant_data" / "slices",
    ROOT / "quant_data" / "us" / "slices",
    ROOT / "tdx_db" / "quant_data" / "us" / "slices",
]

LABEL_COLS = ["symbol", "股票代码"]     # 需要一起补的标签列（A 股两列，美股只有 symbol）


def scan_file(path):
    """返回 (df, 空标签行数, 该文件的标签值, 拒绝原因)。无需修复时行数为 0。"""
    df = pd.read_parquet(path)
    if "symbol" not in df.columns:
        return df, 0, None, "无 symbol 列"
    null_mask = df["symbol"].isna()
    n = int(null_mask.sum())
    if n == 0:
        return df, 0, None, None

    stem = path.stem
    existing = df.loc[~null_mask, "symbol"].dropna().unique()
    if len(existing) == 0:
        label = stem                       # 整列全空，只能信文件名
    elif len(existing) == 1:
        label = str(existing[0])
        if label != stem:
            return df, n, None, f"已有 symbol「{label}」与文件名「{stem}」不一致，属另一类问题"
    else:
        return df, n, None, f"同一文件出现多个 symbol {list(existing)[:5]}"
    return df, n, label, None


def repair(path, df, label, backup_dir):
    """备份 → 补标签 → 校验。校验失败抛异常（已回滚）。返回补了多少行。"""
    before = df.copy(deep=True)
    backup = backup_dir / path.name
    shutil.copy2(path, backup)
    assert pd.read_parquet(backup).equals(before), f"备份与源文件不一致：{backup}"

    after = df.copy(deep=True)
    filled = 0
    null_mask = after["symbol"].isna()
    filled = int(null_mask.sum())
    for col in LABEL_COLS:
        if col in after.columns:
            after.loc[after[col].isna() & null_mask, col] = label

    tmp = path.with_suffix(".parquet.tmp")
    after.to_parquet(tmp, engine="pyarrow", compression="snappy")
    tmp.replace(path)

    # ---- 写后校验 ----
    try:
        got = pd.read_parquet(path)
        assert len(got) == len(before), f"行数变了 {len(before)} → {len(got)}"
        assert list(got.columns) == list(before.columns), "列集合/顺序变了"
        assert int(got["symbol"].isna().sum()) == 0, "仍有空 symbol"
        assert set(got["symbol"].unique()) == {label}, f"symbol 出现意外值 {got['symbol'].unique()[:5]}"
        for col in got.columns:
            if col in LABEL_COLS:
                continue
            assert got[col].dtype == before[col].dtype, f"{col} dtype 变了"
            assert got[col].equals(before[col]), f"{col} 被意外改动"
    except AssertionError:
        shutil.copy2(backup, path)
        raise
    return filled


def main():
    ap = argparse.ArgumentParser(description="补回切片中 symbol 为空的行的标的标签")
    ap.add_argument("--apply", action="store_true", help="实际执行备份+修复（默认只 dry-run）")
    ap.add_argument("--dir", action="append", help="只处理指定切片目录（可重复；默认处理内置三个库）")
    args = ap.parse_args()

    dirs = [Path(d) if Path(d).is_absolute() else ROOT / d for d in (args.dir or [])] or DEFAULT_DIRS

    print("=" * 78)
    print("补回切片中 symbol 为空的行的标的标签 —— 只补标签列，不动任何价格/成交数据")
    print("=" * 78)

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    grand_files = grand_rows = 0

    for d in dirs:
        if not d.is_dir():
            print(f"\n[跳过] 目录不存在：{d}")
            continue
        files = sorted(d.glob("*.parquet"))
        todo, refused = [], []
        for f in files:
            df, n, label, reason = scan_file(f)
            if n == 0:
                continue
            if reason:
                refused.append((f.name, n, reason))
            else:
                todo.append((f, df, label, n))

        rows = sum(n for _, _, _, n in todo)
        print(f"\n[{d}]  {len(files)} 个切片 → 需修 {len(todo)} 个（{rows} 行）"
              + (f"，拒绝 {len(refused)} 个" if refused else ""))
        for name, n, reason in refused:
            print(f"    ✗ 跳过 {name}（{n} 行）：{reason}")
        for f, _, label, n in todo[:5]:
            print(f"    · {f.name}: {n} 行 → 标为「{label}」")
        if len(todo) > 5:
            print(f"    · …… 另有 {len(todo) - 5} 个")

        grand_files += len(todo)
        grand_rows += rows

        if not args.apply or not todo:
            continue

        backup_dir = d / f".backup_null_symbol_{ts}"
        backup_dir.mkdir(parents=True, exist_ok=True)
        print(f"    [备份] {backup_dir}")
        done = 0
        for f, df, label, _n in todo:
            done += repair(f, df, label, backup_dir)
        print(f"    ✓ 已修 {len(todo)} 个文件 / {done} 行，全部通过校验")

    if not args.apply:
        print(f"\n[dry-run] 合计需修 {grand_files} 个切片 / {grand_rows} 行。加 --apply 才实际写入。")
        print("修完记得重建宽表，NaN 幽灵列才会消失：")
        print("  python a/build.py --from-universe --pool a/stock_pool_filtered.json")
        print("  python us/build.py --from-universe --pool us/stock_pool_filtered.json")
        return 0

    print(f"\n✅ 完成：共修 {grand_files} 个切片 / {grand_rows} 行。")
    print("   下一步重建宽表（否则宽表里的 NaN 列还在）：")
    print("     python a/build.py --from-universe --pool a/stock_pool_filtered.json")
    print("     python us/build.py --from-universe --pool us/stock_pool_filtered.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
