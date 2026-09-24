"""
对存在成交量单位不一致的股票切片，从 Tushare daily 重新拉取并覆盖写入。

用法：
    python scripts/maintenance/refetch_stocks_from_tushare.py [--dry-run] [--threshold 50] [--start 20100101]

脚本扫描 slices/ 目录，找出仍有成交量突变的切片（v1 修复脚本遗留问题），
对这些切片用 Tushare pro.daily() 全量重拉，以 vol×100（手→股）、amount×1000（千元→元）存入。
"""
import os, sys, time, argparse
import pandas as pd

BASE_DIR   = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SLICES_DIR = os.path.join(BASE_DIR, "quant_data", "slices")
sys.path.insert(0, BASE_DIR)

NEAR_ZERO       = 1.0
DISC_THRESHOLD  = 50.0


def code_to_ts_code(code6):
    """000001 → 000001.SZ, 600000 → 600000.SH, 688001 → 688001.SH, 430000 → 430000.BJ"""
    c = str(code6).zfill(6)
    if c[:3] in ('600', '601', '603', '605', '606', '688', '689', '900'):
        return c + '.SH'
    if c[:2] in ('43', '83', '87', '88') or c[:3] in ('430', '830', '831', '832', '833', '834', '835', '836', '837', '838', '839', '870', '871', '872', '873', '874', '875', '876', '877', '878', '879'):
        return c + '.BJ'
    return c + '.SZ'


def has_discontinuity(df_s, vol_col, threshold):
    valid = df_s[vol_col][df_s[vol_col] >= NEAR_ZERO]
    if len(valid) < 2:
        return False
    for i in range(1, len(valid)):
        ratio = valid.iloc[i] / valid.iloc[i - 1]
        if ratio > threshold or ratio < 1 / threshold:
            return True
    return False


def scan_affected(threshold):
    affected = []
    files = sorted(f for f in os.listdir(SLICES_DIR) if f.endswith('.parquet'))
    print(f"扫描 {len(files)} 个股票切片...", file=sys.stderr)
    for i, fname in enumerate(files, 1):
        path = os.path.join(SLICES_DIR, fname)
        try:
            df = pd.read_parquet(path)
            vol_col = '成交量' if '成交量' in df.columns else 'volume'
            date_col = '日期' if '日期' in df.columns else 'date'
            if vol_col not in df.columns:
                continue
            df_s = df.sort_values(date_col).reset_index(drop=True)
            if has_discontinuity(df_s, vol_col, threshold):
                affected.append(fname)
        except Exception as e:
            print(f"  [skip] {fname}: {e}", file=sys.stderr)
        if i % 1000 == 0:
            print(f"  {i}/{len(files)} ...", file=sys.stderr)
    return affected


def fetch_stock_from_tushare(ts_code, start_ymd, end_ymd):
    """从 Tushare daily 拉取股票全量数据，返回 DataFrame 或 None。"""
    import tushare as ts
    from dotenv import load_dotenv
    load_dotenv(os.path.join(BASE_DIR, ".env"))
    token = os.environ.get("TUSHARE_TOKEN", "")
    if not token:
        print("  [error] TUSHARE_TOKEN 未设置", file=sys.stderr)
        return None

    pro = ts.pro_api(token)
    try:
        df = pro.daily(ts_code=ts_code, start_date=start_ymd, end_date=end_ymd)
    except Exception as e:
        print(f"  [error] {ts_code}: {e}", file=sys.stderr)
        return None

    if df is None or df.empty:
        return None

    # If result is suspiciously round (paginated), fetch year-by-year
    if len(df) >= 4900:
        print(f"  [warn] {ts_code} 返回 {len(df)} 行，改用逐年拉取...", file=sys.stderr)
        return fetch_stock_year_by_year(pro, ts_code, start_ymd, end_ymd)

    return _build_df(df)


