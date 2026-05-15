"""交易日历工具 — 基于 exchange-calendars 库

A股：XSHG（上交所，与深交所节假日完全相同）
美股：XNYS（纽交所，覆盖纳斯达克节假日）
"""
import pandas as pd
import exchange_calendars as ec

_cals = {}

def _cal(market: str):
    if market not in _cals:
        _cals[market] = ec.get_calendar(market)
    return _cals[market]


def is_trading_day(date, market: str) -> bool:
    """date 是否为交易日（date 可以是字符串或 Timestamp）"""
    ts = pd.Timestamp(date).normalize()
    sessions = _cal(market).sessions_in_range(ts, ts)
    return len(sessions) > 0


def missing_sessions(d1, d2, market: str) -> list:
    """返回 (d1, d2) 开区间内应有但缺失的交易日列表。
    d1/d2 是已有数据中的相邻两个数据点，本函数返回它们之间漏掉的交易日。
    """
    start = pd.Timestamp(d1).normalize() + pd.Timedelta(days=1)
    end   = pd.Timestamp(d2).normalize() - pd.Timedelta(days=1)
    if start > end:
        return []
    sessions = _cal(market).sessions_in_range(start, end)
    return list(sessions.normalize())
