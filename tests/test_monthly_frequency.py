"""月K聚合及旧报告兼容工具契约；实际月K→日K入口见 test_higher_periods_to_daily。"""
import numpy as np
import pandas as pd

from sonetto.engine import (
    _aggregate_detail, build_report_filename, drop_incomplete_last_week,
    resample_ohlcv_monthly,
)


def _daily(dates):
    ohlcv = {d: {"open": i + 1.0, "high": i + 2.0, "low": i + 0.5, "close": i + 1.5,
                 "volume": 10.0, "amount": 100.0} for i, d in enumerate(dates)}
    close = np.array([ohlcv[d]["close"] for d in dates])
    return close, list(dates), ohlcv


def test_resample_monthly_labels_last_trading_day_and_aggregates():
    dates = ["2026-01-29", "2026-01-30", "2026-02-02", "2026-02-27"]
    close, dates, ohlcv = _daily(dates)
    c, d, o = resample_ohlcv_monthly(close, dates, ohlcv)
    assert d == ["2026-01-30", "2026-02-27"]          # 真实末个交易日，不是自然月末 31/28
    assert list(c) == [2.5, 4.5]
    feb = o["2026-02-27"]
    assert (feb["open"], feb["high"], feb["low"], feb["volume"]) == (3.0, 5.0, 2.5, 20.0)


def test_aggregate_detail_uses_wide_table_labels():
    idx = pd.to_datetime(["2026-01-29", "2026-01-30", "2026-02-02", "2026-02-27"])
    cd = pd.DataFrame({"open": [1, 2, 3, 4], "high": [5, 6, 7, 8], "low": [0.5, 1, 2, 3],
                       "close": [1.5, 2.5, 3.5, 4.5], "volume": [1, 1, 1, 1]}, index=idx, dtype=float)
    agg = _aggregate_detail(cd, ["2026-01-30", "2026-02-27"], "M")
    assert list(agg.index.strftime("%Y-%m-%d")) == ["2026-01-30", "2026-02-27"]
    assert agg.loc["2026-02-27"].tolist() == [3.0, 8.0, 2.0, 4.5, 2.0]
    # 请求区间之外的月份不得混入；完全无重叠返回 None
    assert len(_aggregate_detail(cd, ["2026-02-27"], "M")) == 1
    assert _aggregate_detail(cd, ["2025-06-30"], "M") is None


def test_drop_incomplete_month_keeps_finished_month():
    close, dates, ohlcv = _daily(["2020-01-31", "2020-02-28"])
    _, d, _, dropped = drop_incomplete_last_week(close, dates, ohlcv, "US", period_freq="M")
    assert not dropped and d == dates


def test_drop_incomplete_month_drops_current_month():
    today = pd.Timestamp.now(tz="America/New_York").normalize().tz_localize(None)
    first = today.replace(day=1)
    if today == first:          # 月初第一天可能还没开盘，本用例不适用
        return
    prev = (first - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    close, dates, ohlcv = _daily([prev, first.strftime("%Y-%m-%d")])
    _, d, _, dropped = drop_incomplete_last_week(close, dates, ohlcv, "US", period_freq="M")
    assert dropped and d == [prev]


def test_monthly_report_filename():
    assert build_report_filename("20260924", "^GSPC", "标普500指数", "M") == "20260924_^GSPC_标普500指数_月线.html"
