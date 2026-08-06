"""美股数据库构建 — 支持从 universe 切片或 yfinance 直接拉取"""
import pandas as pd
import duckdb
import datetime, json, os, sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(BASE_DIR, ".."))
sys.path.insert(0, ROOT)
import config as _cfg  # 封装态下 QUANT_DATA 指向 SONETTO_DATA_DIR；dev 态回落项目根
POOL_FILE = os.path.join(BASE_DIR, "stock_pool.json")
SLICES_DIR = os.path.join(_cfg.QUANT_DATA, "us", "slices")
SAVE_PATH = os.path.join(BASE_DIR, "US_Daily_Close_Wide.parquet")

# 宽表/详情只保留 2010 年以后的历史，与 A 股 (a/build.py 同一条 WHERE) 对齐。
# 切片仍保留全量原始历史，这里只截断派生产物 —— 需要更早的数据时改这个常量重建即可。
# 动因：美股切片最早到 1972 年，宽表 13712 行 × 915 列，开「均线偏离率」时
# MA 偏离矩阵与滑窗展开的内存/耗时随行数线性膨胀，^GSPC 这类标的单次匹配要 110s，
# 撞上 launcher 代理的 120s 超时（launcher.py:109）表现为前端一直转圈后失败。
HISTORY_START = "2010-01-01"

def build_us_database(save_path):
    """从 yfinance 直接拉取（仅1年历史，兼容旧模式）"""
    import yfinance as yf
    if save_path is None:
        save_path = SAVE_PATH
    if not os.path.exists(POOL_FILE):
        print(f"Error: pool file not found: {POOL_FILE}")
        return
    with open(POOL_FILE, "r", encoding="utf-8") as f:
        pool = json.load(f)
    stock_list = pool.get("stocks", [])
    if not stock_list:
        print("Pool is empty. Import stocks first via ETF or manual add."); return
    name_map = {s["code"]: s["name"] for s in stock_list}
    print(f"Pool: {len(stock_list)} stocks")
    all_close, all_detail, failed = [], [], []
    for i, item in enumerate(stock_list):
        code = str(item["code"]).strip().upper()
        print(f"  [{i+1}/{len(stock_list)}] {code} ...", end=" ")
        try:
            ticker = yf.Ticker(code)
            hist = ticker.history(period="1y")
            if hist is None or hist.empty: failed.append(code); print("FAIL"); continue
            hist = hist.reset_index()
            hist["Date"] = pd.to_datetime(hist["Date"]).dt.strftime("%Y-%m-%d")
            tc = hist[["Date", "Close"]].copy(); tc.columns = ["date", "close"]; tc["code"] = code
            all_close.append(tc)
            td = hist[["Date", "Open", "Close", "High", "Low", "Volume"]].copy()
            td.columns = ["date", "open", "close", "high", "low", "volume"]; td["code"] = code
            all_detail.append(td)
            print(f"OK ({len(hist)} rows)");
        except Exception as e: failed.append(code); print(f"FAIL ({e})")
        import time
        time.sleep(0.3)
    if not all_close: print("No data retrieved."); return
    print(f"Building wide matrix... ({len(failed)} failed)")
    fc = pd.concat(all_close); fc = fc.drop_duplicates(subset=["date","code"], keep="last")
    dw = fc.pivot(index="date", columns="code", values="close")
    dw.index = pd.to_datetime(dw.index); dw = dw.sort_index()
    dw = dw.ffill().bfill().fillna(0); dw.to_parquet(save_path)
    print(f"Wide: {dw.shape}")
    dp = save_path.replace(".parquet", "_Detail.parquet")
    dd = pd.concat(all_detail); dd = dd.drop_duplicates(subset=["date","code"], keep="last")
    dd = dd.sort_values(["code","date"]); dd.to_parquet(dp)
    print(f"Detail: {dd.shape}")
    np = save_path.replace(".parquet", "_Names.json")
    with open(np, "w", encoding="utf-8") as f: json.dump(name_map, f, ensure_ascii=False, indent=2)
    print(f"Names: {len(name_map)}")
    print("Build complete.")

