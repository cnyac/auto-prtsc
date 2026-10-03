"""
Owner: 项目维护者。安全默认：dry-run；--apply 才写成交量/成交额，不改价格。
移除条件：既有 a_volfix 断点及例外全部结案、独立复核通过后退役。
2026-10-03 整理：checkpoint 仍为 running，暂留；不因目录整理重跑修复。
维护脚本：用 Tushare 原值重写 A 股个股切片的「成交量 / 成交额」两列，修复单位混写。

背景（2026-07-30 用 Tushare 原值实测确认，非推断）：quant_data/slices/ 里这两列
存在多套并存的单位约定——

    时期 / 类型            成交量              成交额
    历史 ~2026-05-08       手（应 ×100）        元（正确）
    2026-05-11 ~ 05-14     手（应 ×100）        千元（应 ×1000）
    2026-05-15 起          股（正确）           元（正确）
    000004 这类            万股（应 ×10000）    千元（应 ×1000）

为什么直接覆盖而不做比值判定：ratio = 成交额/(成交量×收盘) 这类本地判据无法把
「成交量单位错」与「价格是前复权、被压低」分开——两者在 ratio ≈ 100 附近天然重叠，
怎么定判定带都是猜。Tushare 的 vol/amount 是**不复权的原始量**，与价格口径无关，
按日期对齐直接覆盖即可，零推断。

为什么只碰这两列：库内价格是 akshare 前复权（与 Tushare 前复权、通达信前复权
三方互不相同，见 docs/数据待办.md 第 4 条）。复权口径该采信谁是独立的方法论决定，
不在本脚本范围。**本脚本绝不修改价格列**，故形态匹配行为完全不变。

用法：
    python scripts/maintenance/refetch_volume_from_tushare.py --limit 20              # 试跑 20 只，不写盘
    python scripts/maintenance/refetch_volume_from_tushare.py --apply --limit 1500    # 实际写盘，本轮最多 1500 只
    python scripts/maintenance/refetch_volume_from_tushare.py --apply                 # 跑完剩余全部

断点续传：状态存 config.STATE_DIR/a_volfix.json（开发态 runtime/.update_state/）。--limit 是「本轮处理上限」，
已完成的标的下一轮自动跳过，可反复调用直到全部完成（前台 10 分钟超时下分段跑用）。

安全设计：
- 默认 dry-run，不加 --apply 绝不写数据。
- 首次修改某文件前把原件备份到 quant_data/.backup_volfix/；**已存在的备份不覆盖**，
  保证多轮续跑时备份始终是最初的原件。
- 逐文件校验：行数/index/列集合/dtype 不变、价格列与其余列逐值不变、
  被覆盖行的两列恰等于 Tushare 原值 ×100 / ×1000。任一不过即从备份恢复并记 fail。
- 库内有、Tushare 无的日期（退市整理期、停牌等）保持原值不动，计数上报，不猜。
"""

import argparse
import os
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT))

from sonetto.update_state import UpdateState  # noqa: E402
from config import QUANT_DATA

SLICES_DIR = Path(QUANT_DATA) / "slices"
BACKUP_DIR = Path(QUANT_DATA) / ".backup_volfix"
JOB = "a_volfix"

VOL_COL = "成交量"
AMT_COL = "成交额"
DATE_COL = "日期"

VOL_FACTOR = 100.0    # Tushare vol 手 -> 股
AMT_FACTOR = 1000.0   # Tushare amount 千元 -> 元

THROTTLE_SEC = 0.12   # 与 a/update.py 指数区间查询一致的节流
PAGE_LIMIT = 6000     # pro.daily 单次返回上限，命中即改逐年拉取


def build_ts_code_map(pro):
    """用 stock_basic 建 6 位代码 -> ts_code 映射，含退市/暂停上市。"""
    frames = []
    for status in ("L", "D", "P"):
        try:
            df = pro.stock_basic(exchange="", list_status=status, fields="ts_code,symbol")
            if df is not None and not df.empty:
                frames.append(df)
        except Exception as e:
            print(f"  ⚠ stock_basic(list_status={status}) 失败: {e}", file=sys.stderr)
    if not frames:
        return {}
    allb = pd.concat(frames, ignore_index=True).drop_duplicates(subset=["symbol"], keep="first")
    return dict(zip(allb["symbol"].astype(str), allb["ts_code"].astype(str)))


