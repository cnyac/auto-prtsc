"""补齐 2026-05-14 ~ 2026-06-15 沪市+北交所拉取事故造成的历史缺口（A 股个股切片）。

背景：catch_up_update 在这 23 个交易日里对沪市(60xxxx/68xxxx)和北交所(92xxxx)静默
写入失败（深市 000/002/003/300 完全未受影响）。范围经精确扫描 + 人工确认锁定为
2096 只标的（沪市 1786 + 北交所 310），排除了 255 只与事故无关的"两端都无数据"
标的（早退市/未上市，不能借机填补无关历史缺口）和 32 只"边界干净但只缺 1~17 天"
的个别停牌标的（停牌本就无行情，不能凭空造数据）。

本脚本自行重新扫描 quant_data/slices/ 计算受影响标的与各自缺失的日期（不依赖任何
外部清单文件），保证可重复、可审计。分类逻辑与人工核实时使用的完全一致：
  - clean_boundary：该标的在窗口前一交易日(05-13)有数据，且窗口后一交易日(06-16)
    要么有数据并恰好从 06-16 开始衔接，要么之后再无数据（尚未被后续更新覆盖）
  - 目标标的 = 市场在 {SH, BJ} 且 clean_boundary 且窗口内缺失天数 >= 18
  - 无法归类的（边界不干净但缺失天数较多，可能是新股/临时停牌等特殊情况）一律跳过
    并打印，不凭猜测处理

默认 dry-run，只打印计划，不调用 API、不写盘。--apply 才会真正调用 pro.daily 并写入。

数据口径：
  - pro.daily 不复权原始值，vol(手)×100→股，amount(千元)×1000→元
  - 振幅、换手率：本次统一填 NaN（不复制 catch_up_update 把 pct_chg 误写进振幅列的
    bug，也不为这 23 天单独计算换手率/振幅制造"仅这段时间精确、其他时期不精确"的
    更隐蔽的不一致——两列的全库修复是独立任务）
  - 只补各自缺失的具体日期，不会对已有的合法数据行做任何改动
"""
import argparse
import os
import sys
import time

import pandas as pd
import exchange_calendars as ec

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config as _cfg
from slice_schema import validate_schema

SLICES_DIR = os.path.join(_cfg.QUANT_DATA, "slices")

WINDOW_START = "2026-05-14"
WINDOW_END = "2026-06-15"

SH_PREFIXES = ("600", "601", "603", "605", "688", "689", "900")  # 689=科创板CDR(如689009 九号CDR)，仍是SSE标的
BJ_PREFIXES = ("92",)
SZ_PREFIXES = ("000", "001", "002", "003", "300", "301", "200")

COLUMNS = ["日期", "股票代码", "开盘", "收盘", "最高", "最低",
           "成交量", "成交额", "振幅", "涨跌幅", "涨跌额", "换手率", "symbol"]


def market_of(code: str) -> str:
    if code.startswith(SH_PREFIXES):
        return "SH"
    if code.startswith(BJ_PREFIXES):
        return "BJ"
    if code.startswith(SZ_PREFIXES):
        return "SZ"
    return "OTHER"


def compute_window_sessions():
    cal = ec.get_calendar("XSHG")
    sessions = pd.DatetimeIndex(cal.sessions_in_range("2026-01-01", "2026-07-28")).normalize()
    window = sessions[(sessions >= WINDOW_START) & (sessions <= WINDOW_END)]
    prev_day = sessions[sessions < WINDOW_START].max()
    next_day = sessions[sessions > WINDOW_END].min()
    return window, prev_day, next_day


