"""从 etf_slices/ 重建 A 股 ETF 宽表。

输出（与现有 A_Share_Daily_Close_Wide 同目录、同命名风格，但 ETF 独立）：
  a/A_Share_ETF_Daily_Close_Wide.parquet         # 收盘宽表 (date × code)
  a/A_Share_ETF_Daily_Close_Wide_Detail.parquet  # long-format OHLCV (含 high/low)
  a/A_Share_ETF_Daily_Close_Wide_Names.json      # code → 中文名映射

入口：
  python a/etf_build.py
"""
import os
import sys
import json
import argparse
import yaml
import duckdb
import pandas as pd

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE_DIR)
sys.path.insert(0, ROOT)

import config as _cfg

ETF_SLICES_DIR = os.path.join(_cfg.QUANT_DATA, "etf_slices")
CLOSE_WIDE = os.path.join(BASE_DIR, "A_Share_ETF_Daily_Close_Wide.parquet")
DETAIL = os.path.join(BASE_DIR, "A_Share_ETF_Daily_Close_Wide_Detail.parquet")
NAMES = os.path.join(BASE_DIR, "A_Share_ETF_Daily_Close_Wide_Names.json")
DEFAULT_POOL_PATH = r"D:\git\etf_cc\config\pool_a.yaml"


def _load_pool_with_names(pool_path):
    with open(pool_path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    return {e["code"]: e.get("name", e["code"]) for e in cfg.get("etfs", [])}


def build(pool_path=None):
    if pool_path is None:
        pool_path = DEFAULT_POOL_PATH
    name_map = _load_pool_with_names(pool_path)
    codes = list(name_map)

    files = []
    missing = []
    for c in codes:
        fp = os.path.join(ETF_SLICES_DIR, f"{c}.parquet")
        if os.path.exists(fp):
            files.append(fp.replace("\\", "/"))
        else:
            missing.append(c)
    if missing:
        print(f"警告: 缺切片 {len(missing)} 只: {missing}")
    if not files:
        print("错误: 无任何 ETF 切片")
        return

    file_list = "', '".join(files)
    con = duckdb.connect()
    df = con.execute(f"""
        SELECT
            CAST("日期" AS DATE) AS date,
            symbol AS code,
            CAST("开盘" AS DOUBLE) AS open,
            CAST("收盘" AS DOUBLE) AS close,
            CAST("最高" AS DOUBLE) AS high,
            CAST("最低" AS DOUBLE) AS low,
            CAST("成交量" AS DOUBLE) AS volume,
            CAST("成交额" AS DOUBLE) AS amount
        FROM read_parquet(['{file_list}'], union_by_name=true)
        WHERE "日期" IS NOT NULL
        ORDER BY symbol, date
    """).df()

    if df.empty:
        print("错误: 切片读取为空")
        return

    # Detail (long-format OHLCV)
    detail = df.drop_duplicates(subset=["date", "code"], keep="last")
    detail = detail.sort_values(["code", "date"])
    detail_to_save = detail.copy()
    detail_to_save["date"] = pd.to_datetime(detail_to_save["date"]).dt.strftime("%Y-%m-%d")
    tmp = DETAIL + ".tmp"
    detail_to_save.to_parquet(tmp, engine="pyarrow")
    os.replace(tmp, DETAIL)
    print(f"Detail OHLCV: {detail.shape} → {DETAIL}")

    # Close wide
    close_long = detail[["date", "code", "close"]].copy()
    close_long["date"] = pd.to_datetime(close_long["date"]).dt.strftime("%Y-%m-%d")
    wide = close_long.pivot(index="date", columns="code", values="close")
    wide.index = pd.to_datetime(wide.index)
    wide = wide.sort_index().ffill().bfill().fillna(0)
    tmp = CLOSE_WIDE + ".tmp"
    wide.to_parquet(tmp)
    os.replace(tmp, CLOSE_WIDE)
    print(f"收盘宽表: {wide.shape} → {CLOSE_WIDE}")

    # Names
    with open(NAMES, "w", encoding="utf-8") as f:
        json.dump(name_map, f, ensure_ascii=False, indent=2)
    print(f"名称映射: {len(name_map)} 只 → {NAMES}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--pool", default=DEFAULT_POOL_PATH)
    args = p.parse_args()
    build(pool_path=args.pool)
