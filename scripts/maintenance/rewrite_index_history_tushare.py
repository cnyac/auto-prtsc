"""用 Tushare index_daily 重写指数切片的既有历史（修旧爬虫 akshare 腾讯源留下的口径差）。

只动每只切片**自己已有的日期范围** [首日, 末日]：
- 两边都有的日期 → 整行（OHLC/量/额）换成 Tushare 值；Tushare 该日 OHL 有缺失则保留旧行（不拿残行覆盖好行）
- 范围内只有 Tushare 有的日期 → 补入（同样要求 OHLC 完整）
- 只有旧切片有的日期 → 保留不删，计数报告（无从核实，删数据须另行确认）
- 范围外（更早的历史、末日之后的新行情）一律不碰：更早的是刻意截掉的（如 931008.CSI 只收 2017-08-02 起），
  更新归 a/update.py

默认只诊断；--apply 才写盘，写前把要改的切片整份备份到 quant_data/_backup_index_rewrite_<时间戳>/ 并逐个校验。
只处理 quant_data/index_slices/（现有库）；tdx_db 是通达信源，不混写。

用法：
    python scripts/maintenance/rewrite_index_history_tushare.py            # 诊断全部，输出报告
    python scripts/maintenance/rewrite_index_history_tushare.py --apply    # 备份后重写有差异的切片
    python scripts/maintenance/rewrite_index_history_tushare.py --only sh000001 sz399001
"""
import argparse
import datetime
import json
import os
import shutil
import sys
import time

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
import tushare as ts  # noqa: E402
from config import TUSHARE_TOKEN, QUANT_DATA  # noqa: E402
from a.update import _index_ts_codes, INDEX_MANIFEST_PATH, _sync_manifest_dates  # noqa: E402
from sonetto.slice_schema import validate_schema  # noqa: E402

INDEX_DIR = os.path.join(QUANT_DATA, "index_slices")
TS_ROW_LIMIT = 8000
THROTTLE_SEC = 0.12
COLS = ["开盘", "收盘", "最高", "最低", "成交量", "成交额"]
PRICE_RTOL = 1e-7  # 价格相对容差：只忽略浮点噪声，0.001 级舍入差也换成 Tushare 值
VOL_RTOL = 1e-6    # 量/额相对容差：Tushare 现在比旧切片多返回几位小数（差 <1 手/千元），不算差异


def fetch_tushare(pro, symbol, start, end):
    """按 _index_ts_codes 顺序找到有行情的 ts_code，区间内全量（超 8000 行向前翻页）。"""
    for ts_code in _index_ts_codes(symbol):
        frames, cur_end = [], end
        while True:
            time.sleep(THROTTLE_SEC)
            df = pro.index_daily(ts_code=ts_code, start_date=start, end_date=cur_end)
            if df is None or df.empty:
                break
            frames.append(df)
            if len(df) < TS_ROW_LIMIT:
                break
            earliest = pd.to_datetime(df["trade_date"].min(), format="%Y%m%d")
            cur_end = (earliest - pd.Timedelta(days=1)).strftime("%Y%m%d")
        if frames:
            df = pd.concat(frames, ignore_index=True).drop_duplicates(subset=["trade_date"])
            out = pd.DataFrame({
                "日期": pd.to_datetime(df["trade_date"].astype(str), format="%Y%m%d"),
                "开盘": df["open"].astype(float), "收盘": df["close"].astype(float),
                "最高": df["high"].astype(float), "最低": df["low"].astype(float),
                "成交量": df["vol"].astype(float), "成交额": df["amount"].astype(float),
            })
            return ts_code, out
    return None, None


def diagnose(pro, fname):
    symbol = fname[:-len(".parquet")]
    old = pd.read_parquet(os.path.join(INDEX_DIR, fname))
    old["日期"] = pd.to_datetime(old["日期"])
    old = old.sort_values("日期").reset_index(drop=True)
    start, end = old["日期"].min().strftime("%Y%m%d"), old["日期"].max().strftime("%Y%m%d")
    ts_code, new = fetch_tushare(pro, symbol, start, end)
    r = {"symbol": symbol, "ts_code": ts_code, "rows": len(old), "range": f"{start}~{end}"}
    if new is None:
        r["status"] = "no_tushare"
        return r, None
    complete = new[["开盘", "收盘", "最高", "最低"]].notna().all(axis=1) & (new["收盘"] != 0)
    new_ok = new[complete]
    m = old.merge(new_ok, on="日期", how="left", suffixes=("", "_ts"), indicator=True)
    both = m["_merge"] == "both"
    price_diff = pd.Series(False, index=m.index)
    for c in ["开盘", "收盘", "最高", "最低"]:
        price_diff |= both & ((m[c] - m[c + "_ts"]).abs() > PRICE_RTOL * m[c + "_ts"].abs())
    def _same(a, b):  # 两边都缺（Tushare 个别早期行量/额即为空）视为一致
        return ((a - b).abs() <= VOL_RTOL * b.abs() + 1e-9) | (a.isna() & b.isna())
    vol_diff = both & ~_same(m["成交量"], m["成交量_ts"])
    amt_diff = both & ~_same(m["成交额"], m["成交额_ts"])
    vol_ratio = (m["成交量"] / m["成交量_ts"]).where(vol_diff & (m["成交量_ts"] > 0))
    close_d = (m["收盘"] - m["收盘_ts"]).abs()
    rel = (close_d / m["收盘_ts"]).where(both)
    only_ts = new_ok[~new_ok["日期"].isin(old["日期"])]
    r.update({
        "status": "ok",
        "overlap": int(both.sum()),
        "only_old": int((~both).sum()),
        "only_tushare_in_range": len(only_ts),
        "tushare_incomplete_rows": int((~complete).sum()),
        "price_diff_rows": int(price_diff.sum()),
        "vol_diff_rows": int(vol_diff.sum()),
        "amt_diff_rows": int(amt_diff.sum()),
        "close_max_rel_diff": float(rel.max()) if both.any() else 0.0,
        "big_close_diff_rows": int((rel > 1e-3).sum()),
        "vol_ratio_median": float(vol_ratio.median()) if vol_ratio.notna().any() else None,
        "diff_years": sorted({int(y) for y in m.loc[price_diff | vol_diff | amt_diff, "日期"].dt.year}),
    })
    r["needs_rewrite"] = bool(r["price_diff_rows"] or r["vol_diff_rows"] or r["amt_diff_rows"] or len(only_ts))
    return r, (old, new_ok)


