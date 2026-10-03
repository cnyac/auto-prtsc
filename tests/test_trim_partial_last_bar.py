"""trim_partial_last_bar 契约：/api/run 与日内匹配共用的末根残缺处理，提示文案前端直接展示。"""
import numpy as np
import pandas as pd

from sonetto.engine import trim_partial_last_bar


def _series(dates):
    ohlcv = {d: {"close": float(i)} for i, d in enumerate(dates)}
    return np.arange(len(dates), dtype=float), list(dates), ohlcv


def _current_week_series():
    # 上周五 + 本周一（本周一定还没收完：今天所在周的最后交易日尚未收盘时）
    today = pd.Timestamp.now(tz="America/New_York").tz_localize(None).normalize()
    monday = today - pd.Timedelta(days=today.weekday())
    return _series([(monday - pd.Timedelta(days=3)).strftime("%Y-%m-%d"), monday.strftime("%Y-%m-%d")])


def test_finished_periods_untouched():
    c, d, o = _series(["2020-01-24", "2020-01-31"])
    for freq in ("W", "W2D", "M", "M2D", "D"):
        _, d2, _, note = trim_partial_last_bar(c, d, o, freq, "US", False)
        assert d2 == d and note is None


def test_current_week_dropped_or_kept_with_note():
    c, d, o = _current_week_series()
    if pd.Timestamp.now(tz="America/New_York").weekday() >= 5:
        return   # 周末本周已收完，用例不适用
    _, d2, _, note = trim_partial_last_bar(c, d, o, "W", "US", False)
    assert d2 == d[:1] and note == "已剔除未完成的最新一根周K"
    _, d3, _, note = trim_partial_last_bar(c, d, o, "W2D", "US", True)
    assert d3 == d and note == "已保留未完成的最新一根周K（数据可能在本周内继续变化）"


def test_3d2d_uses_group_sizes():
    c, d, o = _series(["2024-01-02", "2024-01-05", "2024-01-08"])
    _, d2, _, note = trim_partial_last_bar(c, d, o, "3D2D", "A", False, [3, 3, 2])
    assert d2 == d[:2] and note == "已剔除未完成的最新一根3日K（当时仅走完 2 个交易日）"
    _, d3, _, note = trim_partial_last_bar(c, d, o, "3D2D", "A", True, [3, 3, 2])
    assert d3 == d and note == "已保留未完成的最新一根3日K（当前仅走完 2 个交易日，之后还会变化）"
    _, _, _, note = trim_partial_last_bar(c, d, o, "3D2D", "A", False, [3, 3, 3])
    assert note is None
