"""三周/三月/三季沿用三日的按年、按标的首根计数口径，且检查末个基础K是否收盘。"""
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from a import semi_daily_match as sdm
from sonetto.engine import resample_ohlcv_nperiods, resample_ohlcv_ndays, trim_partial_last_bar
from sonetto.reporting import build_report_filename, _freq_badge_html


def series(dates):
    close = np.arange(1., len(dates) + 1.)
    ohlcv = {d: {"open": c - .2, "close": c, "high": c + .5, "low": c - .5,
                 "volume": c, "amount": c * 10} for d, c in zip(dates, close)}
    return close, list(dates), ohlcv


@pytest.mark.parametrize("period,dates,labels,sizes", [
    ("W-FRI", ["2023-12-15", "2023-12-22", "2023-12-29", "2024-01-05", "2024-01-12", "2024-01-19", "2024-01-26"],
     ["2023-12-29", "2024-01-19", "2024-01-26"], [3, 3, 1]),
    # 年中起算与缺周：只数标的实际存在的周K，不补空周。
    ("W-FRI", ["2024-05-10", "2024-05-24", "2024-05-31", "2024-06-07"],
     ["2024-05-31", "2024-06-07"], [3, 1]),
    ("M", ["2023-11-30", "2023-12-29", "2024-01-31", "2024-02-29", "2024-03-28", "2024-04-30"],
     ["2023-12-29", "2024-03-28", "2024-04-30"], [2, 3, 1]),
    ("Q-DEC", ["2023-03-31", "2023-06-30", "2023-09-29", "2023-12-29", "2024-03-28", "2024-06-28"],
     ["2023-09-29", "2023-12-29", "2024-06-28"], [3, 1, 2]),
    # 年中起算与缺月：只数标的实际存在的月K，不补空月、不锚定自然季度。
    ("M", ["2024-05-31", "2024-07-31", "2024-08-30", "2024-09-30"],
     ["2024-08-30", "2024-09-30"], [3, 1]),
    ("Q-DEC", ["2023-06-30", "2023-09-29", "2023-12-29", "2024-03-28"],
     ["2023-12-29", "2024-03-28"], [3, 1]),
])
def test_counting_and_ohlcv_are_shared_with_three_day(period, dates, labels, sizes):
    target = series(dates)
    c, d, o, actual_sizes = resample_ohlcv_nperiods(*target, period=period)
    reference = resample_ohlcv_ndays(*target)
    assert d == labels and actual_sizes == sizes
    np.testing.assert_array_equal(c, reference[0])
    assert o == reference[2]


def test_daily_to_three_month_has_real_ohlcv_and_recomputed_ma():
    dates = pd.bdate_range("2020-01-02", "2021-12-31").strftime("%Y-%m-%d").tolist()
    c, d, o, sizes = resample_ohlcv_nperiods(*series(dates), period="M")
    assert sizes == [3] * 8 and d[0] == "2020-03-31"
    n = dates.index(d[0]) + 1
    assert o[d[0]]["open"] == .8 and o[d[0]]["close"] == n
    assert o[d[0]]["volume"] == sum(range(1, n + 1))
    assert o[d[0]]["amount"] == 10 * sum(range(1, n + 1))
    assert o[d[0]]["ma5"] is None
    assert o[d[4]]["ma5"] == np.mean(c[:5])


@pytest.mark.parametrize("frequency,unit", [("3W2D", "周"), ("3M2D", "月"), ("3Q2D", "季")])
@pytest.mark.parametrize("size,base_incomplete", [(1, False), (2, False), (3, True), (2, True), (3, False)])
def test_last_bar_size_and_base_period_close(frequency, unit, size, base_incomplete):
    target = series(["2020-09-30", "2020-12-31", "2021-09-30"])
    with patch("sonetto.engine.drop_incomplete_last_week", return_value=(*target, base_incomplete)):
        c, d, o, note = trim_partial_last_bar(*target, frequency, "A", False, [3, 1, size])
        incomplete = size < 3 or base_incomplete
        assert d == (target[1][:-1] if incomplete else target[1])
        assert "2020-12-31" in o  # 历史余数不删除
        assert (note is not None) == incomplete
        _, kept, _, keep_note = trim_partial_last_bar(*target, frequency, "A", True, [3, 1, size])
        assert kept == target[1]
        if incomplete:
            assert f"3{unit}K" in keep_note and "已保留" in keep_note
            if base_incomplete:
                assert f"末根{unit}K尚未收盘" in keep_note


def test_empty_or_single_group_does_not_crash_or_erase_data():
    for freq in ("3W2D", "3M2D", "3Q2D"):
        target = series([])
        assert trim_partial_last_bar(*target, freq, "A", False, [])[1] == []
        target = series(["2020-12-31"])
        assert trim_partial_last_bar(*target, freq, "A", False, [1])[1] == target[1]
    for kwargs in ({"n": 1}, {"period": "Y"}):
        with pytest.raises(ValueError):
            resample_ohlcv_nperiods(*series(["2020-12-31"]), **kwargs)
    with pytest.raises(ValueError):
        resample_ohlcv_nperiods(*series([]))


@pytest.mark.parametrize("market", ["A", "US"])
@pytest.mark.parametrize("frequency,period", [("3W2D", "W-FRI"), ("3M2D", "M"), ("3Q2D", "Q-DEC")])
def test_xls_daily_base_and_native_groups_give_same_result(market, frequency, period):
    import exchange_calendars as ec
    dates = ec.get_calendar("XSHG" if market == "A" else "XNYS").sessions_in_range(
        "2020-05-06", "2025-12-31").strftime("%Y-%m-%d").tolist()
    daily = series(dates)
    from sonetto.engine import resample_ohlcv_weekly, resample_ohlcv_monthly, resample_ohlcv_quarterly
    base_fn = {"W-FRI": resample_ohlcv_weekly, "M": resample_ohlcv_monthly, "Q-DEC": resample_ohlcv_quarterly}[period]
    base = base_fn(*daily)
    native = resample_ohlcv_nperiods(*daily, period=period)[:3]
    assert sdm.detect_xls_frequency(native[1], market) == {"W-FRI": "3W", "M": "3M", "Q-DEC": "3Q"}[period]
    for target in (daily, base, native):
        with patch.object(sdm, "parse_tonghuashun_xls", return_value=target), \
             patch.object(sdm, "_cached_detail", return_value={}), \
             patch.object(sdm, "run_pattern_search", return_value=([{"code": "OTHER"}], {})) as search, \
             patch.object(sdm, "generate_html_report", return_value="r.html"), \
             patch("os.path.exists", return_value=True):
            result = sdm.run_semi_daily_match("probe.xls", "TARGET", market=market, frequency=frequency,
                                               length_range=(2, 3), include_partial_week=True)
        assert result["status"] == "ok", result
        np.testing.assert_array_equal(search.call_args.kwargs["target_close"], native[0])
        assert search.call_args.kwargs["target_dates"] == native[1]
        assert search.call_args.kwargs["bar_period"] is None


@pytest.mark.parametrize("frequency,unit", [("3W2D", "周"), ("3M2D", "月"), ("3Q2D", "季")])
def test_report_frequencies_have_distinct_names(frequency, unit):
    assert build_report_filename("20261021", "A", "股票", frequency) == f"20261021_A_股票_3{unit}线.html"
    assert f"3{unit}K→日K" in _freq_badge_html(frequency)
