"""schema 校验 + 断档护栏 在真实写盘函数上的集成测试。

全部使用 tempfile.mkdtemp() 沙箱目录，绝不触碰 quant_data/ 下的真实 parquet/manifest。
绝不调用任何真实更新函数（catch_up_update/daily_incremental_update 等）或网络/API——
只直接调用被测的底层写盘函数（_batch_write_slices/_write_a_slice/etf update_one），
并把"新数据"作为已经构造好的 DataFrame/dict 直接传入，不经过任何真实数据源。
"""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import a.update as au  # noqa: E402
import a.etf_update as aeu  # noqa: E402
import us.update as uu  # noqa: E402


def _mkslice(dirpath, code, dates, cols13=True):
    """在沙箱目录里写一个 A 股个股切片（13 列或 8 列）。"""
    rows = []
    for d in dates:
        row = {"日期": pd.Timestamp(d), "开盘": 1.0, "收盘": 1.0, "最高": 1.0, "最低": 1.0,
               "成交量": 100.0, "成交额": 100.0, "symbol": code}
        if cols13:
            row.update({"股票代码": code, "振幅": 0.1, "涨跌幅": 0.1, "涨跌额": 0.01, "换手率": 0.5})
        rows.append(row)
    df = pd.DataFrame(rows)
    df.to_parquet(Path(dirpath) / f"{code}.parquet", engine="pyarrow")


