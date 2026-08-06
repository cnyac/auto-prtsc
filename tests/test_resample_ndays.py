# -*- coding: utf-8 -*-
"""3日K聚合（resample_ohlcv_ndays）的承重契约。

与周线的关键差别：N 日线没有日历锚点，故**从末端向前**切分。
末根恒为完整 N 根日K —— 这条正是「不需要『包含未完成K』开关」的全部依据，
一旦改成从头往后切，末根会残缺，前端那个开关就必须补回来。
"""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine import resample_ohlcv_ndays


def _mk(n_days, start=1):
    """造 n_days 根日K：第 i 天 close=i，high=i+0.5，low=i-0.5，量额=i。"""
    dates = [f"2020-{1 + (i // 28):02d}-{1 + (i % 28):02d}" for i in range(n_days)]
    close = np.arange(start, start + n_days, dtype=float)
    ohlcv = {d: {"open": c - 0.2, "close": c, "high": c + 0.5, "low": c - 0.5,
                 "volume": c, "amount": c * 10}
             for d, c in zip(dates, close)}
    return close, dates, ohlcv


class TestResampleNDays(unittest.TestCase):

    def test_groups_are_anchored_at_the_end(self):
        """11 天按 3 天一组 → 3 根，丢的是最前面 2 天，不是最后 2 天。"""
        close, dates, ohlcv = _mk(11)
        c, d, o = resample_ohlcv_ndays(close, dates, ohlcv, n=3)
        self.assertEqual(len(c), 3)
        # 末根末日必须是原序列最后一天
        self.assertEqual(d[-1], dates[-1])
        # 首根末日是第 5 个索引（丢弃 dates[0:2]）
        self.assertEqual(d[0], dates[4])

    def test_exact_multiple_drops_nothing(self):
        close, dates, ohlcv = _mk(9)
        c, d, o = resample_ohlcv_ndays(close, dates, ohlcv, n=3)
        self.assertEqual(len(c), 3)
        self.assertEqual(d, [dates[2], dates[5], dates[8]])

    def test_ohlc_is_a_real_aggregation(self):
        """open=组内首日开盘, high=max, low=min, close=末日收盘, 量额=求和。"""
        close, dates, ohlcv = _mk(6)          # close = 1..6
        c, d, o = resample_ohlcv_ndays(close, dates, ohlcv, n=3)
        first = o[d[0]]                        # 覆盖 close 1,2,3
        self.assertAlmostEqual(first["open"], 0.8)      # 第1天 open = 1-0.2
        self.assertAlmostEqual(first["high"], 3.5)      # max(1.5,2.5,3.5)
        self.assertAlmostEqual(first["low"], 0.5)       # min(0.5,1.5,2.5)
        self.assertAlmostEqual(first["close"], 3.0)     # 末日收盘
        self.assertAlmostEqual(first["volume"], 6.0)    # 1+2+3
        self.assertAlmostEqual(first["amount"], 60.0)   # 10+20+30
        self.assertAlmostEqual(c[0], 3.0)

    def test_close_array_matches_ohlcv_close(self):
        close, dates, ohlcv = _mk(20)
        c, d, o = resample_ohlcv_ndays(close, dates, ohlcv, n=3)
        for i, day in enumerate(d):
            self.assertAlmostEqual(c[i], o[day]["close"])

    def test_ma_is_recomputed_on_the_aggregated_series(self):
        """MA 必须在聚合后的序列上重算，而不是沿用日线 MA。"""
        close, dates, ohlcv = _mk(30)
        c, d, o = resample_ohlcv_ndays(close, dates, ohlcv, n=3)
        # close 序列为等差 3,6,9,... → 5 根的均线 = 中间那根
        self.assertAlmostEqual(o[d[4]]["ma5"], float(np.mean(c[:5])), places=3)
        self.assertIsNone(o[d[0]]["ma5"])   # 不足 5 根时为 None

    def test_too_short_series_is_a_loud_error(self):
        close, dates, ohlcv = _mk(2)
        with self.assertRaises(ValueError):
            resample_ohlcv_ndays(close, dates, ohlcv, n=3)

    def test_n_below_two_is_rejected(self):
        close, dates, ohlcv = _mk(10)
        with self.assertRaises(ValueError):
            resample_ohlcv_ndays(close, dates, ohlcv, n=1)


if __name__ == "__main__":
    unittest.main()