def fetch_stock_year_by_year(pro, ts_code, start_ymd, end_ymd):
    all_rows = []
    cur_year = int(start_ymd[:4])
    end_year = int(end_ymd[:4])
    while cur_year <= end_year:
        batch_start = f"{cur_year}0101"
        batch_end   = min(f"{cur_year}1231", end_ymd)
        try:
            df = pro.daily(ts_code=ts_code, start_date=batch_start, end_date=batch_end)
            if df is not None and not df.empty:
                all_rows.append(df)
            time.sleep(0.3)
        except Exception as e:
            print(f"  [warn] {ts_code} {batch_start}~{batch_end}: {e}", file=sys.stderr)
        cur_year += 1
    if not all_rows:
        return None
    return _build_df(pd.concat(all_rows, ignore_index=True))


def _build_df(raw):
    """将 Tushare daily 原始结果转为切片格式。"""
    rows = []
    for _, r in raw.iterrows():
        close = float(r['close']) if pd.notna(r['close']) and r['close'] else 0
        if close == 0:
            continue
        vol = float(r['vol']) if pd.notna(r['vol']) and r['vol'] else 0
        amt = float(r['amount']) if pd.notna(r['amount']) and r['amount'] else 0
        rows.append({
            '日期':   pd.to_datetime(str(r['trade_date'])),
            '开盘':   float(r['open'])     if pd.notna(r['open'])     else close,
            '收盘':   close,
            '最高':   float(r['high'])     if pd.notna(r['high'])     else close,
            '最低':   float(r['low'])      if pd.notna(r['low'])      else close,
            '成交量': vol * 100,           # 手 → 股
            '成交额': amt * 1000,          # 千元 → 元
            '涨跌幅': float(r['pct_chg'])  if pd.notna(r.get('pct_chg')) else None,
            '涨跌额': float(r['change'])   if pd.notna(r.get('change'))  else None,
        })
    if not rows:
        return None
    df = pd.DataFrame(rows).sort_values('日期').reset_index(drop=True)
    return df


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run',   action='store_true', help='只显示将要重拉的文件')
    parser.add_argument('--threshold', type=float, default=DISC_THRESHOLD)
    parser.add_argument('--start',     default='20100101', help='历史起始日期 (YYYYMMDD)')
    args = parser.parse_args()

    affected = scan_affected(args.threshold)
    print(f"\n共 {len(affected)} 个切片需要重拉")

    if args.dry_run:
        for f in affected:
            code6 = f.replace('.parquet', '')
            print(f"  {f}  →  ts_code={code_to_ts_code(code6)}")
        return

    today = pd.Timestamp.today().strftime('%Y%m%d')
    success, fail = 0, 0

    for i, fname in enumerate(affected, 1):
        path   = os.path.join(SLICES_DIR, fname)
        code6  = fname.replace('.parquet', '')
        ts_code = code_to_ts_code(code6)
        print(f"[{i}/{len(affected)}] {fname} ({ts_code}) ...", end=' ', flush=True)

        df_new = fetch_stock_from_tushare(ts_code, args.start, today)
        time.sleep(0.3)

        if df_new is None or df_new.empty:
            print("失败（Tushare 返回空）")
            fail += 1
            continue

        # Merge: keep columns from original that Tushare doesn't provide (振幅, 换手率, 股票代码, symbol)
        try:
            df_old = pd.read_parquet(path)
            date_col = '日期'
            merge_cols = [c for c in ['振幅', '换手率', '股票代码', 'symbol'] if c in df_old.columns]
            if merge_cols:
                df_old_sub = df_old[[date_col] + merge_cols].copy()
                df_old_sub[date_col] = pd.to_datetime(df_old_sub[date_col])
                df_new = df_new.merge(df_old_sub, on=date_col, how='left')
        except Exception:
            pass  # if merge fails, proceed without extra columns

        tmp = path + '.tmp'
        df_new.to_parquet(tmp, index=False)
        os.replace(tmp, path)
        print(f"OK，{len(df_new)} 行")
        success += 1

    print(f"\n完成：成功 {success}，失败 {fail}")


if __name__ == '__main__':
    main()