class BatchWriteSlicesTests(unittest.TestCase):
    """_batch_write_slices 是 catch_up_update 的核心写盘函数，也是现象B
    （2109 只 SH 股票同时静默断档）实际发生的位置。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="batch_write_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_normal_continuous_write_succeeds(self):
        _mkslice(self.tmp, "000001", ["2026-07-21"])
        updates = {"000001": [{"日期": "2026-07-22", "股票代码": "000001",
                                "开盘": 1.1, "收盘": 1.2, "最高": 1.3, "最低": 1.0,
                                "成交量": 200.0, "成交额": 200.0, "振幅": 0.1,
                                "涨跌幅": 0.1, "涨跌额": 0.01, "换手率": 0.5, "symbol": "000001"}]}
        written, manifest = au._batch_write_slices(updates, self.tmp)
        self.assertEqual(written, 1)
        out = pd.read_parquet(Path(self.tmp) / "000001.parquet")
        self.assertEqual(len(out), 2)

    def test_schema_extra_column_dropped_not_rejected(self):
        """新数据带了未知列（模拟数据源意外多返回一个字段）——应丢列告警，仍正常写入。"""
        _mkslice(self.tmp, "000001", ["2026-07-21"])
        updates = {"000001": [{"日期": "2026-07-22", "股票代码": "000001",
                                "开盘": 1.1, "收盘": 1.2, "最高": 1.3, "最低": 1.0,
                                "成交量": 200.0, "成交额": 200.0, "振幅": 0.1,
                                "涨跌幅": 0.1, "涨跌额": 0.01, "换手率": 0.5, "symbol": "000001",
                                "unexpected_field": "xxx"}]}
        written, manifest = au._batch_write_slices(updates, self.tmp)
        self.assertEqual(written, 1)
        out = pd.read_parquet(Path(self.tmp) / "000001.parquet")
        self.assertNotIn("unexpected_field", out.columns)

    def test_isolated_suspension_resume_not_blocked(self):
        """批次里绝大多数标的正常续接，只有少数几只（个别停牌恢复）出现真实断档——
        这些少数标的不应被断档护栏拦截（对应用户要求的"停牌不被误拦"核心用例）。"""
        n_normal = 200
        n_gapped = 3  # 1.5%，远低于系统性阈值
        updates = {}
        for i in range(n_normal):
            code = f"N{i:04d}"
            _mkslice(self.tmp, code, ["2026-07-21"])
            updates[code] = [{"日期": "2026-07-22", "股票代码": code,
                               "开盘": 1.0, "收盘": 1.0, "最高": 1.0, "最低": 1.0,
                               "成交量": 100.0, "成交额": 100.0, "振幅": 0.0,
                               "涨跌幅": 0.0, "涨跌额": 0.0, "换手率": 0.0, "symbol": code}]
        for i in range(n_gapped):
            code = f"G{i:04d}"
            _mkslice(self.tmp, code, ["2026-05-13"])  # 早早停牌
            updates[code] = [{"日期": "2026-06-16", "股票代码": code,  # 今天复牌
                               "开盘": 1.0, "收盘": 1.0, "最高": 1.0, "最低": 1.0,
                               "成交量": 100.0, "成交额": 100.0, "振幅": 0.0,
                               "涨跌幅": 0.0, "涨跌额": 0.0, "换手率": 0.0, "symbol": code}]

        written, manifest = au._batch_write_slices(updates, self.tmp)
        self.assertEqual(written, n_normal + n_gapped,
                          "个别停牌恢复的标的应该正常写入，不应被断档护栏拦截")
        for i in range(n_gapped):
            code = f"G{i:04d}"
            out = pd.read_parquet(Path(self.tmp) / f"{code}.parquet")
            self.assertIn(pd.Timestamp("2026-06-16"), set(out["日期"]))

    def test_mass_simultaneous_gap_blocked(self):
        """批次里大部分标的同时出现完全相同的断档（现象B真实场景：某交易所某时段
        静默失败）——这批标的应被断档护栏整体拒绝，不写入。"""
        n = 100
        updates = {}
        for i in range(n):
            code = f"S{i:04d}"
            _mkslice(self.tmp, code, ["2026-05-13"])
            updates[code] = [{"日期": "2026-06-16", "股票代码": code,
                               "开盘": 1.0, "收盘": 1.0, "最高": 1.0, "最低": 1.0,
                               "成交量": 100.0, "成交额": 100.0, "振幅": 0.0,
                               "涨跌幅": 0.0, "涨跌额": 0.0, "换手率": 0.0, "symbol": code}]
        written, manifest = au._batch_write_slices(updates, self.tmp)
        self.assertEqual(written, 0, "同一批次里全部标的同时断档应判定为系统性故障，全部拒绝写入")
        # 原切片应保持不变（仍只有停牌前那一天）
        out = pd.read_parquet(Path(self.tmp) / "S0000.parquet")
        self.assertEqual(len(out), 1)


class WriteASliceTests(unittest.TestCase):
    """_write_a_slice 是 update_single_stock 的写盘函数：schema 校验适用，
    断档护栏本次刻意不接入（见报告里的作用域说明）。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="write_a_slice_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_extra_column_dropped(self):
        existing = pd.DataFrame([{"日期": pd.Timestamp("2026-07-21"), "开盘": 1.0, "收盘": 1.0,
                                   "最高": 1.0, "最低": 1.0, "成交量": 100.0, "成交额": 100.0,
                                   "symbol": "000001"}])
        new_df = pd.DataFrame([{"日期": "2026-07-22", "开盘": 1.1, "收盘": 1.2,
                                 "最高": 1.3, "最低": 1.0, "成交量": 200.0, "成交额": 200.0,
                                 "symbol": "000001", "junk_col": 42}])
        slice_path = Path(self.tmp) / "000001.parquet"
        combined = au._write_a_slice(str(slice_path), existing, new_df, symbol="000001", is_index=False)
        self.assertNotIn("junk_col", combined.columns)
        out = pd.read_parquet(slice_path)
        self.assertNotIn("junk_col", out.columns)

    def test_missing_required_column_raises_when_no_existing(self):
        new_df = pd.DataFrame([{"日期": "2026-07-22", "开盘": 1.1, "收盘": 1.2,
                                 "最高": 1.3,
                                 # 缺"最低"
                                 "成交量": 200.0, "成交额": 200.0, "symbol": "000001"}])
        slice_path = Path(self.tmp) / "000001.parquet"
        with self.assertRaises(ValueError):
            au._write_a_slice(str(slice_path), None, new_df, symbol="000001", is_index=False)

    def test_valid_backfill_data_written_normally(self):
        """回填历史中间缺口场景：existing 已含缺口两侧的日期，new_df 补齐中间。"""
        existing = pd.DataFrame([
            {"日期": pd.Timestamp("2026-05-13"), "开盘": 1.0, "收盘": 1.0, "最高": 1.0,
             "最低": 1.0, "成交量": 100.0, "成交额": 100.0, "symbol": "000001"},
            {"日期": pd.Timestamp("2026-06-16"), "开盘": 1.0, "收盘": 1.0, "最高": 1.0,
             "最低": 1.0, "成交量": 100.0, "成交额": 100.0, "symbol": "000001"},
        ])
        new_df = pd.DataFrame([{"日期": "2026-05-14", "开盘": 1.0, "收盘": 1.0,
                                 "最高": 1.0, "最低": 1.0, "成交量": 100.0, "成交额": 100.0,
                                 "symbol": "000001"}])
        slice_path = Path(self.tmp) / "000001.parquet"
        combined = au._write_a_slice(str(slice_path), existing, new_df, symbol="000001", is_index=False)
        self.assertEqual(len(combined), 3)
        self.assertIn(pd.Timestamp("2026-05-14"), set(combined["日期"]))


