import urllib.request
import os
import sys
import time
import datetime
import json
import pandas as pd
import numpy as np
import duckdb
from tqdm import tqdm
import random
import re
import glob

# ==========================================
# 1. 禁用幽灵代理
# ==========================================
urllib.request.getproxies = lambda: {}
proxy_keys = ['http_proxy', 'https_proxy', 'HTTP_PROXY', 'HTTPS_PROXY', 'all_proxy', 'ALL_PROXY']
for key in proxy_keys:
    os.environ[key] = ''
os.environ['NO_PROXY'] = '*'

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE_DIR)
sys.path.insert(0, ROOT)
import config as _cfg
POOL_FILE = os.path.join(_cfg.A_DATA_DIR, "stock_pool_filtered.json")  # 前端维护的唯一股票池

# ==========================================
# 2. 代码提纯与前缀组装
# ==========================================
def get_sina_symbol(raw_code):
    pure_code = re.sub(r'\D', '', str(raw_code)).zfill(6)
    if pure_code.startswith('6'):
        return 'sh' + pure_code, pure_code
    elif pure_code.startswith(('0', '3')):
        return 'sz' + pure_code, pure_code
    elif pure_code.startswith(('4', '8', '9')):
        return 'bj' + pure_code, pure_code
    return 'sz' + pure_code, pure_code

def build_sina_foundation_database(save_path=None):
    import akshare as ak
    if save_path is None:
        save_path = os.path.join(_cfg.A_DATA_DIR, "A_Share_Daily_Close_Wide.parquet")
    print(f"[{datetime.datetime.now()}] 启动自定义股票池建库程序...")

    if not os.path.exists(POOL_FILE):
        print(f"错误：未找到股票池文件 {POOL_FILE}")
        return

    with open(POOL_FILE, 'r', encoding='utf-8') as f:
        pool = json.load(f)
    stock_list = pool['stocks']
    name_map = {s['code']: s['name'] for s in stock_list}
    print(f"股票池: {pool.get('name', '未命名')} | 共 {len(stock_list)} 只股票")

    all_close = []
    all_detail = []
    print(f"开始同步 {len(stock_list)} 只股票数据 (已开启拟人防风控)...")

    for i, item in enumerate(tqdm(stock_list)):
        code = item['code']
        try:
            sina_sym, pure_code = get_sina_symbol(code)
            # stock_zh_a_daily 返回的成交量已经是"股"，成交额已经是"元"，无需转换
            # 不复权，与 quant_data/slices 现存口径（Tushare 不复权）一致
            hist = ak.stock_zh_a_daily(symbol=sina_sym, adjust="")

            if hist is None or hist.empty:
                continue

            col_map = {}
            for en, cn in [('date', '日期'), ('open', '开盘'), ('close', '收盘'),
                           ('high', '最高'), ('low', '最低'), ('volume', '成交量'),
                           ('amount', '成交额'), ('turnover', '换手率')]:
                if cn in hist.columns:
                    col_map[cn] = en
                elif en in hist.columns:
                    col_map[en] = en
            hist = hist.rename(columns=col_map)

            temp_c = hist[['date', 'close']].tail(250).copy()
            temp_c['code'] = pure_code
            temp_c['date'] = pd.to_datetime(temp_c['date']).dt.strftime("%Y-%m-%d")
            all_close.append(temp_c)

            detail_cols = ['date', 'open', 'close', 'high', 'low', 'volume']
            for c in ['amount', 'turnover']:
                if c in hist.columns:
                    detail_cols.append(c)
            temp_d = hist[detail_cols].tail(250).copy()
            temp_d['code'] = pure_code
            temp_d['date'] = pd.to_datetime(temp_d['date']).dt.strftime("%Y-%m-%d")
            all_detail.append(temp_d)

            time.sleep(0.1)

            if (i + 1) % 60 == 0:
                rest = random.uniform(3.0, 5.0)
                print(f"\n[防风控] 已安全拉取 {i+1} 只，随机深呼吸 {rest:.2f} 秒...")
                time.sleep(rest)

        except Exception:
            continue

    if not all_close:
        print("拉取失败，未获取到有效数据。")
        return

    print("\n正在生成高维宽表矩阵...")

    full_close = pd.concat(all_close)
    full_close = full_close.drop_duplicates(subset=['date', 'code'], keep='last')
    df_wide = full_close.pivot(index='date', columns='code', values='close')
    df_wide.index = pd.to_datetime(df_wide.index)
    df_wide = df_wide.sort_index()
    df_wide = df_wide.ffill().bfill().fillna(0)
    df_wide.to_parquet(save_path)
    print(f"收盘宽表已保存: {df_wide.shape} (行x列)")

    detail_path = save_path.replace('.parquet', '_Detail.parquet')
    detail_df = pd.concat(all_detail)
    detail_df = detail_df.drop_duplicates(subset=['date', 'code'], keep='last')
    detail_df = detail_df.sort_values(['code', 'date'])
    detail_df.to_parquet(detail_path)
    print(f"OHLCV 详情已保存: {detail_df.shape}")

    name_path = save_path.replace('.parquet', '_Names.json')
    with open(name_path, 'w', encoding='utf-8') as f:
        json.dump(name_map, f, ensure_ascii=False, indent=2)
    print(f"名称映射已保存: {len(name_map)} 只")

    print(f"\n✅ 恭喜！建库成功。文件已保存至: {save_path}")