def guess_ts_code(code6):
    """stock_basic 里查不到时的兜底后缀推断。"""
    c = str(code6).zfill(6)
    if c[:3] in ("600", "601", "603", "605", "606", "688", "689", "900"):
        return c + ".SH"
    if c[:2] in ("43", "83", "87", "88", "92"):
        return c + ".BJ"
    return c + ".SZ"


def fetch_daily(pro, ts_code, start_ymd, end_ymd):
    """取 pro.daily 全区间原值。命中分页上限则逐年重取。返回 DataFrame 或 None。"""
    df = pro.daily(ts_code=ts_code, start_date=start_ymd, end_date=end_ymd)
    if df is None or df.empty:
        return None
    if len(df) >= PAGE_LIMIT:
        frames = []
        for year in range(int(start_ymd[:4]), int(end_ymd[:4]) + 1):
            s = max(f"{year}0101", start_ymd)
            e = min(f"{year}1231", end_ymd)
            part = pro.daily(ts_code=ts_code, start_date=s, end_date=e)
            if part is not None and not part.empty:
                frames.append(part)
            time.sleep(THROTTLE_SEC)
        if not frames:
            return None
        df = pd.concat(frames, ignore_index=True).drop_duplicates(subset=["trade_date"])
    return df


def build_expected(df_lib, ts_df):
    """按日期对齐，返回 (expected_vol, expected_amt, matched_mask)。索引对齐 df_lib。

    必须取整：Tushare vol 以手计、最多 2 位小数，×100 后数学上恒为整数（股），但
    浮点下 84971.56*100 = 8497155.999...。部分切片的「成交量」列是 int64，按列 dtype
    回写时会把它截断成 8497155（实测 688287 有 57 行踩中）。取整是精确还原而非近似。
    成交额同理防噪，保留到分。写入与校验共用这一份取整后的期望值，二者按构造一致。
    """
    ts = ts_df.copy()
    ts[DATE_COL] = pd.to_datetime(ts["trade_date"], format="%Y%m%d")
    ts = ts.drop_duplicates(subset=[DATE_COL], keep="first").set_index(DATE_COL)

    lib_dates = pd.to_datetime(df_lib[DATE_COL], errors="coerce")
    exp_vol = (lib_dates.map(ts["vol"]) * VOL_FACTOR).round(0)
    exp_amt = (lib_dates.map(ts["amount"]) * AMT_FACTOR).round(2)
    matched = exp_vol.notna() & exp_amt.notna()
    return exp_vol, exp_amt, matched


def backup_once(src: Path) -> Path:
    """首次修改前备份；已存在备份则保留原备份不覆盖（多轮续跑安全）。"""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    dst = BACKUP_DIR / src.name
    if not dst.exists():
        shutil.copy2(src, dst)
    return dst


def verify(src: Path, backup_path: Path, exp_vol, exp_amt, matched) -> tuple:
    """写盘后逐文件校验。返回 (ok, message)。"""
    new = pd.read_parquet(src)
    old = pd.read_parquet(backup_path)

    if len(new) != len(old):
        return False, f"行数改变 {len(old)} -> {len(new)}"
    if list(new.columns) != list(old.columns):
        return False, "列集合改变"
    if not new.index.equals(old.index):
        return False, "index 改变"
    if not new.dtypes.equals(old.dtypes):
        return False, "dtype 改变"

    other = [c for c in old.columns if c not in (VOL_COL, AMT_COL)]
    if not old[other].equals(new[other]):
        return False, "成交量/成交额以外的列被改动（价格列必须原封不动）"

    # 未匹配行两列保持原值
    if matched.any():
        unmatched = ~matched
    else:
        unmatched = pd.Series(True, index=new.index)
    if unmatched.any():
        if not old.loc[unmatched, [VOL_COL, AMT_COL]].equals(new.loc[unmatched, [VOL_COL, AMT_COL]]):
            return False, "Tushare 无对应日期的行被改动"

    # 匹配行等于期望值（整数列按写入时同样的取整规则比对）
    if matched.any():
        for col, exp in ((VOL_COL, exp_vol), (AMT_COL, exp_amt)):
            got = new.loc[matched, col].astype(float)
            want = exp[matched].astype(float)
            if pd.api.types.is_integer_dtype(old[col].dtype):
                want = want.round(0)
            tol = want.abs() * 1e-9 + 1e-6
            if not ((got - want).abs() <= tol).all():
                n_bad = int(((got - want).abs() > tol).sum())
                return False, f"{col} 有 {n_bad} 行不等于 Tushare 原值×系数"

    return True, "OK"


