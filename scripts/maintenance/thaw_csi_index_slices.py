"""解冻真身在 CSI 命名空间的中证指数切片，并补回被漏掉的历史。

背景见 `a/update.py::_index_ts_codes`：`sh`/`sz` 前缀的切片里混着一批实际属于
Tushare CSI 命名空间的中证指数，查 `xxxxxx.SH` / `xxxxxx.SZ` 恒返回空，于是
**静默停更**（每次记 fail 但没人看）。2026-08-13 发现时，14 只 sh0008xx 冻结在
2024-01-08（历史尚在），16 只 sh930xxx 与 sz931800 更惨——切片里**只剩 1 行**，
manifest 却仍声称 earliest 是 2015~2021，纯属谎报。

取数侧的 `.CSI` 兜底已经修好，但它只能让这些切片"从尾巴往后接着长"，补不回
2015~2024 那段本就没落盘的历史。本脚本做那一次性的补历史。

用法：
    python scripts/maintenance/thaw_csi_index_slices.py             # dry-run，只报告
    python scripts/maintenance/thaw_csi_index_slices.py --apply     # 实际写盘

⚠ 重叠日校准闸门：合并前必须验证「切片既有行」与「CSI 取回的同日行」收盘一致
（默认 ≤0.5%）。对不上说明两边根本不是同一条序列，一律拒绝写入并报告——
sz931800 就是这么被拦下的（切片 2022-07-08 收盘 1114.62 vs CSI 同日 2349.32，
差 52.6%）。**不要因为"就一行"就放宽这个闸门**，那一行错的比对的更值得怀疑。
"""
import argparse
import json
import os
import sys
import time

import pandas as pd

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BASE_DIR)

import config as _cfg
from a.update import (
    INDEX_SLICES_DIR, INDEX_MANIFEST_PATH,
    _index_ts_codes, _target_trading_day, _reject_invalid_rows,
)
from slice_schema import validate_schema
from config import TUSHARE_TOKEN

# 只体检明显落后的切片：正常增量滞后几天的没必要花 API 配额去探。
STALE_SESSIONS = 5
# 重叠日收盘相对偏差上限，与项目其它校准闸门（target_gap_fill）取同一档
CLOSE_TOL_PCT = 0.5
PROBE_WINDOW_DAYS = 45
THROTTLE = 0.13


def _load_slice(path):
    df = pd.read_parquet(path)
    df["日期"] = pd.to_datetime(df["日期"])
    return df.sort_values("日期").reset_index(drop=True)


def _probe(pro, ts_code, start_ymd, end_ymd):
    try:
        df = pro.index_daily(ts_code=ts_code, start_date=start_ymd, end_date=end_ymd)
        return df if df is not None and not df.empty else None
    except Exception as e:
        print(f"    [warn] {ts_code} 探测失败: {str(e)[:70]}", file=sys.stderr)
        return None
    finally:
        time.sleep(THROTTLE)


def find_targets(pro, target_ymd, only=None):
    """返回 [(symbol, path, 既有DataFrame, 生效的 ts_code)] —— 只含「交易所后缀取不到数、
    但 .CSI 取得到」的切片，即被新兜底救活的那批。

    只体检明显落后的切片（省 API 配额）。但 `only` 指名时**跳过落后判定**：
    切片可能已被单只更新推到最新、却仍缺前面几年的历史（sh930651 就是这种，
    先用 `--single` 试跑过一次，末日新鲜但 2004~2024 全空）。
    """
    probe_start = (pd.Timestamp(target_ymd) - pd.Timedelta(days=PROBE_WINDOW_DAYS)).strftime("%Y%m%d")
    stale_cutoff = pd.Timestamp(target_ymd) - pd.Timedelta(days=STALE_SESSIONS * 2)

    targets = []
    files = sorted(f for f in os.listdir(INDEX_SLICES_DIR) if f.endswith(".parquet"))
    if only:
        files = [f for f in files if f[:-8] in set(only)]
        print(f"指名体检 {len(files)} 只（跳过落后判定）...")
    else:
        print(f"扫描 {len(files)} 只指数切片（只体检落后于 {stale_cutoff.date()} 的）...")
    for fname in files:
        symbol = fname[:-8]
        path = os.path.join(INDEX_SLICES_DIR, fname)
        try:
            existing = _load_slice(path)
        except Exception as e:
            print(f"  [skip] {symbol} 读取失败: {str(e)[:60]}", file=sys.stderr)
            continue
        if not only and (existing.empty or existing["日期"].max() >= stale_cutoff):
            continue

        candidates = _index_ts_codes(symbol)
        working = None
        for tc in candidates:
            if _probe(pro, tc, probe_start, target_ymd) is not None:
                working = tc
                break
        if working is None or not working.upper().endswith(".CSI"):
            continue          # 要么彻底退市（正常冻结），要么交易所后缀本来就好使
        targets.append((symbol, path, existing, working))
        print(f"  [命中] {symbol}: {candidates[0]} 空 → {working} 有数 "
              f"(切片仅 {len(existing)} 行, 末日 {existing['日期'].max().date()})")
    return targets


