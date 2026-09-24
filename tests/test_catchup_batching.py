"""catch-up 攒批落盘契约：只拉交易日；每 CATCHUP_WRITE_EVERY 个交易日写一次全库；
一批写完才把这批天数标 ok；所有交易日的数据都落盘、不丢天。全程假 Tushare + 临时目录。"""
import os
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

import a.update as au


class _FakeState:
    def __init__(self, *a, **kw):
        self.resumed, self.done_count, self.total = False, 0, 0
        self.marks = []

    def is_done(self, key):
        return False

    def mark(self, key, status, reason=None):
        self.marks.append((key, status))

    def set_phase(self, *a, **kw):
        pass

    def finish(self, *a, **kw):
        pass


class _FakePro:
    def __init__(self):
        self.daily_calls = []

    def daily(self, trade_date):
        self.daily_calls.append(trade_date)
        return pd.DataFrame([{
            "ts_code": "000001.SZ", "trade_date": trade_date,
            "open": 10.0, "close": 10.5, "high": 11.0, "low": 9.5, "pre_close": 10.0,
            "vol": 1000.0, "amount": 1050.0, "pct_chg": 5.0, "change": 0.5,
        }])


def _seed_slice(path, last_day):
    dates = pd.bdate_range(end=last_day, periods=5)
    pd.DataFrame({
        "日期": dates, "股票代码": "000001",
        "开盘": 10.0, "收盘": 10.0, "最高": 10.0, "最低": 10.0,
        "成交量": 1.0, "成交额": 1.0, "振幅": 0.0, "涨跌幅": 0.0, "涨跌额": 0.0,
        "换手率": float("nan"), "symbol": "000001",
    }).to_parquet(path)


class TestCatchUpBatching(unittest.TestCase):
    def _run(self, write_every):
        tmp = tempfile.mkdtemp()
        slices, idx = os.path.join(tmp, "slices"), os.path.join(tmp, "index_slices")
        os.makedirs(slices)
        os.makedirs(idx)
        _seed_slice(os.path.join(slices, "000001.parquet"), "2026-08-03")
        pro, state = _FakePro(), _FakeState()
        writes = []
        real_write = au._batch_write_slices

        def counting_write(updates, slices_dir, **kw):
            writes.append(sorted({r["日期"] for rows in updates.values() for r in rows}))
            return real_write(updates, slices_dir, **kw)

        with patch("tushare.pro_api", return_value=pro), \
             patch.object(au, "_target_trading_day", return_value="2026-08-14"), \
             patch.object(au, "_scan_min_latest_date", return_value="2026-08-03"), \
             patch.object(au, "UpdateState", return_value=state), \
             patch.object(au, "SLICES_DIR", slices), \
             patch.object(au, "INDEX_SLICES_DIR", idx), \
             patch.object(au, "LOCK_DIR", tmp), \
             patch.object(au._cfg, "QUANT_DATA", tmp), \
             patch.object(au, "_batch_write_slices", side_effect=counting_write), \
             patch.object(au, "CATCHUP_WRITE_EVERY", write_every), \
             patch("a.build.build_from_universe"):
            au.catch_up_update(pool_path="unused", parquet_path="unused")
        out = pd.read_parquet(os.path.join(slices, "000001.parquet"))
        return pro, state, writes, out

    # 2026-08-04 ~ 08-14 共 9 个交易日（08-08/09 周末）
    TRADING = ["20260804", "20260805", "20260806", "20260807", "20260810",
               "20260811", "20260812", "20260813", "20260814"]

    def test_only_trading_days_are_fetched(self):
        pro, *_ = self._run(10)
        # 目标日单独先拉一次（圈定在市集合），循环里复用不重复拉
        self.assertEqual(sorted(set(pro.daily_calls)), self.TRADING)
        self.assertEqual(len(pro.daily_calls), len(self.TRADING))

    def test_batches_and_no_day_lost(self):
        _, state, writes, out = self._run(4)
        self.assertEqual([len(w) for w in writes], [4, 4, 1])
        new_days = pd.to_datetime(out["日期"]).dt.strftime("%Y%m%d")
        self.assertTrue(set(self.TRADING) <= set(new_days))
        self.assertEqual(out["日期"].duplicated().sum(), 0)
        self.assertEqual(sorted(k for k, s in state.marks if s == "ok"), self.TRADING)

    def test_single_batch_when_gap_is_small(self):
        _, _, writes, _ = self._run(10)
        self.assertEqual(len(writes), 1)


if __name__ == "__main__":
    unittest.main()