def scan_targets():
    """重新扫描切片目录，返回 (targets: {code: [missing_date_str,...]}, ambiguous: [(code, reason)])"""
    window, prev_day, next_day = compute_window_sessions()
    files = sorted(f for f in os.listdir(SLICES_DIR) if f.endswith(".parquet"))

    targets = {}
    ambiguous = []
    n_zombie = n_noise = 0

    for fn in files:
        code = fn[:-len(".parquet")]
        mkt = market_of(code)
        fp = os.path.join(SLICES_DIR, fn)
        d = pd.read_parquet(fp, columns=["日期"])
        have = pd.to_datetime(d["日期"]).dt.normalize()
        have_set = set(have)
        missing = [s for s in window if s not in have_set]
        if not missing:
            continue

        has_prev = prev_day in have_set
        after = have[have > pd.Timestamp(WINDOW_END)]
        has_after = len(after) > 0
        resumes_clean = has_after and after.min() == next_day
        clean_boundary = has_prev and (resumes_clean or not has_after)

        if mkt == "SZ":
            # 深市已核实完全不在本次事故范围内（0 只匹配 clean+缺>=18 模式）。
            # 若某只深市标的居然也命中了事故模式，这就是"发现与前提不符"，
            # 不能沉默跳过，必须报出来人工核实。
            if clean_boundary and len(missing) >= 18:
                ambiguous.append((code, mkt, len(missing), has_prev, has_after, resumes_clean))
            continue

        if mkt not in ("SH", "BJ"):
            # 前缀识别不到的标的（理论上不该出现，全库前缀已核实只有 60/00/30/68/92）
            # 一律报出来，不能因为分类器认不出就悄悄丢掉真实缺口。
            ambiguous.append((code, mkt, len(missing), has_prev, has_after, resumes_clean))
            continue

        if clean_boundary and len(missing) >= 18:
            targets[code] = [s.strftime("%Y-%m-%d") for s in missing]
        elif not clean_boundary and not has_prev and not has_after:
            n_zombie += 1  # 两端都无数据：与事故无关的历史缺口，不碰
        elif clean_boundary and len(missing) < 18:
            n_noise += 1  # 干净边界但缺得少：疑似个别停牌，不碰
        else:
            ambiguous.append((code, mkt, len(missing), has_prev, has_after, resumes_clean))

    print(f"[scan] 目标标的 = {len(targets)} (沪市+北交所, 边界干净, 缺>=18天)")
    print(f"[scan] 排除-两端无数据(与事故无关) = {n_zombie}")
    print(f"[scan] 排除-边界干净但缺<18天(疑似个别停牌) = {n_noise}")
    print(f"[scan] 无法归类(跳过,不猜测) = {len(ambiguous)}")
    for row in ambiguous:
        print(f"    ambiguous: {row}")
    return targets, window


def dry_run_report(targets, window):
    by_mkt = {}
    for code in targets:
        m = market_of(code)
        by_mkt.setdefault(m, 0)
        by_mkt[m] += 1
    print(f"\n[dry-run] 将补 {len(targets)} 只标的，按市场: {by_mkt}")
    print(f"[dry-run] 窗口内共 {len(window)} 个交易日，预计发起 {len(window)} 次 pro.daily 调用")
    total_missing_days = sum(len(v) for v in targets.values())
    print(f"[dry-run] 预计最多写入 {total_missing_days} 行（实际以 pro.daily 当天是否有该标的行情为准，"
          f"真正停牌的日子 pro.daily 本就不会返回该行，不会被写入）")
    print("[dry-run] 未调用任何 API，未写入任何文件。加 --apply 才会真正执行。")


def build_row(code, r):
    pct_chg = r.get("pct_chg")
    change = r.get("change")
    return {
        "日期": pd.to_datetime(str(r["trade_date"])),
        "股票代码": code,
        "开盘": float(r["open"]),
        "收盘": float(r["close"]),
        "最高": float(r["high"]),
        "最低": float(r["low"]),
        "成交量": float(r["vol"]) * 100,
        "成交额": float(r["amount"]) * 1000,
        "振幅": float("nan"),
        "涨跌幅": float(pct_chg) if pd.notna(pct_chg) else float("nan"),
        "涨跌额": float(change) if pd.notna(change) else float("nan"),
        "换手率": float("nan"),
        "symbol": code,
    }