def process_one(pro, code, ts_code, apply_write):
    """处理单只。返回 (status, message, stats)。status ∈ ok/skip/fail。"""
    src = SLICES_DIR / f"{code}.parquet"
    try:
        df_lib = pd.read_parquet(src)
    except Exception as e:
        return "fail", f"读取失败: {e}", {}

    if DATE_COL not in df_lib.columns or VOL_COL not in df_lib.columns or AMT_COL not in df_lib.columns:
        return "fail", "缺少 日期/成交量/成交额 列", {}

    dates = pd.to_datetime(df_lib[DATE_COL], errors="coerce").dropna()
    if dates.empty:
        return "skip", "无有效日期行", {}

    start_ymd = dates.min().strftime("%Y%m%d")
    end_ymd = dates.max().strftime("%Y%m%d")

    try:
        ts_df = fetch_daily(pro, ts_code, start_ymd, end_ymd)
    except Exception as e:
        return "fail", f"Tushare 调用异常: {e}", {}
    if ts_df is None or ts_df.empty:
        return "fail", f"Tushare 返回空（{ts_code} {start_ymd}~{end_ymd}）", {}

    exp_vol, exp_amt, matched = build_expected(df_lib, ts_df)
    n_matched = int(matched.sum())
    n_unmatched = int((~matched).sum())
    if n_matched == 0:
        return "fail", f"无任何日期对得上（库内 {len(df_lib)} 行, TS {len(ts_df)} 行）", {}

    cur_vol = df_lib.loc[matched, VOL_COL].astype(float)
    cur_amt = df_lib.loc[matched, AMT_COL].astype(float)
    want_vol = exp_vol[matched].astype(float)
    want_amt = exp_amt[matched].astype(float)
    tol_v = want_vol.abs() * 1e-9 + 1e-6
    tol_a = want_amt.abs() * 1e-9 + 1e-6
    n_changed = int(((cur_vol - want_vol).abs() > tol_v).sum() + ((cur_amt - want_amt).abs() > tol_a).sum())

    stats = {"matched": n_matched, "unmatched": n_unmatched, "changed_cells": n_changed}

    if not apply_write:
        return "ok", f"[dry-run] 对齐 {n_matched} 行，待改单元格 {n_changed}，无对应 {n_unmatched} 行", stats

    if n_changed == 0:
        return "skip", f"两列已与 Tushare 一致（{n_matched} 行）", stats

    backup_path = backup_once(src)
    fixed = df_lib.copy()
    for col, want in ((VOL_COL, want_vol), (AMT_COL, want_amt)):
        # 整数列先取整再转，避免浮点尾差被 astype 截断掉 1（见 build_expected 注释）
        if pd.api.types.is_integer_dtype(fixed[col].dtype):
            fixed.loc[matched, col] = want.round(0).astype(fixed[col].dtype)
        else:
            fixed.loc[matched, col] = want.astype(fixed[col].dtype, errors="ignore")

    tmp = src.with_suffix(".parquet.tmp")
    fixed.to_parquet(tmp)
    os.replace(tmp, src)

    ok, msg = verify(src, backup_path, exp_vol, exp_amt, matched)
    if not ok:
        shutil.copy2(backup_path, src)
        return "fail", f"校验失败已回滚: {msg}", stats
    return "ok", f"{n_changed} 个单元格已改（{n_matched} 行对齐，{n_unmatched} 行无对应）", stats


