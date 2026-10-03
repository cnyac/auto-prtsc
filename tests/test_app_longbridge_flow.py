import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sonetto import app_base
from sonetto.app_base import AppConfig
from sonetto.longbridge_fetchers import UnitCalibrationError
from sonetto.target_gap_fill import GapFillResult


class AppLongbridgeFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        a_dir = root / "tdx_db" / "a"
        slices = root / "tdx_db" / "quant_data" / "slices"
        a_dir.mkdir(parents=True)
        slices.mkdir(parents=True)

        dates = pd.to_datetime(["2026-07-03", "2026-07-06", "2026-07-07"])
        pd.DataFrame({"000001": [10.0, 10.1, 10.2]}, index=dates).to_parquet(a_dir / "close.parquet")
        detail = pd.DataFrame({
            "code": ["000001"] * 3, "date": dates,
            "open": [9.9, 10.0, 10.1], "close": [10.0, 10.1, 10.2],
            "high": [10.1, 10.2, 10.3], "low": [9.8, 9.9, 10.0],
            "volume": [100000, 101000, 102000], "amount": [1000000, 1010000, 1020000],
        })
        detail.to_parquet(a_dir / "detail.parquet", index=False)
        with open(a_dir / "names.json", "w", encoding="utf-8") as f:
            json.dump({"000001": "平安银行"}, f, ensure_ascii=False)
        self.slice_path = slices / "000001.parquet"
        pd.DataFrame({
            "日期": dates, "股票代码": ["000001"] * 3,
            "开盘": [9.9, 10.0, 10.1], "收盘": [10.0, 10.1, 10.2],
            "最高": [10.1, 10.2, 10.3], "最低": [9.8, 9.9, 10.0],
            "成交量": [100000.0, 101000.0, 102000.0],
            "成交额": [1000000.0, 1010000.0, 1020000.0],
            "振幅": [np.nan] * 3, "涨跌幅": [np.nan] * 3,
            "涨跌额": [np.nan] * 3, "换手率": [np.nan] * 3,
            "symbol": ["000001"] * 3,
        }).to_parquet(self.slice_path, index=False)

        self.paths = {"a": a_dir, "slices": slices}
        config = AppConfig(
            market="A", port=0,
            parquet_file=str(a_dir / "close.parquet"),
            detail_file=str(a_dir / "detail.parquet"),
            names_file=str(a_dir / "names.json"),
            pool_file=str(a_dir / "pool.json"),
            etf_sources_file=str(a_dir / "etf.json"),
            report_dir=str(root / "reports"),
            slices_dir=str(slices),
            normalize_code=lambda x: x,
            search_all_stocks=lambda: [],
            alt_sources={"tdx": {
                "parquet_file": str(a_dir / "close.parquet"),
                "detail_file": str(a_dir / "detail.parquet"),
                "names_file": str(a_dir / "names.json"),
                "slices_dir": str(slices),
            }},
        )
        self.app = app_base.create_app(config)
        self.app.testing = True

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def completed_result(*args, **kwargs):
        close = np.array([10.0, 10.1, 10.2, 10.3, 10.4])
        dates = ["2026-07-03", "2026-07-06", "2026-07-07", "2026-07-08", "2026-07-09"]
        ohlcv = {d: {
            "open": c - .1, "close": c, "high": c + .1, "low": c - .2,
            "volume": 100000 + i * 1000, "amount": 1000000 + i * 10000,
        } for i, (d, c) in enumerate(zip(dates, close))}
        return GapFillResult(
            close, dates, ohlcv, ["2026-07-08", "2026-07-09"], "2026-07-09",
        )

    def test_tdx_target_is_completed_before_match_without_touching_slice(self):
        before = self.slice_path.read_bytes()
        fake_info = {"vol_weight_degraded": False}
        with patch("sonetto.target_gap_fill.complete_tdx_target", side_effect=self.completed_result), \
             patch("sonetto.target_gap_fill.last_closed_session", return_value=pd.Timestamp("2026-07-09")), \
             patch.object(app_base, "run_pattern_search", return_value=([{"x": 1}], fake_info)) as search, \
             patch.object(app_base, "generate_html_report", return_value=str(Path(self.tmp.name) / "r.html")), \
             patch.object(app_base._cfg, "TDX_ONLY", True):
            response = self.app.test_client().post("/api/run", json={
                "code": "000001", "data_source": "tdx", "min_len": 2, "max_len": 3,
            })
        self.assertEqual(response.status_code, 200, response.get_json())
        payload = response.get_json()
        self.assertEqual(payload["data_completion"]["added_count"], 2)
        self.assertTrue(payload["data_completion"]["temporary"])
        self.assertFalse(payload["data_completion"]["written_to_tdx"])
        passed_dates = search.call_args.kwargs["target_dates"]
        self.assertEqual(passed_dates[-1], "2026-07-09")
        self.assertEqual(before, self.slice_path.read_bytes())

    def test_tencent_today_is_spliced_after_longbridge_completion(self):
        fake_info = {"vol_weight_degraded": False}
        snapshot = {
            "date_str": "20260710", "timestamp": "20260710143000",
            "开盘": 10.45, "收盘": 10.55, "昨收": 10.4,
            "最高": 10.6, "最低": 10.4,
            "成交量": 123456.0, "成交额": 1300000.0,
        }
        with patch("sonetto.target_gap_fill.complete_tdx_target", side_effect=self.completed_result), \
             patch("sonetto.target_gap_fill.last_closed_session", return_value=pd.Timestamp("2026-07-09")), \
             patch("a.etf_fetchers.fetch_snapshot_tencent_raw", return_value=snapshot), \
             patch.object(app_base, "run_pattern_search", return_value=([{"x": 1}], fake_info)) as search, \
             patch.object(app_base, "generate_html_report", return_value=str(Path(self.tmp.name) / "r.html")), \
             patch.object(app_base._cfg, "TDX_ONLY", True):
            response = self.app.test_client().post("/api/run", json={
                "code": "000001", "data_source": "tdx", "min_len": 2, "max_len": 3,
                "include_intraday": True,
            })
        self.assertEqual(response.status_code, 200, response.get_json())
        payload = response.get_json()
        self.assertEqual(payload["data_completion"]["added_dates"][-1], "2026-07-09")
        self.assertEqual(payload["intraday"]["as_of"], "14:30")
        self.assertEqual(search.call_args.kwargs["target_dates"][-1], "2026-07-10")

    def test_stale_tdx_is_blocked_when_volume_calibration_fails(self):
        with patch("sonetto.target_gap_fill.complete_tdx_target", side_effect=UnitCalibrationError("成交量无法与 TDX 对齐")), \
             patch("sonetto.target_gap_fill.last_closed_session", return_value=pd.Timestamp("2026-07-09")), \
             patch.object(app_base._cfg, "TDX_ONLY", True):
            response = self.app.test_client().post("/api/run", json={
                "code": "000001", "data_source": "tdx", "min_len": 2, "max_len": 3,
            })
        self.assertEqual(response.status_code, 400)
        payload = response.get_json()
        self.assertEqual(payload["error_type"], "tdx_stale")
        self.assertIn("成交量无法与 TDX 对齐", payload["message"])
        self.assertIn("更新通达信库", payload["suggestion"])


if __name__ == "__main__":
    unittest.main()
