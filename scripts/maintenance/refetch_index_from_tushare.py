"""
对存在成交量单位混用（baostock vs Tushare 不一致）的指数切片，
重新从 Tushare index_daily 全量拉取并覆盖写入。

用法：
    python scripts/maintenance/refetch_index_from_tushare.py [--dry-run]

脚本会自动扫描 index_slices/ 目录，找出有明显成交量突变的切片，
并对这些切片逐一调用 Tushare index_daily 全量替换。
"""
import os, sys, time
import pandas as pd

BASE_DIR   = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
INDEX_DIR  = os.path.join(BASE_DIR, "quant_data", "index_slices")
sys.path.insert(0, BASE_DIR)

DISC_THRESHOLD = 50.0   # 相邻行比值超过此值判为突变
FETCH_START    = "20100101"


def has_discontinuity(path):
    df = pd.read_parquet(path)
    col = '成交量' if '成交量' in df.columns else 'volume'
    date_col = '日期' if '日期' in df.columns else 'date'
    if col not in df.columns:
        return False
    df_s = df.sort_values(date_col).reset_index(drop=True)
    vol = df_s[col].replace(0, pd.NA).dropna()
    if len(vol) < 2:
        return False
    for i in range(1, len(vol)):
        ratio = vol.iloc[i] / vol.iloc[i - 1]
        if ratio > DISC_THRESHOLD or ratio < 1 / DISC_THRESHOLD:
            return True
    return False


def fname_to_ts_code(fname):
    """sh930723 → 930723.SH, sz399006 → 399006.SZ, 980043.CNI → 980043.CNI"""
    stem = fname.replace(".parquet", "")
    if stem.startswith("sh"):
        return stem[2:] + ".SH"
    elif stem.startswith("sz"):
        return stem[2:] + ".SZ"
    else:
        return stem   # CNI 或其他格式


def fetch_index_from_tushare(ts_code, start_ymd, end_ymd, code_for_file):
    """从 Tushare 拉取 index_daily 全量数据，返回 DataFrame 或 None"""
    import tushare as ts
    from dotenv import load_dotenv
    load_dotenv(os.path.join(BASE_DIR, ".env"))
    token = os.environ.get("TUSHARE_TOKEN", "")
    if not token:
        print("  [error] TUSHARE_TOKEN 未设置", file=sys.stderr)
        return None

    pro = ts.pro_api(token)
    # Tushare index_daily 单次最多 5000 行，拆分年份分批拉取
    all_rows = []
    cur = start_ymd
    while cur <= end_ymd:
        # 每次拉一年
        yr = int(cur[:4])
        batch_end = min(f"{yr}1231", end_ymd)
        try:
            df = pro.index_daily(ts_code=ts_code, start_date=cur, end_date=batch_end)
            if df is not None and not df.empty:
                for _, r in df.iterrows():
                    close = float(r["close"]) if r["close"] else 0
                    if close == 0:
                        continue
                    all_rows.append({
                        "日期": pd.to_datetime(str(r["trade_date"])),
                        "开盘": float(r["open"]) if r["open"] else close,
                        "收盘": close,
                        "最高": float(r["high"]) if r["high"] else close,
                        "最低": float(r["low"]) if r["low"] else close,
                        "成交量": float(r["vol"]) if r["vol"] else 0,    # 手，原样存
                        "成交额": float(r["amount"]) if r["amount"] else 0,  # 千元，原样存
                        "symbol": code_for_file,
                    })
            time.sleep(0.3)  # 避免限频
        except Exception as e:
            print(f"  [warn] {ts_code} {cur}~{batch_end}: {str(e)[:80]}", file=sys.stderr)
        cur = f"{yr + 1}0101"

    if not all_rows:
        return None
    return pd.DataFrame(all_rows).sort_values("日期").reset_index(drop=True)


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="只显示将要重拉的文件")
    args = parser.parse_args()

    # 找出所有有突变的指数切片
    affected = []
    print("扫描指数切片...", file=sys.stderr)
    for f in sorted(os.listdir(INDEX_DIR)):
        if not f.endswith(".parquet"):
            continue
        path = os.path.join(INDEX_DIR, f)
        if has_discontinuity(path):
            affected.append(f)

    print(f"共 {len(affected)} 个切片需要重拉\n")

    if args.dry_run:
        for f in affected:
            print(f"  {f}  →  ts_code={fname_to_ts_code(f)}")
        return

    today = pd.Timestamp.today().strftime("%Y%m%d")
    success, fail = 0, 0
    for i, fname in enumerate(affected, 1):
        path = os.path.join(INDEX_DIR, fname)
        code_for_file = fname.replace(".parquet", "")
        ts_code = fname_to_ts_code(fname)
        print(f"[{i}/{len(affected)}] {fname} ({ts_code}) ...", end=" ", flush=True)

        df = fetch_index_from_tushare(ts_code, FETCH_START, today, code_for_file)
        if df is None or df.empty:
            print(f"失败（Tushare 返回空）")
            fail += 1
            continue

        # 原子写入
        tmp = path + ".tmp"
        df.to_parquet(tmp, index=False)
        os.replace(tmp, path)
        print(f"OK，{len(df)} 行")
        success += 1

    print(f"\n完成：成功 {success}，失败 {fail}")


if __name__ == "__main__":
    main()