class EtfUpdateSchemaTests(unittest.TestCase):
    """a/etf_update.py update_one：真实回归场景是腾讯快照兜底带"昨收"字段。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etf_schema_test_")
        self._orig_dir = aeu.ETF_SLICES_DIR
        aeu.ETF_SLICES_DIR = self.tmp

    def tearDown(self):
        aeu.ETF_SLICES_DIR = self._orig_dir
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_tencent_snapshot_extra_column_dropped(self):
        """模拟 fetch_range_multi 全部失败、腾讯快照兜底返回带"昨收"的单日数据。
        腾讯兜底只在"仅缺尾部一天"时才会被触发（见 update_one 的判定条件），
        所以先落一份"昨天"的存量切片，让 fetch_start 正好等于 target_date。"""
        _mkslice(self.tmp, "SH510050", ["2026-07-27"], cols13=False)
        target_date = "2026-07-28"
        snap = {"日期": target_date, "开盘": 1.0, "收盘": 1.0, "最高": 1.0, "最低": 1.0,
                "成交量": 100.0, "成交额": 100.0, "昨收": 0.99, "symbol": "SH510050"}
        with mock.patch.object(aeu, "fetch_range_multi", return_value=(None, None)), \
             mock.patch.object(aeu, "fetch_snapshot_tencent", return_value=snap):
            result = aeu.update_one("SH510050", target_date)
        self.assertEqual(result["status"], "ok")
        out = pd.read_parquet(Path(self.tmp) / "SH510050.parquet")
        self.assertNotIn("昨收", out.columns)
        for col in ("日期", "开盘", "收盘", "最高", "最低", "成交量", "成交额", "symbol"):
            self.assertIn(col, out.columns)


class UsMergeToSlicesSchemaTests(unittest.TestCase):
    """us/update.py _merge_to_slices：现象A 的美股部分实测是 xfinlink 源带
    entity_id/entity_name/gics_sector/ticker 这几列，917 只切片因此变成 11 列。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="us_merge_test_")
        self._orig_slices = uu.SLICES_DIR
        self._orig_manifest = uu.MANIFEST_PATH
        uu.SLICES_DIR = self.tmp
        uu.MANIFEST_PATH = str(Path(self.tmp) / "slice_manifest.json")

    def tearDown(self):
        uu.SLICES_DIR = self._orig_slices
        uu.MANIFEST_PATH = self._orig_manifest
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_xfinlink_extra_columns_dropped(self):
        data = pd.DataFrame([{
            "date": pd.Timestamp("2026-07-28"), "open": 1.0, "high": 1.0, "low": 1.0,
            "close": 1.0, "volume": 100.0, "ticker": "AAPL",
            "entity_id": "x1", "entity_name": "Apple Inc.", "gics_sector": "Technology",
        }])
        au_state = None
        uu._merge_to_slices(data, ["AAPL"], ["AAPL"], state=au_state)
        out = pd.read_parquet(Path(self.tmp) / "AAPL.parquet")
        for extra in ("entity_id", "entity_name", "gics_sector", "ticker"):
            self.assertNotIn(extra, out.columns)
        for col in ("date", "open", "high", "low", "close", "volume", "symbol"):
            self.assertIn(col, out.columns)

    def test_yfinance_multiindex_extra_columns_dropped(self):
        """yfinance 分支此前完全没有列过滤（现有代码的真实缺口），验证闸门补上了这个洞。"""
        cols = pd.MultiIndex.from_product(
            [["AAPL"], ["Open", "High", "Low", "Close", "Volume", "Dividends", "Stock Splits"]])
        idx = pd.DatetimeIndex([pd.Timestamp("2026-07-28")], name="Date")
        data = pd.DataFrame([[1.0, 1.0, 1.0, 1.0, 100.0, 0.0, 0.0]], index=idx, columns=cols)
        uu._merge_to_slices(data, ["AAPL"], ["AAPL"], state=None)
        out = pd.read_parquet(Path(self.tmp) / "AAPL.parquet")
        self.assertNotIn("dividends", out.columns)
        self.assertNotIn("stock splits", out.columns)
        for col in ("date", "open", "high", "low", "close", "volume", "symbol"):
            self.assertIn(col, out.columns)


if __name__ == "__main__":
    unittest.main()