def main():
    ap = argparse.ArgumentParser(description="用 Tushare 原值重写 A 股切片的成交量/成交额")
    ap.add_argument("--apply", action="store_true", help="实际写盘（默认 dry-run）")
    ap.add_argument("--limit", type=int, default=0, help="本轮最多处理多少只（0=不限）")
    ap.add_argument("--codes", type=str, default="", help="只处理指定代码，逗号分隔（调试用）")
    args = ap.parse_args()

    import tushare as tspkg
    from dotenv import load_dotenv
    load_dotenv(REPO_ROOT / ".env")
    token = os.environ.get("TUSHARE_TOKEN", "")
    if not token:
        print("❌ TUSHARE_TOKEN 未设置", file=sys.stderr)
        return 1
    pro = tspkg.pro_api(token)

    if args.codes:
        codes = [c.strip() for c in args.codes.split(",") if c.strip()]
    else:
        codes = sorted(p.stem for p in SLICES_DIR.glob("*.parquet"))

    print(f"切片目录：{SLICES_DIR}")
    print(f"模式：{'APPLY（写盘）' if args.apply else 'DRY-RUN（不写盘）'}　候选 {len(codes)} 只")

    print("拉取 stock_basic 建代码映射...")
    code_map = build_ts_code_map(pro)
    print(f"  stock_basic 覆盖 {len(code_map)} 只")

    today = datetime.now().strftime("%Y-%m-%d")
    st = UpdateState(JOB, today, total=len(codes), resume=True)
    if st.resumed:
        print(f"续跑：已完成 {st.done_count} 只，本轮从剩余部分开始")
    st.set_phase("按 Tushare 原值重写成交量/成交额", total=len(codes))

    processed = 0
    agg = {"ok": 0, "skip": 0, "fail": 0, "changed_cells": 0, "unmatched_rows": 0}
    fails = []

    for code in codes:
        if st.is_done(code):
            continue
        if args.limit and processed >= args.limit:
            print(f"\n达到本轮上限 --limit {args.limit}，停止。再次运行即从此处续跑。")
            break

        ts_code = code_map.get(code) or guess_ts_code(code)
        status, msg, stats = process_one(pro, code, ts_code, args.apply)
        time.sleep(THROTTLE_SEC)

        processed += 1
        agg[status] = agg.get(status, 0) + 1
        agg["changed_cells"] += stats.get("changed_cells", 0)
        agg["unmatched_rows"] += stats.get("unmatched", 0)

        if args.apply:
            st.mark(code, status, reason=msg if status == "fail" else "")
        if status == "fail":
            fails.append((code, ts_code, msg))
            print(f"  [FAIL] {code} ({ts_code}): {msg}")
        elif processed % 100 == 0:
            print(f"  进度 {processed} 只｜ok {agg['ok']} / skip {agg['skip']} / fail {agg['fail']}"
                  f"｜累计改动单元格 {agg['changed_cells']}")

    remaining = sum(1 for c in codes if not st.is_done(c)) if args.apply else len(codes) - processed
    print(f"\n本轮处理 {processed} 只：ok {agg['ok']}｜skip {agg['skip']}｜fail {agg['fail']}")
    print(f"累计改动单元格 {agg['changed_cells']}｜Tushare 无对应日期的行 {agg['unmatched_rows']}")
    if args.apply:
        print(f"剩余未完成：{remaining} 只")
        print(f"备份目录：{BACKUP_DIR}")
    if fails:
        print(f"\n失败清单（{len(fails)}）：")
        for code, ts_code, msg in fails[:50]:
            print(f"  {code} ({ts_code}): {msg}")

    if args.apply:
        st.finish("done" if remaining == 0 else "running",
                  f"本轮 {processed} 只，剩余 {remaining}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
