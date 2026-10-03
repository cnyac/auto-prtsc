import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sonetto.target_gap_fill import (
    clear_memory_cache,
    complete_tdx_target,
    last_closed_session,
    patch_native_weekly_tail,
)


def make_series(days):
    close = np.array([10.0 + i / 10 for i in range(len(days))])
    ohlcv = {}
    for i, day in enumerate(days):
        ohlcv[day] = {
            "open": close[i] - 0.05, "close": close[i],
            "high": close[i] + 0.1, "low": close[i] - 0.1,
            "volume": 100000.0 + i * 1000, "amount": 1000000.0 + i * 10000,
        }
    return close, days, ohlcv


class TargetGapFillTests(unittest.TestCase):
    def setUp(self):
        clear_memory_cache()

    def test_last_closed_session_on_non_session_days(self):
        # 周六（次日周日也不是交易日）与中秋休市（2026-09-25 周五）都应回落到上一交易日，不得抛异常
        self.assertEqual(last_closed_session("2026-09-26 04:00:00+00:00").strftime("%Y-%m-%d"), "2026-09-24")
        self.assertEqual(last_closed_session("2026-09-25 05:00:00+00:00").strftime("%Y-%m-%d"), "2026-09-24")

    def test_last_closed_session_respects_intraday(self):
        self.assertEqual(
            last_closed_session("2026-07-10 06:00:00+00:00").strftime("%Y-%m-%d"),
            "2026-07-09",
        )
        self.assertEqual(
            last_closed_session("2026-07-10 08:00:00+00:00").strftime("%Y-%m-%d"),
            "2026-07-10",
        )

    def test_no_gap_makes_no_request(self):
        close, days, ohlcv = make_series(["2026-07-08", "2026-07-09"])
        called = []
        result = complete_tdx_target(
            "000001", close, days, ohlcv,
            now="2026-07-10 06:00:00+00:00",
            fetcher=lambda *args: called.append(args),
        )
        self.assertEqual(result.added_count, 0)
        self.assertEqual(called, [])

    def test_gap_is_filled_in_memory_with_volume_calibration(self):
        days = ["2026-07-01", "2026-07-02", "2026-07-03", "2026-07-06", "2026-07-07"]
        close, days, ohlcv = make_series(days)

        def fetcher(code, start, end):
            rows = []
            for day, c, vol, amt in [
                ("2026-07-02", 10.1, 101000, 1010000),
                ("2026-07-03", 10.2, 102000, 1020000),
                ("2026-07-06", 10.3, 103000, 1030000),
                ("2026-07-07", 10.4, 104000, 1040000),
                ("2026-07-08", 10.5, 105000, 1050000),
                ("2026-07-09", 10.6, 106000, 1060000),
            ]:
                rows.append({
                    "日期": pd.Timestamp(day), "开盘": c - .05, "收盘": c,
                    "最高": c + .1, "最低": c - .1,
                    "成交量_raw": vol, "成交额_raw": amt, "symbol": code,
                })
            return pd.DataFrame(rows)

        result = complete_tdx_target(
            "000001", close, days, ohlcv,
            now="2026-07-10 06:00:00+00:00", fetcher=fetcher,
        )
        self.assertEqual(result.added_dates, ["2026-07-08", "2026-07-09"])
        self.assertEqual(result.dates[-1], "2026-07-09")
        self.assertEqual(result.ohlcv["2026-07-09"]["volume"], 106000.0)
        self.assertEqual(result.calibration.volume_multiplier, 1.0)
        self.assertTrue(result.as_response()["temporary"])
        self.assertFalse(result.as_response()["written_to_tdx"])

    def test_native_weekly_history_is_kept_and_tail_rebuilt(self):
        native_days = ["2026-06-26", "2026-07-03"]
        n_close, _, n_ohlcv = make_series(native_days)
        daily_days = ["2026-06-29", "2026-06-30", "2026-07-01", "2026-07-02", "2026-07-03",
                      "2026-07-06", "2026-07-07", "2026-07-08", "2026-07-09"]
        d_close, _, d_ohlcv = make_series(daily_days)
        close, dates, _ = patch_native_weekly_tail(
            n_close, native_days, n_ohlcv,
            d_close, daily_days, d_ohlcv,
            "2026-07-08",
        )
        self.assertEqual(dates[0], "2026-06-26")
        self.assertEqual(dates[1], "2026-07-03")
        self.assertEqual(dates[-1], "2026-07-09")
        self.assertAlmostEqual(close[-1], d_close[-1])

    def _raw_rows(self, code, vol_scale=1.0, amt_scale=1.0):
        rows = []
        for day, c, vol, amt in [
            ("2026-07-02", 10.1, 101000, 1010000),
            ("2026-07-03", 10.2, 102000, 1020000),
            ("2026-07-06", 10.3, 103000, 1030000),
            ("2026-07-07", 10.4, 104000, 1040000),
            ("2026-07-08", 10.5, 105000, 1050000),
            ("2026-07-09", 10.6, 106000, 1060000),
        ]:
            rows.append({
                "日期": pd.Timestamp(day), "开盘": c - .05, "收盘": c,
                "最高": c + .1, "最低": c - .1,
                "成交量_raw": vol * vol_scale, "成交额_raw": amt * amt_scale,
                "symbol": code,
            })
        return pd.DataFrame(rows)

    def test_falls_back_to_tushare_and_recalibrates_units(self):
        days = ["2026-07-01", "2026-07-02", "2026-07-03", "2026-07-06", "2026-07-07"]
        close, days, ohlcv = make_series(days)

        def lb_fail(code, start, end):
            raise RuntimeError("network down")

        # Tushare 口径：手（÷100）/ 千元（÷1000）——校准必须还原为股/元
        def tushare_ok(code, start, end, *, is_index=False):
            return self._raw_rows(code, vol_scale=0.01, amt_scale=0.001)

        with patch("sonetto.target_gap_fill.last_closed_session", return_value=pd.Timestamp("2026-07-09")), \
             patch("sonetto.target_gap_fill.fetch_history_raw", side_effect=lb_fail), \
             patch("sonetto.target_gap_fill.fetch_history_raw_tushare", side_effect=tushare_ok), \
             patch.dict("os.environ", {"TUSHARE_TOKEN": "dummy"}):
            result = complete_tdx_target("000001", close, days, ohlcv)
        self.assertEqual(result.as_response()["source"], "tushare")
        self.assertEqual(result.calibration.volume_multiplier, 100.0)
        self.assertEqual(result.calibration.amount_multiplier, 1000.0)
        self.assertEqual(result.ohlcv["2026-07-09"]["volume"], 106000.0)
        self.assertEqual(result.ohlcv["2026-07-09"]["amount"], 1060000.0)

    def test_uncalibratable_source_falls_through_to_next(self):
        days = ["2026-07-01", "2026-07-02", "2026-07-03", "2026-07-06", "2026-07-07"]
        close, days, ohlcv = make_series(days)

        def lb_fail(code, start, end):
            raise RuntimeError("network down")

        # ×7 不在候选倍率中，校准必须拒绝该源而不是硬吞
        def tushare_polluted(code, start, end, *, is_index=False):
            return self._raw_rows(code, vol_scale=7.0)

        def baostock_ok(code, start, end, *, is_index=False):
            return self._raw_rows(code)

        with patch("sonetto.target_gap_fill.last_closed_session", return_value=pd.Timestamp("2026-07-09")), \
             patch("sonetto.target_gap_fill.fetch_history_raw", side_effect=lb_fail), \
             patch("sonetto.target_gap_fill.fetch_history_raw_tushare", side_effect=tushare_polluted), \
             patch("sonetto.target_gap_fill.fetch_history_raw_baostock", side_effect=baostock_ok), \
             patch.dict("os.environ", {"TUSHARE_TOKEN": "dummy"}):
            result = complete_tdx_target("000001", close, days, ohlcv)
        self.assertEqual(result.as_response()["source"], "baostock")
        self.assertEqual(result.calibration.volume_multiplier, 1.0)
        self.assertEqual(result.ohlcv["2026-07-09"]["volume"], 106000.0)

    def test_all_sources_failing_raises_aggregated_error(self):
        days = ["2026-07-01", "2026-07-02", "2026-07-03", "2026-07-06", "2026-07-07"]
        close, days, ohlcv = make_series(days)

        def fail(*args, **kwargs):
            raise RuntimeError("boom")

        with patch("sonetto.target_gap_fill.last_closed_session", return_value=pd.Timestamp("2026-07-09")), \
             patch("sonetto.target_gap_fill.fetch_history_raw", side_effect=fail), \
             patch("sonetto.target_gap_fill.fetch_history_raw_tushare", side_effect=fail), \
             patch("sonetto.target_gap_fill.fetch_history_raw_baostock", side_effect=fail), \
             patch.dict("os.environ", {"TUSHARE_TOKEN": "dummy"}):
            with self.assertRaises(Exception) as ctx:
                complete_tdx_target("000001", close, days, ohlcv)
        message = str(ctx.exception)
        for name in ("longbridge", "tushare", "baostock"):
            self.assertIn(name, message)

    def test_tushare_skipped_without_token(self):
        days = ["2026-07-01", "2026-07-02", "2026-07-03", "2026-07-06", "2026-07-07"]
        close, days, ohlcv = make_series(days)
        tushare_calls = []

        def lb_fail(code, start, end):
            raise RuntimeError("network down")

        def baostock_ok(code, start, end, *, is_index=False):
            return self._raw_rows(code)

        with patch("sonetto.target_gap_fill.last_closed_session", return_value=pd.Timestamp("2026-07-09")), \
             patch("sonetto.target_gap_fill.fetch_history_raw", side_effect=lb_fail), \
             patch("sonetto.target_gap_fill.fetch_history_raw_tushare",
                   side_effect=lambda *a, **k: tushare_calls.append(a)), \
             patch("sonetto.target_gap_fill.fetch_history_raw_baostock", side_effect=baostock_ok), \
             patch.dict("os.environ", {"TUSHARE_TOKEN": ""}):
            result = complete_tdx_target("000001", close, days, ohlcv)
        self.assertEqual(result.as_response()["source"], "baostock")
        self.assertEqual(tushare_calls, [])

    def test_successful_completion_is_cached_in_process_memory(self):
        days = ["2026-07-01", "2026-07-02", "2026-07-03", "2026-07-06", "2026-07-07"]
        close, days, ohlcv = make_series(days)
        calls = []

        def fake_fetch(code, start, end):
            calls.append((code, start, end))
            rows = []
            for day, c, vol, amt in [
                ("2026-07-02", 10.1, 101000, 1010000),
                ("2026-07-03", 10.2, 102000, 1020000),
                ("2026-07-06", 10.3, 103000, 1030000),
                ("2026-07-07", 10.4, 104000, 1040000),
                ("2026-07-08", 10.5, 105000, 1050000),
                ("2026-07-09", 10.6, 106000, 1060000),
            ]:
                rows.append({
                    "日期": pd.Timestamp(day), "开盘": c - .05, "收盘": c,
                    "最高": c + .1, "最低": c - .1,
                    "成交量_raw": vol, "成交额_raw": amt, "symbol": code,
                })
            return pd.DataFrame(rows)

        with patch("sonetto.target_gap_fill.last_closed_session", return_value=pd.Timestamp("2026-07-09")), \
             patch("sonetto.target_gap_fill.fetch_history_raw", side_effect=fake_fetch):
            first = complete_tdx_target("000001", close, days, ohlcv)
            first.ohlcv["2026-07-09"]["volume"] = -1  # 验证缓存返回防御性副本
            second = complete_tdx_target("000001", close, days, ohlcv)
        self.assertEqual(len(calls), 1)
        self.assertEqual(second.ohlcv["2026-07-09"]["volume"], 106000.0)


if __name__ == "__main__":
    unittest.main()