def fetch_full_history(pro, ts_code, symbol, end_ymd, start_ymd="20041201"):
    """单次拉全量，返回切片 schema 的 DataFrame；取不全一律返回 None。

    ⚠ 刻意**不按年分批**：实测 index_daily 单次可返回 5249 行（本批最长的一只），
    远未触顶；而分批会把 34 只 × 22 年 ≈ 750 次调用打进 Tushare 限频，触发后
    部分批次静默返回空 —— 首版就是这么产出「sh000801 停在 2024-01-08」这种
    看似成功的残缺历史的。

    ⚠ 同理，任何一次异常都**整只放弃**而不是保留已拿到的部分：半截历史合并进
    切片后无从分辨，等于用管道故障伪造了一段"该指数当年没有行情"。
    """
    for attempt in range(3):
        try:
            df = pro.index_daily(ts_code=ts_code, start_date=start_ymd, end_date=end_ymd)
            break
        except Exception as e:
            wait = 2 ** attempt + 3
            print(f"    [warn] {ts_code} 第 {attempt + 1} 次失败: {str(e)[:70]}，{wait}s 后重试",
                  file=sys.stderr)
            time.sleep(wait)
    else:
        print(f"    [error] {ts_code} 重试耗尽，整只放弃", file=sys.stderr)
        return None
    time.sleep(THROTTLE)

    if df is None or df.empty:
        return None
    if len(df) >= 8000:
        print(f"    [error] {ts_code} 返回 {len(df)} 行，疑似触到单次返回上限，"
              f"整只放弃（需改分批并逐批校验）", file=sys.stderr)
        return None

    # Tushare 对早年/冷门指数会返回 open/high/low 为 None 的行。**不拿收盘价顶替**——
    # 那是把"未知"伪造成"当天平开"，下游分不出来。转 NaN 表达未知，交给
    # _reject_invalid_rows（OHLC 全 NaN 才拒）与 validate_schema 决定去留。
    def _f(v):
        return float("nan") if v is None or pd.isna(v) else float(v)

    rows = []
    for _, r in df.iterrows():
        close = _f(r["close"])
        if pd.isna(close) or close == 0:
            continue
        rows.append({
            "日期": pd.to_datetime(str(r["trade_date"])),
            "开盘": _f(r["open"]), "收盘": close,
            "最高": _f(r["high"]), "最低": _f(r["low"]),
            # 指数切片约定：vol/amount 存 Tushare 原值（手/千元），不做换算
            "成交量": _f(r["vol"]), "成交额": _f(r["amount"]),
            "symbol": symbol,
        })
    if not rows:
        return None
    return pd.DataFrame(rows).sort_values("日期").reset_index(drop=True)


def calibrate(existing, fetched):
    """重叠日收盘校准。返回 (ok, 重叠天数, 最大偏差%)。无重叠日视为不可校准 → 拒绝。"""
    m = existing[["日期", "收盘"]].merge(
        fetched[["日期", "收盘"]], on="日期", suffixes=("_old", "_new"))
    if m.empty:
        return False, 0, float("nan")
    dev = ((m["收盘_old"] - m["收盘_new"]).abs() / m["收盘_new"] * 100)
    return bool(dev.max() <= CLOSE_TOL_PCT), len(m), float(dev.max())