def rewrite(symbol, old, new_ok):
    """范围内以 Tushare 为准合并；旧切片独有日期保留。返回合并后的 DataFrame。"""
    keep_old = old[~old["日期"].isin(new_ok["日期"])]
    ts_part = new_ok.copy()
    ts_part["symbol"] = symbol
    extra = [c for c in old.columns if c not in ts_part.columns]
    for c in extra:
        ts_part[c] = pd.NA
    out = pd.concat([keep_old, ts_part[old.columns]], ignore_index=True)
    out = out.sort_values("日期").reset_index(drop=True)
    out = validate_schema(out, "a_index_etf", symbol=symbol, source="rewrite_index_history_tushare")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="备份后重写（默认只诊断）")
    ap.add_argument("--only", nargs="+", help="只处理这些切片（文件名去 .parquet）")
    args = ap.parse_args()

    pro = ts.pro_api(TUSHARE_TOKEN)
    files = sorted(f for f in os.listdir(INDEX_DIR) if f.endswith(".parquet"))
    if args.only:
        files = [f for f in files if f[:-8] in set(args.only)]

    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    report_path = os.path.join(QUANT_DATA, f"index_rewrite_report_{stamp}.json")
    backup_dir = os.path.join(QUANT_DATA, f"_backup_index_rewrite_{stamp}")
    results, todo = [], {}
    for i, f in enumerate(files, 1):
        try:
            r, data = diagnose(pro, f)
        except Exception as e:
            r, data = {"symbol": f[:-8], "status": "error", "error": str(e)[:120]}, None
        results.append(r)
        if r.get("needs_rewrite"):
            todo[f] = data
        if i % 50 == 0:
            print(f"  诊断 {i}/{len(files)}，需重写 {len(todo)}", flush=True)

    with open(report_path, "w", encoding="utf-8") as fh:
        json.dump(results, fh, ensure_ascii=False, indent=1)
    st = pd.Series([r["status"] for r in results]).value_counts().to_dict()
    ok = [r for r in results if r["status"] == "ok"]
    print(f"\n诊断完成：{len(files)} 只 | 状态 {st} | 需重写 {len(todo)} 只")
    print(f"  价格有差异 {sum(r['price_diff_rows'] > 0 for r in ok)} 只 / 共 {sum(r['price_diff_rows'] for r in ok)} 行；"
          f"其中收盘相对差 >0.1% 的 {sum(r['big_close_diff_rows'] > 0 for r in ok)} 只 / {sum(r['big_close_diff_rows'] for r in ok)} 行")
    print(f"  成交量差异 {sum(r['vol_diff_rows'] for r in ok)} 行，成交额差异 {sum(r['amt_diff_rows'] for r in ok)} 行")
    print(f"  范围内 Tushare 独有（将补入） {sum(r['only_tushare_in_range'] for r in ok)} 行；"
          f"旧切片独有（保留） {sum(r['only_old'] for r in ok)} 行")
    print(f"  报告：{report_path}")
    if not args.apply or not todo:
        return

    os.makedirs(backup_dir, exist_ok=False)
    for f in todo:
        src, dst = os.path.join(INDEX_DIR, f), os.path.join(backup_dir, f)
        shutil.copy2(src, dst)
        if not pd.read_parquet(src).equals(pd.read_parquet(dst)):
            print(f"❌ 备份校验失败 {f}，中止，未写任何切片")
            return
    print(f"已备份 {len(todo)} 只到 {backup_dir}")

    done, manifest_updates = 0, {}
    for f, (old, new_ok) in todo.items():
        symbol = f[:-8]
        out = rewrite(symbol, old, new_ok)
        if out is None or out.empty:
            print(f"  跳过 {symbol}：schema 校验未通过")
            continue
        path = os.path.join(INDEX_DIR, f)
        tmp = path + ".tmp"
        out.to_parquet(tmp, engine="pyarrow")
        os.replace(tmp, path)
        manifest_updates[symbol] = (out["日期"].min().strftime("%Y%m%d"), out["日期"].max().strftime("%Y%m%d"))
        done += 1
    _sync_manifest_dates(INDEX_MANIFEST_PATH, manifest_updates)
    print(f"已重写 {done}/{len(todo)} 只；回滚：把 {backup_dir} 里的文件拷回 {INDEX_DIR}")


if __name__ == "__main__":
    main()
