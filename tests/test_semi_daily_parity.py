# -*- coding: utf-8 -*-
"""日内匹配与主力匹配的功能对齐：近因加权 + 未完成周处理。

未完成周这条不是"新功能"，是修缺陷：日内 XLS 的末根本身就是当日盘中的
未完成 bar，降周线后末周几乎必然残缺，改动前无条件参与匹配且不提示。
"""
import os
import sys
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sonetto.engine import drop_incomplete_last_week


def _mk(dates):
    """按日期列表造一段最小的 (close, dates, ohlcv)。"""
    close = np.arange(1.0, len(dates) + 1.0)
    ohlcv = {d: {"open": c, "close": c, "high": c, "low": c, "volume": 0.0, "amount": 0.0}
             for d, c in zip(dates, close)}
    return close, list(dates), ohlcv


class TestDropIncompleteLastWeek(unittest.TestCase):
    """共享实现（engine），主力匹配与日内匹配共用同一条语义。"""

    def test_past_week_is_complete_and_kept(self):
        # 2020 年的周K，所属周早已收盘 —— 不得剔除
        close, dates, ohlcv = _mk(["2020-01-10", "2020-01-17", "2020-01-24"])
        c, d, o, dropped = drop_incomplete_last_week(close, dates, ohlcv, "A")
        self.assertFalse(dropped)
        self.assertEqual(d, dates)
        self.assertEqual(len(c), 3)

    def test_future_week_is_incomplete_and_dropped(self):
        # 末根落在未来某周 —— 该周尚未收盘，必须剔除且只剔除这一根
        future = (pd.Timestamp.now().normalize() + pd.Timedelta(days=30)).strftime("%Y-%m-%d")
        close, dates, ohlcv = _mk(["2020-01-10", "2020-01-17", future])
        c, d, o, dropped = drop_incomplete_last_week(close, dates, ohlcv, "A")
        self.assertTrue(dropped)
        self.assertEqual(d, ["2020-01-10", "2020-01-17"])
        self.assertEqual(len(c), 2)
        self.assertNotIn(future, o)

    def test_empty_series_is_a_noop(self):
        c, d, o, dropped = drop_incomplete_last_week(np.array([]), [], {}, "A")
        self.assertFalse(dropped)
        self.assertEqual(d, [])


class TestSemiDailyForwarding(unittest.TestCase):
    """参数必须真的到达引擎 —— 前端加了开关但后端没接是最容易漏的一环。"""

    def _run(self, **kwargs):
        from a import semi_daily_match as sdm

        # 150 个交易日 ≈ 30 周，确保周线降采样后仍满足 min_len 门槛
        dates = pd.bdate_range("2020-01-06", periods=150).strftime("%Y-%m-%d").tolist()
        close, dates, ohlcv = _mk(dates)
        captured = {}

        def fake_search(*a, **kw):
            captured.update(kw)
            return [{"code": "000002", "score": 90}], {"dates": dates}

        with patch.object(sdm, "parse_tonghuashun_xls", return_value=(close, dates, ohlcv)), \
             patch.object(sdm, "generate_html_report", return_value="r.html") as gen, \
             patch.object(sdm, "run_pattern_search", side_effect=fake_search), \
             patch("sonetto.engine.load_ohlcv_detail", return_value={}), \
             patch.object(os.path, "exists", return_value=True), \
             patch.object(os, "makedirs"):
            result = sdm.run_semi_daily_match(
                xls_path="dummy.xls", target_code="000001", **kwargs)
        return result, captured, gen

    def test_use_recency_reaches_the_engine(self):
        _, captured, _ = self._run(use_recency=True)
        self.assertTrue(captured.get("use_recency"))

    def test_use_recency_defaults_off(self):
        _, captured, _ = self._run()
        self.assertFalse(captured.get("use_recency"))

    def test_frequency_reaches_the_report_filename(self):
        _, _, gen = self._run(frequency="W")
        self.assertEqual(gen.call_args.kwargs.get("frequency"), "W2D")


class TestUploadedTableFrequency(unittest.TestCase):
    """上传的表格自己是什么周期，界面上分不出来，只能从日期列反推。

    没有这层识别，拿一份同花顺 3 日线导出去跑 3D2D，会被再聚合一次变成 9 日线 ——
    静默出错，报告照出，没人看得出来。
    """

    def _run_with(self, dates, **kwargs):
        from a import semi_daily_match as sdm

        close, dates, ohlcv = _mk(dates)
        captured = {}

        def fake_search(*a, **kw):
            captured.update(kw)
            return [{"code": "000002", "score": 90}], {"dates": kw.get("target_dates")}

        with patch.object(sdm, "parse_tonghuashun_xls", return_value=(close, dates, ohlcv)), \
             patch.object(sdm, "generate_html_report", return_value="r.html"), \
             patch.object(sdm, "run_pattern_search", side_effect=fake_search), \
             patch("sonetto.engine.load_ohlcv_detail", return_value={}), \
             patch.object(os.path, "exists", return_value=True), \
             patch.object(os, "makedirs"):
            result = sdm.run_semi_daily_match(
                xls_path="dummy.xls", target_code="000001", **kwargs)
        return result, captured

    @staticmethod
    def _sessions(n, step=1):
        """取真实 XSHG 交易日，每 step 个取一个（step=3 即模拟同花顺 3 日线导出）。"""
        import exchange_calendars as ec
        cal = ec.get_calendar("XSHG")
        s = [d.strftime("%Y-%m-%d")
             for d in cal.sessions_in_range("2024-01-01", "2025-12-31")]
        return s[::step][-n:]

    def test_detect_daily_vs_3day(self):
        from a.semi_daily_match import detect_xls_frequency
        self.assertEqual(detect_xls_frequency(self._sessions(120, 1)), "D")
        self.assertEqual(detect_xls_frequency(self._sessions(60, 3)), "3D")

    def test_3day_table_is_not_re_aggregated(self):
        """表格已是 3 日线 → 直接用，根数不变（再聚合一次就会掉到约 1/3）。"""
        dates = self._sessions(60, 3)
        _, captured = self._run_with(dates, frequency="3D2D", include_partial_week=True)
        self.assertEqual(len(captured["target_dates"]), len(dates))

    def test_daily_table_is_aggregated_for_3d2d(self):
        """表格是日线 → 必须聚合，根数约降到 1/3。"""
        dates = self._sessions(120, 1)
        _, captured = self._run_with(dates, frequency="3D2D", include_partial_week=True)
        self.assertLess(len(captured["target_dates"]), len(dates) // 2)

    def test_mismatched_period_is_rejected_loudly(self):
        """3 日线的表配「日线」→ 必须响亮拒绝，不能静默当日线用。"""
        dates = self._sessions(60, 3)
        result, _ = self._run_with(dates, frequency="D")
        self.assertEqual(result["status"], "error")
        self.assertIn("3日线", result["message"])


if __name__ == "__main__":
    unittest.main()