def build_from_universe(pool_path=None, slices_dir=None, save_path=None, index_slices_dir=None):
    """从 universe 切片直接切割池内股票，不调 akshare"""
    if pool_path is None:
        pool_path = POOL_FILE
    if slices_dir is None:
        slices_dir = os.path.join(_cfg.QUANT_DATA, "slices")
    if save_path is None:
        save_path = os.path.join(_cfg.A_DATA_DIR, "A_Share_Daily_Close_Wide.parquet")

    if not os.path.exists(pool_path):
        print(f"错误：未找到股票池文件 {pool_path}")
        return
    if not os.path.isdir(slices_dir):
        print(f"错误：未找到切片目录 {slices_dir}")
        return

    with open(pool_path, 'r', encoding='utf-8') as f:
        pool = json.load(f)
    stock_list = pool['stocks']
    name_map = {s['code']: s['name'] for s in stock_list}
    print(f"股票池: {pool.get('name', '未命名')} | 共 {len(stock_list)} 只股票")

    # 列名映射: 中文 → 英文
    COL_MAP = {'日期': 'date', '开盘': 'open', '收盘': 'close', '最高': 'high',
               '最低': 'low', '成交量': 'volume', '成交额': 'amount'}

    all_close = []
    all_detail = []
    missing = 0

    if index_slices_dir is None:
        index_slices_dir = os.path.join(_cfg.QUANT_DATA, "index_slices")
    slice_files = []
    for item in stock_list:
        code = item["code"]
        # 指数走 index_slices：sh/sz 前缀（sh000001/sz399006）与国证 ts_code（980017.CNI）两种命名
        if (code.startswith(("sh", "sz")) and len(code) >= 8) or code.upper().endswith(".CNI"):
            fp = os.path.join(index_slices_dir, f"{code}.parquet")
        else:
            fp = os.path.join(slices_dir, f"{code}.parquet")
        if os.path.exists(fp):
            slice_files.append(fp.replace("\\", "/"))
        else:
            missing += 1

    if not slice_files:
        print("错误：没有有效数据。")
        return

    # DuckDB 批量读取所有切片
    file_list_literal = "', '".join(slice_files)
    con = duckdb.connect()
    stock_data = con.execute(f"""
        SELECT
            CAST("日期" AS DATE) AS date,
            symbol AS code,
            "收盘" AS close,
            "开盘" AS open,
            "最高" AS high,
            "最低" AS low,
            "成交量" AS volume,
            "成交额" AS amount
        FROM read_parquet(['{file_list_literal}'], union_by_name=true)
        WHERE "日期" IS NOT NULL AND CAST("日期" AS DATE) >= DATE '2010-01-01'
        ORDER BY symbol, date
    """).df()

    all_close = stock_data[['date', 'code', 'close']].copy()
    all_close['date'] = pd.to_datetime(all_close['date']).dt.strftime("%Y-%m-%d")
    all_detail = stock_data.copy()
    all_detail['date'] = pd.to_datetime(all_detail['date']).dt.strftime("%Y-%m-%d")

    if missing:
        print(f"警告: {missing} 只股票在切片中不存在或读取失败")

    if all_close.empty:
        print("错误：没有有效数据。")
        return

    print("\n正在生成高维宽表矩阵...")
    full_close = all_close.drop_duplicates(subset=['date', 'code'], keep='last')
    df_wide = full_close.pivot(index='date', columns='code', values='close')
    df_wide.index = pd.to_datetime(df_wide.index)
    df_wide = df_wide.sort_index()
    df_wide = df_wide.ffill().bfill().fillna(0)
    df_wide.to_parquet(save_path)
    print(f"收盘宽表已保存: {df_wide.shape} (行x列)")

    detail_path = save_path.replace('.parquet', '_Detail.parquet')
    detail_df = all_detail.drop_duplicates(subset=['date', 'code'], keep='last')
    detail_df = detail_df.sort_values(['code', 'date'])
    detail_df.to_parquet(detail_path)
    print(f"OHLCV 详情已保存: {detail_df.shape}")

    name_path = save_path.replace('.parquet', '_Names.json')
    with open(name_path, 'w', encoding='utf-8') as f:
        json.dump(name_map, f, ensure_ascii=False, indent=2)
    print(f"名称映射已保存: {len(name_map)} 只")

    if 'amount' in all_detail.columns:
        full_amount = all_detail[['date', 'code', 'amount']].drop_duplicates(subset=['date', 'code'], keep='last')
        df_amount_wide = full_amount.pivot(index='date', columns='code', values='amount')
        df_amount_wide.index = pd.to_datetime(df_amount_wide.index)
        df_amount_wide = df_amount_wide.sort_index().reindex(df_wide.index).ffill().fillna(0)
        amount_path = save_path.replace('_Close_Wide', '_Amount_Wide')
        df_amount_wide.to_parquet(amount_path)
        print(f"成交额宽表已保存: {df_amount_wide.shape}，路径: {amount_path}")

    print(f"\n池内切割完成。文件已保存至: {save_path}")

    build_weekly_from_daily(daily_path=save_path)


