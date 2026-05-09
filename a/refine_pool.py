"""对 stock_pool_filtered.json 做二次过滤：更严格的 4 个维度"""
import os, sys, json, datetime
import pandas as pd
import duckdb

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(BASE_DIR, ".."))
INPUT = os.path.join(BASE_DIR, "stock_pool_filtered.json")
OUTPUT = os.path.join(BASE_DIR, "stock_pool_filtered.json")
UNIVERSE = os.path.join(ROOT, "quant_data", "A_Share_Universe.parquet")

TODAY = datetime.date.today()
MIN_LISTING_DAYS = 365
MIN_MKT_CAP = 100e8
MIN_AMOUNT_20D = 3e8

def main():
    with open(INPUT, "r", encoding="utf-8") as f:
        pool = json.load(f)
    stocks = pool["stocks"]
    codes_in_pool = {s["code"] for s in stocks}
    print(f"过滤前: {len(stocks)} 只")

    # 从 Universe 获取最早日期（用于判断上市天数）
    con = duckdb.connect()
    uni = con.execute(f"""
        SELECT symbol,
               MIN("日期") AS first_date
        FROM read_parquet('{UNIVERSE.replace(chr(92), '/')}')
        WHERE symbol IN ({','.join(repr(c) for c in codes_in_pool)})
        GROUP BY symbol
    """).df()
    con.close()

    # 从 akshare 获取实时市值和 ST 状态
    print("正在获取实时行情...")
    import akshare as ak
    spot = ak.stock_zh_a_spot_em()
    spot["代码"] = spot["代码"].astype(str).str.zfill(6)
    st_set = set(ak.stock_zh_a_st_em()["代码"].astype(str).str.zfill(6))

    passed = []
    rejected = {"上市不足12月": 0, "市值<=100亿": 0, "成交额<=3亿": 0, "ST/*ST": 0}

    for s in stocks:
        code = s["code"]

        # 上市天数
        row = uni[uni["symbol"] == code]
        if row.empty or row.iloc[0]["first_date"] is None:
            rejected["上市不足12月"] += 1
            continue
        first_date = row.iloc[0]["first_date"]
        listing_days = (TODAY - first_date.date()).days
        if listing_days < MIN_LISTING_DAYS:
            rejected["上市不足12月"] += 1
            continue

        # ST/*ST
        if code in st_set:
            rejected["ST/*ST"] += 1
            continue

        # 市值 + 成交额（从 akshare 实时数据取）
        spot_row = spot[spot["代码"] == code]
        if spot_row.empty:
            rejected["市值<=100亿"] += 1
            continue
        mkt_cap = spot_row.iloc[0].get("总市值", 0) or 0
        if mkt_cap <= MIN_MKT_CAP:
            rejected["市值<=100亿"] += 1
            continue
        amount = spot_row.iloc[0].get("成交额", 0) or 0
        if amount <= MIN_AMOUNT_20D:
            rejected["成交额<=3亿"] += 1
            continue

        passed.append(s)

    for k, v in rejected.items():
        print(f"  剔除({k}): {v} 只")
    print(f"过滤后: {len(passed)} 只")

    pool["stocks"] = passed
    with open(OUTPUT, "w", encoding="utf-8") as f:
        json.dump(pool, f, ensure_ascii=False, indent=2)
    print(f"已保存: {OUTPUT}")

if __name__ == "__main__":
    main()