def main():
    ap = argparse.ArgumentParser(description="解冻 CSI 命名空间的中证指数切片并补历史")
    ap.add_argument("--apply", action="store_true", help="实际写盘（默认只报告）")
    ap.add_argument("--only", nargs="*", help="只处理指定 symbol（如 sh930652）")
    ap.add_argument("--drop-existing", action="store_true",
                    help="丢弃切片既有行、完全以 CSI 重建（**绕过重叠日校准闸门**，"
                         "只在人工判定既有行是脏数据后使用；必须配 --only）")
    args = ap.parse_args()
    if args.drop_existing and not args.only:
        print("--drop-existing 必须配 --only：它绕过校准闸门，绝不允许对全库生效", file=sys.stderr)
        return 2

    import tushare as ts
    if not TUSHARE_TOKEN:
        print("TUSHARE_TOKEN 未设置", file=sys.stderr)
        return 1
    pro = ts.pro_api(TUSHARE_TOKEN)
    target_ymd = _target_trading_day().replace("-", "")
    print(f"目标交易日: {target_ymd}  |  模式: {'APPLY(写盘)' if args.apply else 'DRY-RUN(只报告)'}\n")

    targets = find_targets(pro, target_ymd, only=args.only)
    print(f"\n待修复 {len(targets)} 只\n" + "=" * 78)

    manifest = {}
    if os.path.exists(INDEX_MANIFEST_PATH):
        with open(INDEX_MANIFEST_PATH, "r", encoding="utf-8") as f:
            manifest = json.load(f)

    repaired, rejected, failed = [], [], []
    manifest_updates = {}

    for i, (symbol, path, existing, ts_code) in enumerate(targets, 1):
        print(f"[{i}/{len(targets)}] {symbol} ← {ts_code}")
        fetched = fetch_full_history(pro, ts_code, symbol, target_ymd)
        if fetched is None or fetched.empty:
            print("    ✗ CSI 全量拉取为空，跳过")
            failed.append(symbol)
            continue

        if args.drop_existing:
            # 人工已判定既有行是脏数据（如 sz931800 那唯一一行与 CSI 差 52.6%）。
            # 丢弃后无重叠日可校准，故这条路径**必须**由人指名，不能自动触发。
            print(f"    ⚠ --drop-existing：丢弃既有 {len(existing)} 行，完全以 {ts_code} 重建（跳过校准）")
            existing = existing.iloc[0:0]
        ok, n_overlap, max_dev = calibrate(existing, fetched)
        if args.drop_existing:
            ok, n_overlap, max_dev = True, 0, 0.0
        if not ok:
            print(f"    ✗ 校准闸门拒绝：重叠 {n_overlap} 日，收盘最大偏差 {max_dev:.4f}% "
                  f"(阈值 {CLOSE_TOL_PCT}%) —— 两边不是同一条序列，不合并")
            rejected.append((symbol, n_overlap, max_dev))
            continue

        # 重叠日两边一致（已由闸门保证），保留既有行以最小化改动
        combined = pd.concat([existing, fetched], ignore_index=True)
        combined = combined.drop_duplicates(subset=["日期"], keep="first").sort_values("日期")
        combined = _reject_invalid_rows(combined, f"thaw_csi:{symbol}")
        combined = validate_schema(combined, "a_index_etf", symbol=symbol, source="thaw_csi")
        if combined is None or combined.empty:
            print("    ✗ 被写盘防御拒绝")
            failed.append(symbol)
            continue

        added = len(combined) - len(existing)
        print(f"    ✓ 校准通过（重叠 {n_overlap} 日，最大偏差 {max_dev:.4f}%）："
              f"{len(existing)} 行 → {len(combined)} 行 (+{added})，"
              f"{combined['日期'].min().date()} ~ {combined['日期'].max().date()}")
        if args.apply:
            tmp = path + ".tmp"
            combined.to_parquet(tmp, engine="pyarrow", index=False)
            os.replace(tmp, path)
            manifest_updates[symbol] = (combined["日期"].min().strftime("%Y%m%d"),
                                         combined["日期"].max().strftime("%Y%m%d"))
        repaired.append((symbol, len(existing), len(combined)))

    if args.apply and manifest_updates:
        for symbol, (earliest, latest) in manifest_updates.items():
            entry = manifest.setdefault(symbol, {"code": symbol[2:] if symbol[:2] in ("sh", "sz") else symbol,
                                                  "name": ""})
            entry["earliest_date"] = earliest
            entry["latest_date"] = latest
        tmp = INDEX_MANIFEST_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2, ensure_ascii=False)
        os.replace(tmp, INDEX_MANIFEST_PATH)
        print(f"\nmanifest 已同步 {len(manifest_updates)} 条")

    print("\n" + "=" * 78)
    print(f"修复 {len(repaired)} | 校准拒绝 {len(rejected)} | 失败 {len(failed)}")
    for s, n_ov, dev in rejected:
        print(f"  [拒绝] {s}: 重叠 {n_ov} 日，偏差 {dev:.4f}% —— 需人工判定既有行是否为脏数据")
    if failed:
        print(f"  [失败] {', '.join(failed)}")
    if not args.apply and repaired:
        print("\n以上为 dry-run，加 --apply 才会写盘")
    return 0


if __name__ == "__main__":
    sys.exit(main())
