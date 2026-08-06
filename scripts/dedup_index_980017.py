"""
一次性维护脚本：把 `sz980017` 与 `980017.CNI`（同一只国证芯片指数的两份切片）并成一份。

背景（docs/数据待办.md 第 6.2 条）：2026-08-06 按国证官网权威名修正 `.CNI` 名称后，
这层重复显形——两份文件现在都叫「国证芯片」，收盘逐值相同。

**保留 `980017.CNI`，删除 `sz980017`**，理由：

1. `tdx_db` 里 `.CNI` 是通达信原生可取的形式（provenance=`tdx`），且历史深得多
   （3985 行回到 2010-01-04，vs `sz980017` 1684 行且只回到 2019-06-03）；
   `sz980017` 在 TDX 里是 `legacy_fallback`（通达信取 `980017.SZ` 取不到，拿现有源拷的），
   下次 `tdx_backfill --force` 会把它重新覆盖成现有源的浅版本 → 留它等于早晚丢 9 年历史。
2. 周线库 `index_slices_weekly/` 里也只有 `980017.CNI`，没有 `sz980017`。
3. 与另外 15 只 `.CNI` 兄弟命名一致。
4. 两个库必须同名——前端选中的代码要在「现有库/通达信库」两边都能落到文件上，
   否则切库即报"数据不存在"。

单位安全性（已实测，见脚本内校验）：
- **主库**两份的 OHLC/成交量/成交额逐值一致（最大相对差 2.5e-7），`sz` 多出 24 天
  （2026-07-02~08-04，已逐列与 Tushare `980017.SZ` 对账）→ 合并这 24 天进 `.CNI`。
- **TDX 库**两份的成交量差整 1e4、成交额差 1e3（`.CNI` 是通达信口径，`sz` 是现有源口径），
  **绝不能混**；好在 `.CNI` 的日期完全覆盖 `sz`（`sz` 独有 0 天）→ 直接删，不合并。

用法：
    python scripts/dedup_index_980017.py            # 默认 dry-run
    python scripts/dedup_index_980017.py --apply

安全设计：
- 默认 dry-run。--apply 前把两个库的两份切片 + 两份 manifest + provenance + 股票池
  全部备份到 quant_data/.backup_dedup_980017_<ts>/。
- 合并前强制校验重叠日逐列一致（阈值 1e-6 相对差），不过即中止，绝不硬并。
- TDX 库若出现 `sz` 独有日期（说明前提变了）→ 中止，不删。
"""

import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent

KEEP = "980017.CNI"
DROP = "sz980017"
COLS = ["开盘", "收盘", "最高", "最低", "成交量", "成交额"]
TOL = 1e-6

LIBS = {
    "主库": {
        "slices": ROOT / "quant_data" / "index_slices",
        "manifest": ROOT / "quant_data" / "index_slice_manifest.json",
        "provenance": None,
        "merge": True,      # 单位一致，合并 sz 独有日期
    },
    "TDX库": {
        "slices": ROOT / "tdx_db" / "quant_data" / "index_slices",
        "manifest": ROOT / "tdx_db" / "quant_data" / "index_slice_manifest.json",
        "provenance": ROOT / "tdx_db" / "provenance.json",
        "merge": False,     # 单位不同，且 .CNI 已完全覆盖 → 只删不并
    },
}

POOL = ROOT / "a" / "stock_pool_filtered.json"


def load_slice(path):
    df = pd.read_parquet(path)
    df["日期"] = pd.to_datetime(df["日期"])
    return df.sort_values("日期").reset_index(drop=True)


def check_overlap(keep_df, drop_df, tag):
    """重叠日逐列一致性校验。返回 (ok, 报告行, drop 独有的行)。"""
    j = keep_df.merge(drop_df, on="日期", suffixes=("_k", "_d"))
    lines = [f"    重叠 {len(j)} 天"]
    ok = True
    for c in COLS:
        if f"{c}_k" not in j.columns:
            continue
        x = j[f"{c}_d"].astype(float).values
        y = j[f"{c}_k"].astype(float).values
        denom = np.where(np.abs(y) > 1e-9, np.abs(y), np.nan)
        rel = np.nanmax(np.abs(x - y) / denom) if len(j) else 0.0
        flag = "✓" if rel <= TOL else "✗"
        if rel > TOL:
            ok = False
        lines.append(f"    {flag} {c}: 最大相对差 {rel:.3g}")
    only = drop_df[~drop_df["日期"].isin(set(keep_df["日期"]))].copy()
    lines.append(f"    {DROP} 独有日期: {len(only)} 天"
                 + (f"（{only['日期'].min().date()} ~ {only['日期'].max().date()}）" if len(only) else ""))
    return ok, lines, only


