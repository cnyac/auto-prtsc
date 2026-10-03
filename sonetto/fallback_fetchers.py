"""Tushare / baostock 兜底日 K 适配层（仅当前目标临时补缺用）。

与 longbridge_fetchers.fetch_history_raw 相同的原始输出契约：只拉取，
不做任何单位换算。多源成交量口径互不相同（Tushare=手/千元、baostock=股/元、
长桥=股/元），绝不允许凭文档硬编码倍率——调用方必须经 normalize_with_tdx
用 TDX 重叠日逐日对账识别倍率，校准失败即放弃该源。

复权口径：兜底源统一取不复权。尾部窗口内无除权时不复权 == 前复权，
与 TDX 前复权切片逐日一致；窗口内有除权时 TDX 切片锚点本身已漂移，
任何源都应被收盘价连续性护栏拒绝，引导用户全库更新。
"""
from __future__ import annotations

import contextlib
import io
import os
from datetime import date

import pandas as pd

from sonetto.longbridge_fetchers import LongbridgeError, _validate_raw

RAW_COLUMNS = [
    "日期", "开盘", "收盘", "最高", "最低",
    "成交量_raw", "成交额_raw", "symbol",
]


def classify_kind(code: str, is_index: bool) -> str:
    """stock / index / etf 三分（Tushare 端点不同；baostock 不支持 ETF）。

    is_index 是 app 层的「8 列 schema」标志，指数与 ETF 共用；
    这里按代码段细分：sh5*/sz1* 为 ETF，其余（sh0/sh9/sz3、*.CNI）为指数。
    """
    if not is_index:
        return "stock"
    c = str(code).strip().lower()
    if "." in c:
        return "index"
    num = c[2:] if c.startswith(("sh", "sz")) else c
    if not num or not num.isdigit():
        raise LongbridgeError(f"无法识别的指数/ETF 代码：{code}")
    return "etf" if num[0] in ("5", "1") else "index"


def to_tushare_code(code: str) -> str:
    """项目内代码 → Tushare ts_code（与 to_longbridge_symbol 同映射规则）。"""
    code = str(code).strip()
    if not code:
        raise ValueError("证券代码不能为空")
    if "." in code:
        return code.upper()
    low = code.lower()
    if low.startswith(("sh", "sz", "bj")) and code[2:].isdigit():
        return f"{code[2:]}.{code[:2].upper()}"
    if not code.isdigit():
        raise ValueError(f"无法识别的 A 股代码：{code}")
    suffix = "SH" if code[0] == "6" else "SZ" if code[0] in ("0", "3") else "BJ"
    return f"{code}.{suffix}"


def to_baostock_code(code: str) -> str:
    """项目内代码 → baostock 代码（sh.600000 / sz.000001）。

    baostock 不覆盖北交所与国证（CNI）指数，直接响亮拒绝交给链尾报错。
    """
    ts_code = to_tushare_code(code)
    num, suffix = ts_code.split(".", 1)
    if suffix == "SH":
        return f"sh.{num}"
    if suffix == "SZ":
        return f"sz.{num}"
    raise LongbridgeError(f"baostock 不支持 {suffix} 市场代码：{code}")


def _finalize(rows: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    if df.empty:
        return pd.DataFrame(columns=RAW_COLUMNS)
    df = df.drop_duplicates("日期", keep="last").sort_values("日期").reset_index(drop=True)
    _validate_raw(df)
    return df


def fetch_history_raw_tushare(
    code: str,
    start: date,
    end: date,
    *,
    is_index: bool = False,
) -> pd.DataFrame:
    """Tushare 不复权日 K，原始 vol/amount（文档口径手/千元，但不在此换算）。"""
    token = os.environ.get("TUSHARE_TOKEN", "").strip()
    if not token:
        raise LongbridgeError("未配置 TUSHARE_TOKEN")
    try:
        import tushare as ts
    except ImportError as exc:
        raise LongbridgeError("未安装 tushare，请先安装 requirements") from exc

    kind = classify_kind(code, is_index)
    ts_code = to_tushare_code(code)
    args = dict(ts_code=ts_code, start_date=start.strftime("%Y%m%d"),
                end_date=end.strftime("%Y%m%d"))
    try:
        pro = ts.pro_api(token)
        if kind == "stock":
            df = pro.daily(**args)
        elif kind == "etf":
            df = pro.fund_daily(**args)
        else:
            df = pro.index_daily(**args)
    except Exception as exc:
        raise LongbridgeError(f"Tushare 日K请求失败（{ts_code}）：{str(exc)[:120]}") from exc

    rows = []
    for _, r in (df if df is not None else pd.DataFrame()).iterrows():
        rows.append({
            "日期": pd.Timestamp(str(r["trade_date"])).normalize(),
            "开盘": float(r["open"]), "收盘": float(r["close"]),
            "最高": float(r["high"]), "最低": float(r["low"]),
            "成交量_raw": float(r["vol"]), "成交额_raw": float(r["amount"]),
            "symbol": str(code),
        })
    return _finalize(rows)


def fetch_history_raw_baostock(
    code: str,
    start: date,
    end: date,
    *,
    is_index: bool = False,
) -> pd.DataFrame:
    """baostock 不复权日 K，原始 volume/amount（文档口径股/元，但不在此换算）。"""
    kind = classify_kind(code, is_index)
    if kind == "etf":
        raise LongbridgeError("baostock 不提供 ETF 日K")
    bs_code = to_baostock_code(code)
    try:
        import baostock as bs
    except ImportError as exc:
        raise LongbridgeError("未安装 baostock，请先安装 requirements") from exc

    rows = []
    # baostock login/logout 会向 stdout 打印横幅，吞掉以免污染服务日志
    with contextlib.redirect_stdout(io.StringIO()):
        lg = bs.login()
        try:
            if lg.error_code != "0":
                raise LongbridgeError(f"baostock 登录失败：{lg.error_msg[:120]}")
            rs = bs.query_history_k_data_plus(
                bs_code,
                "date,open,high,low,close,volume,amount",
                start_date=start.strftime("%Y-%m-%d"),
                end_date=end.strftime("%Y-%m-%d"),
                frequency="d",
                adjustflag="3",  # 不复权，见模块 docstring 的复权口径说明
            )
            if rs.error_code != "0":
                raise LongbridgeError(f"baostock 日K请求失败（{bs_code}）：{rs.error_msg[:120]}")
            while rs.next():
                day, o, h, l, c, v, a = rs.get_row_data()
                if not c or float(c) <= 0:
                    continue  # 停牌日 baostock 返回空价格行
                rows.append({
                    "日期": pd.Timestamp(day).normalize(),
                    "开盘": float(o), "收盘": float(c),
                    "最高": float(h), "最低": float(l),
                    "成交量_raw": float(v or 0), "成交额_raw": float(a or 0),
                    "symbol": str(code),
                })
        finally:
            bs.logout()
    return _finalize(rows)