def build_from_universe(pool_path=None, save_path=None, slices_dir=None):
    """从 universe 切片切割宽表，不调 yfinance"""
    if pool_path is None:
        pool_path = POOL_FILE
    if save_path is None:
        save_path = SAVE_PATH
    if slices_dir is None:
        slices_dir = SLICES_DIR
    if not os.path.exists(pool_path):
        print(f"错误：未找到股票池文件 {pool_path}")
        return
    if not os.path.isdir(slices_dir):
        print(f"错误：未找到切片目录 {slices_dir}，请先运行 build_universe.py")
        return

    with open(pool_path, 'r', encoding='utf-8') as f:
        pool = json.load(f)
    stock_list = pool['stocks']
    name_map = {s['code']: s['name'] for s in stock_list}
    print(f"股票池: {pool.get('name', '未命名')} | 共 {len(stock_list)} 只")

    slice_files = []
    missing = 0
    for item in stock_list:
        code = item['code']
        fp = os.path.join(slices_dir, f"{code}.parquet")
        if os.path.exists(fp):
            slice_files.append(fp.replace("\\", "/"))
        else:
            missing += 1
    if not slice_files:
        print("错误：无有效切片")
        return

    file_list = "', '".join(slice_files)
    con = duckdb.connect()
    data = con.execute(f"""
        SELECT
            CAST("date" AS DATE) AS date,
            symbol AS code,
            CAST("close" AS DOUBLE) AS close,
            CAST("open" AS DOUBLE) AS open,
            CAST("high" AS DOUBLE) AS high,
            CAST("low" AS DOUBLE) AS low,
            CAST("volume" AS DOUBLE) AS volume
        FROM read_parquet(['{file_list}'], union_by_name=true)
        WHERE "date" IS NOT NULL AND CAST("date" AS DATE) >= DATE '{HISTORY_START}'
        ORDER BY symbol, date
    """).df()

    if data.empty:
        print("错误：无有效数据")
        return
    if missing:
        print(f"警告: {missing} 只股票在切片中不存在")

    print(f"正在生成宽表 ({data['code'].nunique()} 只, {data['date'].nunique()} 交易日)...")
    all_close = data[['date', 'code', 'close']].copy()
    all_close['date'] = pd.to_datetime(all_close['date']).dt.strftime("%Y-%m-%d")
    all_detail = data.copy()
    all_detail['date'] = pd.to_datetime(all_detail['date']).dt.strftime("%Y-%m-%d")

    full_close = all_close.drop_duplicates(subset=['date', 'code'], keep='last')
    df_wide = full_close.pivot(index='date', columns='code', values='close')
    df_wide.index = pd.to_datetime(df_wide.index)
    df_wide = df_wide.sort_index()
    df_wide = df_wide.ffill().bfill().fillna(0)
    df_wide.to_parquet(save_path)
    print(f"收盘宽表已保存: {df_wide.shape}")

    detail_path = save_path.replace('.parquet', '_Detail.parquet')
    detail_df = all_detail.drop_duplicates(subset=['date', 'code'], keep='last')
    detail_df = detail_df.sort_values(['code', 'date'])
    detail_df.to_parquet(detail_path)
    print(f"OHLCV 详情已保存: {detail_df.shape}")

    name_path = save_path.replace('.parquet', '_Names.json')
    with open(name_path, 'w', encoding='utf-8') as f:
        json.dump(name_map, f, ensure_ascii=False, indent=2)
    print(f"名称映射已保存: {len(name_map)} 只")
    print(f"切割完成: {save_path}")

    build_weekly_from_daily(daily_path=save_path)


def build_weekly_from_daily(daily_path=None, save_path=None):
    """从日线宽表重采样生成周线宽表（每周五收盘为准）。"""
    if daily_path is None:
        daily_path = SAVE_PATH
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
    p = argparse.ArgumentParser(description="美股建库 — 支持从 universe 切片或 yfinance 直接拉取")
    p.add_argument("--from-universe", action="store_true", help="从 universe 切片切割")
    p.add_argument("--weekly", action="store_true", help="仅重建周线宽表（从已有日线宽表重采样）")
    p.add_argument("--pool", help="股票池 JSON 路径")
    args = p.parse_args()
    if args.weekly:
        build_weekly_from_daily()
    elif args.from_universe:
        build_from_universe(pool_path=args.pool)
    else:
        build_us_database(SAVE_PATH)