def main():
    ap = argparse.ArgumentParser(description=f"把 {DROP} 并入 {KEEP} 并删除前者")
    ap.add_argument("--apply", action="store_true", help="实际执行（默认 dry-run）")
    args = ap.parse_args()

    print("=" * 78)
    print(f"合并重复指数切片：保留 {KEEP}，删除 {DROP}")
    print("=" * 78)

    plans = {}
    for tag, cfg in LIBS.items():
        kp, dp = cfg["slices"] / f"{KEEP}.parquet", cfg["slices"] / f"{DROP}.parquet"
        print(f"\n[{tag}] {cfg['slices']}")
        if not kp.exists() or not dp.exists():
            print(f"    跳过：{'缺 ' + KEEP if not kp.exists() else ''}"
                  f"{' 缺 ' + DROP if not dp.exists() else ''}（可能已处理过）")
            continue
        keep_df, drop_df = load_slice(kp), load_slice(dp)
        print(f"    {KEEP}: {len(keep_df)} 行  {keep_df.日期.min().date()} ~ {keep_df.日期.max().date()}")
        print(f"    {DROP}: {len(drop_df)} 行  {drop_df.日期.min().date()} ~ {drop_df.日期.max().date()}")
        ok, lines, only = check_overlap(keep_df, drop_df, tag)
        for line in lines:
            print(line)

        if not ok and cfg["merge"]:
            print(f"    ✗ 重叠日不一致，超出容差 {TOL} —— 中止，不做任何改动。")
            return 1
        if not cfg["merge"] and len(only) > 0:
            print(f"    ✗ 前提不成立：不合并的库里 {DROP} 却有 {len(only)} 个独有日期，"
                  f"删了会丢数据 —— 中止。")
            return 1
        if not ok and not cfg["merge"]:
            print(f"    （重叠日不一致属预期：该库两份来自不同数据源、口径不同，"
                  f"故本库只删不并）")

        if cfg["merge"] and len(only):
            merged = (pd.concat([keep_df, only[keep_df.columns]], ignore_index=True)
                        .drop_duplicates(subset=["日期"]).sort_values("日期").reset_index(drop=True))
            merged["symbol"] = KEEP
            print(f"    → 合并后 {len(merged)} 行  {merged.日期.min().date()} ~ {merged.日期.max().date()}")
        else:
            merged = None
            print(f"    → 无需合并，直接删除 {DROP}")
        plans[tag] = (cfg, kp, dp, merged)

    if not plans:
        print("\n无可处理项。")
        return 0

    print(f"\n[股票池] {POOL}")
    pool = json.loads(POOL.read_text(encoding="utf-8"))
    pool_hit = [s for s in pool["stocks"] if s["code"] == DROP]
    print(f"    {DROP} 在池中: {bool(pool_hit)} → 将改为 {KEEP}（名称保持「国证芯片」不变）")

    if not args.apply:
        print("\n[dry-run] 加 --apply 才实际写入。")
        print("修完必须重建 A 股宽表（池里的代码变了）：")
        print("  python a/build.py --from-universe --pool a/stock_pool_filtered.json")
        return 0

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    bdir = ROOT / "quant_data" / f".backup_dedup_980017_{ts}"
    bdir.mkdir(parents=True, exist_ok=True)
    print(f"\n[备份] {bdir}")

    for tag, (cfg, kp, dp, merged) in plans.items():
        safe = tag.replace("/", "_")
        shutil.copy2(kp, bdir / f"{safe}__{KEEP}.parquet")
        shutil.copy2(dp, bdir / f"{safe}__{DROP}.parquet")
        shutil.copy2(cfg["manifest"], bdir / f"{safe}__index_slice_manifest.json")
        if cfg["provenance"] and cfg["provenance"].exists():
            shutil.copy2(cfg["provenance"], bdir / f"{safe}__provenance.json")
    shutil.copy2(POOL, bdir / "stock_pool_filtered.json")

    for tag, (cfg, kp, dp, merged) in plans.items():
        if merged is not None:
            tmp = kp.with_suffix(".parquet.tmp")
            merged.to_parquet(tmp, engine="pyarrow")
            tmp.replace(kp)
            back = load_slice(kp)
            assert len(back) == len(merged), "写后行数不符"
            assert set(back["symbol"].unique()) == {KEEP}, "写后 symbol 不符"
        dp.unlink()

        m = json.loads(cfg["manifest"].read_text(encoding="utf-8"))
        m.pop(DROP, None)
        if KEEP in m:
            cur = load_slice(kp)
            m[KEEP]["earliest_date"] = cur["日期"].min().strftime("%Y%m%d")
            m[KEEP]["latest_date"] = cur["日期"].max().strftime("%Y%m%d")
        cfg["manifest"].write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")

        if cfg["provenance"] and cfg["provenance"].exists():
            p = json.loads(cfg["provenance"].read_text(encoding="utf-8"))
            removed = [k for k in (DROP, f"index:{DROP}", f"{DROP}@w") if p.pop(k, None) is not None]
            cfg["provenance"].write_text(json.dumps(p, ensure_ascii=False, indent=0), encoding="utf-8")
            print(f"  ✓ {tag}: 切片已并/已删，manifest 已清理，provenance 移除 {removed}")
        else:
            print(f"  ✓ {tag}: 切片已并/已删，manifest 已清理")

    for s in pool["stocks"]:
        if s["code"] == DROP:
            s["code"] = KEEP
    POOL.write_text(json.dumps(pool, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  ✓ 股票池: {DROP} → {KEEP}")

    print("\n✅ 完成。备份在", bdir)
    print("   下一步必须重建 A 股宽表（池里的代码变了）：")
    print("     python a/build.py --from-universe --pool a/stock_pool_filtered.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
