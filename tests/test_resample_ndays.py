# -*- coding: utf-8 -*-
"""3日K聚合（resample_ohlcv_ndays）的承重契约 —— 同花顺口径。

规则是 2026-08-13 用中际旭创 300308 的同花顺 3 日线导出反推出来的
（1110 根标签逐根命中）。**改动这里之前先想清楚：老板看的是同花顺的图，
口径一旦漂移，报告和他手上的 K 线就对不上了。**

三条最容易被"顺手简化"掉、掉了就出错的：
  1. 按自然年重新起算 —— 跨年不合并
  2. 锚点是**标的自己**在该年的首个交易日，不是市场日历
  3. 每年末根吃余数（可能 1~2 天），这是同花顺自己的口径，不是 bug
"""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sonetto.engine import resample_ohlcv_ndays, drop_incomplete_last_ndays


def _mk(dates, start=1.0):
    """按给定日期列表造 (close, dates, ohlcv)：第 i 天 close=start+i。"""
    close = np.arange(start, start + len(dates), dtype=float)
    ohlcv = {d: {"open": c - 0.2, "close": c, "high": c + 0.5, "low": c - 0.5,
                 "volume": c, "amount": c * 10}
             for d, c in zip(dates, close)}
    return close, list(dates), ohlcv


class TestResampleNDaysTHS(unittest.TestCase):

    def test_label_is_last_day_of_group(self):
        dates = [f"2024-01-{d:02d}" for d in range(1, 10)]     # 9 天 → 3 根
        c, d, o, sizes = resample_ohlcv_ndays(*_mk(dates), n=3)
        self.assertEqual(d, ["2024-01-03", "2024-01-06", "2024-01-09"])
        self.assertEqual(sizes, [3, 3, 3])

    def test_year_boundary_resets_the_grouping(self):
        """跨年必须断开：2024 剩 2 天单独成根，2025 从头重新数。"""
        dates = ["2024-12-30", "2024-12-31", "2025-01-02", "2025-01-03", "2025-01-06"]
        c, d, o, sizes = resample_ohlcv_ndays(*_mk(dates), n=3)
        self.assertEqual(d, ["2024-12-31", "2025-01-06"])
        self.assertEqual(sizes, [2, 3])          # 年末残根 2 天，新年整根 3 天

    def test_year_end_remainder_is_kept_not_dropped(self):
        """每年末根吃余数是同花顺口径，必须保留（不是"未完成"）。"""
        dates = ["2023-01-03", "2023-01-04", "2023-01-05", "2023-12-29",
                 "2024-01-02", "2024-01-03", "2024-01-04"]
        c, d, o, sizes = resample_ohlcv_ndays(*_mk(dates), n=3)
        self.assertEqual(d, ["2023-01-05", "2023-12-29", "2024-01-04"])
        self.assertEqual(sizes, [3, 1, 3])

    def test_anchor_is_first_available_day_not_market_calendar(self):
        """锚点是序列自己的首日：从 01-15 开始的序列，首根就是它自己的前 3 根，
        而不是按市场年初对齐后的某个偏移。"""
        dates = ["2024-01-15", "2024-01-16", "2024-01-17", "2024-01-18"]
        c, d, o, sizes = resample_ohlcv_ndays(*_mk(dates), n=3)
        self.assertEqual(d, ["2024-01-17", "2024-01-18"])
        self.assertEqual(sizes, [3, 1])

    def test_ohlc_is_a_real_aggregation(self):
        dates = ["2024-01-01", "2024-01-02", "2024-01-03"]
        c, d, o, sizes = resample_ohlcv_ndays(*_mk(dates), n=3)   # close = 1,2,3
        bar = o["2024-01-03"]
        self.assertAlmostEqual(bar["open"], 0.8)       # 首日开盘
        self.assertAlmostEqual(bar["high"], 3.5)       # 组内最高
        self.assertAlmostEqual(bar["low"], 0.5)        # 组内最低
        self.assertAlmostEqual(bar["close"], 3.0)      # 末日收盘
        self.assertAlmostEqual(bar["volume"], 6.0)     # 求和
        self.assertAlmostEqual(bar["amount"], 60.0)
        self.assertAlmostEqual(c[0], 3.0)

    def test_ma_recomputed_on_aggregated_series(self):
        dates = [f"2024-{1 + i // 28:02d}-{1 + i % 28:02d}" for i in range(30)]
        c, d, o, sizes = resample_ohlcv_ndays(*_mk(dates), n=3)
        self.assertAlmostEqual(o[d[4]]["ma5"], float(np.mean(c[:5])), places=3)
        self.assertIsNone(o[d[0]]["ma5"])

    def test_empty_and_bad_n_are_loud(self):
        with self.assertRaises(ValueError):
            resample_ohlcv_ndays(np.array([]), [], {}, n=3)
        with self.assertRaises(ValueError):
            resample_ohlcv_ndays(*_mk(["2024-01-01"] * 1), n=1)


class TestDropIncompleteLastNDays(unittest.TestCase):

    def test_drops_only_when_last_bar_is_short(self):
        c, d, o = _mk(["2024-01-03", "2024-01-06", "2024-01-08"])
        c2, d2, o2, dropped = drop_incomplete_last_ndays(c, d, o, [3, 3, 2], n=3)
        self.assertEqual(dropped, 2)
        self.assertEqual(d2, ["2024-01-03", "2024-01-06"])
        self.assertNotIn("2024-01-08", o2)
        self.assertEqual(len(c2), 2)

    def test_complete_last_bar_is_untouched(self):
        c, d, o = _mk(["2024-01-03", "2024-01-06", "2024-01-09"])
        c2, d2, o2, dropped = drop_incomplete_last_ndays(c, d, o, [3, 3, 3], n=3)
        self.assertEqual(dropped, 0)
        self.assertEqual(d2, d)

    def test_never_empties_the_series(self):
        """只剩一根且是残根时不剔除 —— 剔了就没数据可匹配了。"""
        c, d, o = _mk(["2024-01-02"])
        c2, d2, o2, dropped = drop_incomplete_last_ndays(c, d, o, [1], n=3)
        self.assertEqual(dropped, 0)
        self.assertEqual(len(d2), 1)


if __name__ == "__main__":
    unittest.main()