def build_weekly_from_daily(daily_path=None, save_path=None):
    """从日线宽表重采样生成周线宽表（每周五收盘为准），实现与 us/build.py 同名函数一致。

    此前这个文件没有对应的构建代码（只有 scripts/tdx/tdx_build.py 建 tdx_db 的那份），
    成了个没人重建的孤儿产物 —— 于是日线宽表修好后它还留着旧内容（包括 NaN 幽灵列）。
    a/semi_daily_match.py 的周线日内匹配读的就是它，故补上构建入口。
    """
    if daily_path is None:
        daily_path = os.path.join(_cfg.A_DATA_DIR, "A_Share_Daily_Close_Wide.parquet")
    if save_path is None:
        save_path = daily_path.replace("Daily", "Weekly")
    if not os.path.exists(daily_path):
        print(f"错误：日线宽表不存在 {daily_path}")
        return
    df = pd.read_parquet(daily_path)
    df.index = pd.to_datetime(df.index)
    weekly = df.resample("W-FRI").last().ffill().fillna(0)
    weekly.to_parquet(save_path)
    print(f"周线宽表已保存: {weekly.shape} → {save_path}")


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="股票池建库 — 支持从 universe 切片或 akshare 拉取")
    p.add_argument("--from-universe", action="store_true", help="从 universe 切片切割，不调 akshare")
    p.add_argument("--weekly", action="store_true", help="仅重建周线宽表（从已有日线宽表重采样）")
    p.add_argument("--pool", help="股票池 JSON 路径 (默认 stock_pool_filtered.json)")
    p.add_argument("--slices-dir", help="切片目录 (默认 quant_data/slices)")
    args = p.parse_args()
    if args.weekly:
        build_weekly_from_daily()
    elif args.from_universe:
        build_from_universe(pool_path=args.pool, slices_dir=args.slices_dir)
    else:
        build_sina_foundation_database()
