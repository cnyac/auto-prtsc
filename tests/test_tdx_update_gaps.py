"""通达信增量更新的断档防护契约（2026-09-24 事故：客户端缺盘后数据，5504 只个股被带洞写入 20 个交易日）。

- 客户端覆盖探针：基准标的在「库尾/库内空档 ~ 目标日」缺交易日 → 整类中止，不写任何切片
- 日线增量起点：库内近一年有内部缺口时从缺口前起取，补齐后重叠合并
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "tdx"))
import tdx_update as tu  # noqa: E402


def setUpModule():
    # 刷新缓存会真的去连通达信客户端（CI 上没有），一律替身；返回 False 等同「刷新无效」
    global _refresh_patch
    _refresh_patch = patch.object(tu.tf, "refresh_daily_cache", return_value=False)
    _refresh_patch.start()


def tearDownModule():
    _refresh_patch.stop()

TARGET = pd.Timestamp("2026-09-24")
# 2026-08-17 ~ 09-24 的 XSHG 交易日
SESSIONS = sorted(tu._sessions("2026-08-17", "2026-09-24"))


def _slice(dates):
    return pd.DataFrame({"日期": pd.to_datetime(dates), "开盘": 1.0, "收盘": 1.0, "最高": 1.0, "最低": 1.0,
                         "成交量": 1.0, "成交额": 1.0, "symbol": "000001"})


class TestFirstInternalGap(unittest.TestCase):
    def test_no_gap(self):
        self.assertIsNone(tu._first_internal_gap(SESSIONS, TARGET))

    def test_hole_is_found(self):
        holed = [d for d in SESSIONS if not (pd.Timestamp("2026-08-27") <= d <= pd.Timestamp("2026-09-23"))]
        self.assertEqual(tu._first_internal_gap(holed, TARGET), pd.Timestamp("2026-08-27"))

    def test_tail_lag_is_not_an_internal_gap(self):
        self.assertIsNone(tu._first_internal_gap([d for d in SESSIONS if d <= pd.Timestamp("2026-09-01")], TARGET))


class TestClientCoverageProbe(unittest.TestCase):
    def _probe(self, client_dates):
        root = tempfile.mkdtemp()
        out = os.path.join(root, tu.OUT_SUBDIR[("A", "stock")])
        os.makedirs(out)
        _slice([d for d in SESSIONS if d <= pd.Timestamp("2026-08-26")]).to_parquet(os.path.join(out, "000001.parquet"))
        with patch.object(tu.tf, "fetch_daily", return_value=_slice(client_dates)):
            return tu.client_coverage_missing("stock", root, TARGET)

    def test_client_missing_days_are_reported(self):
        client = [d for d in SESSIONS if d <= pd.Timestamp("2026-08-26")] + [TARGET]
        missing = self._probe(client)
        self.assertEqual(missing[0], pd.Timestamp("2026-08-27"))
        self.assertEqual(missing[-1], pd.Timestamp("2026-09-23"))

    def test_full_client_passes(self):
        self.assertEqual(self._probe(SESSIONS), [])


class TestUpdateOneRepairsGap(unittest.TestCase):
    def test_fetch_starts_before_internal_gap(self):
        holed = [d for d in SESSIONS if not (pd.Timestamp("2026-08-27") <= d <= pd.Timestamp("2026-09-23"))]
        root = tempfile.mkdtemp()
        path = os.path.join(root, "000001.parquet")
        _slice(holed).to_parquet(path)
        calls = []

        def fake_fetch(code, start, end, market, kind):
            calls.append(start)
            return _slice([d for d in SESSIONS if d >= pd.Timestamp(start)])

        with patch.object(tu.tf, "fetch_daily", side_effect=fake_fetch):
            status, _ = tu.update_one("000001", "A", "stock", path, TARGET, None)
        self.assertEqual(status, "append")
        self.assertLessEqual(pd.Timestamp(calls[0]), pd.Timestamp("2026-08-27"))
        out = pd.to_datetime(pd.read_parquet(path)["日期"])
        self.assertTrue(set(SESSIONS) <= set(out))


class TestIndexContinuity(unittest.TestCase):
    """指数不停牌：客户端只给「当天一根」时拒写，库停在原尾部，不造空档。"""

    def test_lone_bar_is_rejected_for_index(self):
        root = tempfile.mkdtemp()
        path = os.path.join(root, "sz399004.parquet")
        base = [d for d in SESSIONS if d <= pd.Timestamp("2026-08-26")]
        _slice(base).to_parquet(path)
        with patch.object(tu.tf, "fetch_daily", return_value=_slice([base[-1], TARGET])):
            status, _ = tu.update_one("sz399004", "A", "index", path, TARGET, None)
        self.assertEqual(status, "skip_gap")
        self.assertEqual(pd.to_datetime(pd.read_parquet(path)["日期"]).max(), pd.Timestamp("2026-08-26"))

    def test_refresh_then_refetch_fills_index(self):
        # 客户端本地缺（只给当天一根）→ 刷新缓存 → 再取拿到完整区间 → 正常追加，无空档
        root = tempfile.mkdtemp()
        path = os.path.join(root, "sz399299.parquet")
        base = [d for d in SESSIONS if d <= pd.Timestamp("2026-08-26")]
        _slice(base).to_parquet(path)
        responses = [_slice([base[-1], TARGET]), _slice(SESSIONS)]
        with patch.object(tu.tf, "fetch_daily", side_effect=lambda *a, **k: responses.pop(0)),              patch.object(tu.tf, "refresh_daily_cache", return_value=True) as rf:
            status, _ = tu.update_one("sz399299", "A", "index", path, TARGET, None)
        rf.assert_called_once()
        self.assertEqual(status, "append")
        self.assertTrue(set(SESSIONS) <= set(pd.to_datetime(pd.read_parquet(path)["日期"])))

    def test_stock_lone_bar_is_not_blocked_here(self):
        # 个股可能是停牌复牌，单只不拦（由开跑前探针兜底）
        root = tempfile.mkdtemp()
        path = os.path.join(root, "000016.parquet")
        base = [d for d in SESSIONS if d <= pd.Timestamp("2026-08-26")]
        _slice(base).to_parquet(path)
        with patch.object(tu.tf, "fetch_daily", return_value=_slice([base[-1], TARGET])):
            status, _ = tu.update_one("000016", "A", "stock", path, TARGET, None)
        self.assertEqual(status, "append")


class TestHongKongIndexCalendar(unittest.TestCase):
    """上交所转播港股指数按沪港交易日交集校验，休市不能填假行情，真缺口仍拒写。"""

    def _update(self, code, missing_day=None):
        target = pd.Timestamp("2026-10-28")
        calendars = ("XSHG", "XHKG")
        dates = sorted(tu._sessions("2026-09-14", target, calendars))
        if missing_day:
            dates.remove(pd.Timestamp(missing_day))
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, code + ".parquet")
            _slice([d for d in dates if d <= pd.Timestamp("2026-09-24")]).to_parquet(path)
            before = Path(path).read_bytes()
            with patch.object(tu.tf, "fetch_daily", return_value=_slice(dates)):
                status, _ = tu.update_one(code, "A", "index", path, target, None)
            after = Path(path).read_bytes()
            return status, pd.to_datetime(pd.read_parquet(path)["日期"]), before == after

    def test_hong_kong_holiday_is_not_a_gap(self):
        for code in ("sh000867", "sh000869"):
            status, dates, _ = self._update(code)
            self.assertEqual(status, "append")
            self.assertEqual(dates.max(), pd.Timestamp("2026-10-28"))
            self.assertNotIn(pd.Timestamp("2026-10-19"), set(dates))
            self.assertNotIn(pd.Timestamp("2026-10-02"), set(dates))  # 沪市休市，虽港股开市也无转播

    def test_real_missing_session_still_rejects_without_writing(self):
        for code in ("sh000867", "sh000869"):
            status, _, unchanged = self._update(code, "2026-10-20")
            self.assertEqual(status, "skip_gap")
            self.assertTrue(unchanged)

    def test_mainland_index_retains_mainland_calendar(self):
        status, _, unchanged = self._update("sh000001")
        self.assertEqual(status, "skip_gap")  # A股10月19日开市，缺少此日仍要拒写
        self.assertTrue(unchanged)


if __name__ == "__main__":
    unittest.main()