def apply_backfill(targets, window):
    import tushare as ts
    if not _cfg.TUSHARE_TOKEN:
        print("错误: 未读取到 TUSHARE_TOKEN，检查 .env", file=sys.stderr)
        sys.exit(1)
    pro = ts.pro_api(_cfg.TUSHARE_TOKEN)

    staged = {}  # code -> list of row dicts
    api_calls = 0
    for day in window:
        day_ymd = day.strftime("%Y%m%d")
        day_str = day.strftime("%Y-%m-%d")
        print(f"  拉取 {day_ymd} 全市场快照...")
        df = pro.daily(trade_date=day_ymd)
        api_calls += 1
        if df is None or df.empty:
            print(f"    警告: {day_ymd} 返回空，本日无法补（该日所有目标标的都会缺这一天）")
            continue
        df = df.copy()
        df["code"] = df["ts_code"].str.rsplit(".", n=1).str[0]
        hit = 0
        for _, r in df.iterrows():
            code = r["code"]
            if code not in targets:
                continue
            if day_str not in targets[code]:
                continue  # 这只标的这一天本来就不缺，不碰
            close = float(r["close"])
            if close == 0:
                continue  # 与现有管道一致：0 收盘价视为异常行，跳过
            staged.setdefault(code, []).append(build_row(code, r))
            hit += 1
        print(f"    {day_ymd}: 命中 {hit} 只目标标的")
        time.sleep(0.2)

    print(f"\n[apply] API 调用次数 = {api_calls}")
    print(f"[apply] 涉及标的数（实际有新行可写）= {len(staged)}")

    written_files = 0
    written_rows = 0
    for code, rows in staged.items():
        fp = os.path.join(SLICES_DIR, f"{code}.parquet")
        existing = pd.read_parquet(fp)
        new_df = pd.DataFrame(rows, columns=COLUMNS)
        # dtype 对齐到既有文件
        for col in COLUMNS:
            if col in existing.columns:
                try:
                    new_df[col] = new_df[col].astype(existing[col].dtype)
                except (ValueError, TypeError):
                    pass  # 日期/object 列走默认推断即可
        new_df["日期"] = pd.to_datetime(new_df["日期"])

        validated = validate_schema(new_df, "a_stock", symbol=code, source="backfill_gap")
        if validated is None:
            print(f"  ✗ {code}: schema 校验拒绝，跳过写入")
            continue
        new_df = validated

        merged = pd.concat([existing, new_df], ignore_index=True)
        merged["日期"] = pd.to_datetime(merged["日期"])
        before_dedupe = len(merged)
        merged = merged.drop_duplicates(subset=["日期"], keep="first")
        if len(merged) != before_dedupe:
            print(f"  警告: {code} 合并后出现重复日期，已按 keep=first 去重"
                  f" ({before_dedupe} -> {len(merged)})")
        merged = merged.sort_values("日期").reset_index(drop=True)

        tmp_fp = fp + ".tmp"
        merged.to_parquet(tmp_fp, index=False)
        os.replace(tmp_fp, fp)
        written_files += 1
        written_rows += len(new_df)

    print(f"\n[apply] 完成: 写入 {written_files} 个文件, 新增 {written_rows} 行")


def main():
    ap = argparse.ArgumentParser(description="补齐 2026-05-14~2026-06-15 沪市+北交所拉取事故缺口")
    ap.add_argument("--apply", action="store_true", help="真正调用 API 并写入（默认只 dry-run）")
    args = ap.parse_args()

    targets, window = scan_targets()
    if not targets:
        print("没有需要补的标的，退出。")
        return

    if not args.apply:
        dry_run_report(targets, window)
        return

    print(f"\n=== 开始补数: {len(targets)} 只标的, {len(window)} 个交易日 ===")
    apply_backfill(targets, window)


if __name__ == "__main__":
    main()
