"""etf_cc 项目的唯一数据接入入口（auto-prtsc 侧）。

设计原则：
  - etf_cc **只通过本文件**调用 auto-prtsc 的数据。不直接读切片、不直接 import a.update / us.update。
  - 本文件不做任何归类/因子计算 — 那是 etf_cc 的活。
  - 单位统一：成交量=股，成交额=元（A 股 ETF 已转换；美股原生即股）。

使用方式（在 etf_cc 项目中）：
    import sys; sys.path.insert(0, r"D:\\git\\auto prtsc")
    import etf_data_api as api
    df = api.get_a_etf_ohlcv(["SH510050","SZ159995"], "2026-04-01", "2026-05-20")
"""
import os
import sys
import datetime
import pandas as pd

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

import config as _cfg

A_ETF_DETAIL = os.path.join(BASE_DIR, "a", "A_Share_ETF_Daily_Close_Wide_Detail.parquet")
A_ETF_SLICES = os.path.join(_cfg.QUANT_DATA, "etf_slices")
US_DETAIL = os.path.join(BASE_DIR, "us", "US_Daily_Close_Wide_Detail.parquet")
US_NAMES = os.path.join(BASE_DIR, "us", "US_Daily_Close_Wide_Names.json")


# ---------- A 股 ETF ----------

def get_a_etf_ohlcv(codes, start_date, end_date):
    """读取 A 股 ETF 区间 OHLCV，从单个切片合并（避免 Detail 重建滞后）。

    Args:
        codes:  list[str]  形如 ["SH510050", ...]
        start_date / end_date: "YYYY-MM-DD"

    Returns:
        DataFrame, columns = [date, code, open, close, high, low, volume, amount]
        缺数据的 ETF 不出现在结果中。
    """
    start_ts = pd.Timestamp(start_date)
    end_ts = pd.Timestamp(end_date)
    frames = []
    for c in codes:
        fp = os.path.join(A_ETF_SLICES, f"{c}.parquet")
        if not os.path.exists(fp):
            continue
        df = pd.read_parquet(fp)
        df = df.rename(columns={"日期": "date", "开盘": "open", "收盘": "close",
                                "最高": "high", "最低": "low",
                                "成交量": "volume", "成交额": "amount"})
        df["date"] = pd.to_datetime(df["date"])
        mask = (df["date"] >= start_ts) & (df["date"] <= end_ts)
        sub = df.loc[mask, ["date", "open", "close", "high", "low", "volume", "amount"]].copy()
        sub.insert(1, "code", c)
        frames.append(sub)
    if not frames:
        return pd.DataFrame(columns=["date", "code", "open", "close", "high", "low", "volume", "amount"])
    return pd.concat(frames, ignore_index=True).sort_values(["code", "date"]).reset_index(drop=True)


def get_a_etf_realtime(codes):
    """A 股 ETF 当日盘中/盘后快照（腾讯）→ {code: dict|None}。
    用于午间（11:35 后）和盘后（15:05 后但 Tushare 尚未出全）的实时取数。
    """
    from a.etf_fetchers import fetch_snapshot_tencent
    out = {}
    for c in codes:
        out[c] = fetch_snapshot_tencent(c)
    return out


def run_a_etf_daily_update(pool_path=None, full_backfill=False):
    """触发 A 股 ETF 池更新。返回汇总 dict（与 etf_update.update_pool 一致）。"""
    from a.etf_update import update_pool
    return update_pool(pool_path=pool_path, full_backfill=full_backfill)


# ---------- 美股 ----------

def get_us_ohlcv(codes, start_date, end_date):
    """读取美股区间 OHLCV，从单个切片合并。"""
    start_ts = pd.Timestamp(start_date)
    end_ts = pd.Timestamp(end_date)
    slices_dir = os.path.join(_cfg.QUANT_DATA, "us", "slices")
    frames = []
    for c in codes:
        fp = os.path.join(slices_dir, f"{c}.parquet")
        if not os.path.exists(fp):
            continue
        df = pd.read_parquet(fp)
        if "date" not in df.columns:
            continue
        df["date"] = pd.to_datetime(df["date"])
        mask = (df["date"] >= start_ts) & (df["date"] <= end_ts)
        cols = ["date", "open", "close", "high", "low", "volume"]
        sub = df.loc[mask, cols].copy()
        sub.insert(1, "code", c)
        # 美股切片无 amount 字段（不强制）
        sub["amount"] = pd.NA
        frames.append(sub)
    if not frames:
        return pd.DataFrame(columns=["date", "code", "open", "close", "high", "low", "volume", "amount"])
    return pd.concat(frames, ignore_index=True).sort_values(["code", "date"]).reset_index(drop=True)


def run_us_single_update(code):
    """触发单只美股切片更新（含 365 天缺口扫描 + 尾部补齐）。返回 bool。"""
    from us.update import update_single_stock_us
    return update_single_stock_us(code)


# ---------- 共用工具 ----------

def get_a_etf_pool_names(pool_path=None):
    """读取 pool_a.yaml → {code: name} 映射。"""
    import yaml
    if pool_path is None:
        pool_path = r"D:\git\etf_cc\config\pool_a.yaml"
    with open(pool_path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    return {e["code"]: e.get("name", e["code"]) for e in cfg.get("etfs", [])}


def get_us_names():
    """读取美股切片中文名映射。"""
    import json
    if not os.path.exists(US_NAMES):
        return {}
    with open(US_NAMES, "r", encoding="utf-8") as f:
        return json.load(f)
