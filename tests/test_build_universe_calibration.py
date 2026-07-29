"""a/build_universe.py::IroncladAShareCrawler._fetch_and_save 的口径校准护栏集成测试。

背景：build_universe.py 是 quant_data/slices/ 的一条全量/增量写入路径（DATA_SCRIPTS["A"]，
launcher "扩展"按钮 + CLI --mode build/update），曾经对 akshare 使用 adjust="qfq"（前复权），
与库内既有的不复权口径（Tushare pro.daily 基准）不一致。本测试验证：
  1) 修复后 fetch_single_with_retry 产出的不复权数据能正常写入。
  2) 新加的 check_price_calibration 护栏能拦截"口径不一致"的数据（模拟前复权污染）。
  3) 真实除权造成的合法价格跳变不会被误拦。

全部使用 tempfile 沙箱目录 + mock，绝不调用真实 akshare/网络，绝不触碰真实 quant_data/。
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

from a.build_universe import IroncladAShareCrawler  # noqa: E402


def _mk_slice(slices_dir, symbol, rows):
    df = pd.DataFrame(rows)
    df.to_parquet(Path(slices_dir) / f"{symbol}.parquet", engine="pyarrow")


class FetchAndSaveCalibrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="build_universe_test_")
        self.crawler = IroncladAShareCrawler(base_dir=self.tmp)
        # 避免测试触碰真实的 F:\data back up（构造函数里已 makedirs 过一次，这里
        # 只是让"损坏切片备份"这类后续调用改写到沙箱内，不依赖 F 盘常在）
        self.crawler.backup_dir = str(Path(self.tmp) / "backup")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_consistent_unadjusted_data_written_normally(self):
        """修复后的 adjust="" 数据与库内口径一致，重叠日（含 latest_date 传入）应正常合并写入。"""
        _mk_slice(self.crawler.slices_dir, "000001", [
            {"日期": "2026-07-20", "开盘": 10.0, "收盘": 10.0, "最高": 10.0, "最低": 10.0,
             "成交量": 100.0, "成交额": 1000.0, "symbol": "000001"},
        ])
        # 模拟 incremental_update 的调用方式：start_date=库内 latest（含），与 existing 天然重叠 1 天
        new_df = pd.DataFrame([
            {"日期": "2026-07-20", "开盘": 10.0, "收盘": 10.0, "最高": 10.0, "最低": 10.0,
             "成交量": 100.0, "成交额": 1000.0},
            {"日期": "2026-07-21", "开盘": 10.1, "收盘": 10.3, "最高": 10.4, "最低": 10.0,
             "成交量": 120.0, "成交额": 1200.0},
        ])
        with mock.patch.object(self.crawler, "fetch_single_with_retry", return_value=new_df):
            ok = self.crawler._fetch_and_save("000001", "20260720", "20260721")
        self.assertTrue(ok)
        out = pd.read_parquet(Path(self.crawler.slices_dir) / "000001.parquet")
        self.assertEqual(len(out), 2)
        self.assertIn(pd.Timestamp("2026-07-21"), set(pd.to_datetime(out["日期"])))

    def test_qfq_contaminated_data_rejected(self):
        """模拟修复前的 bug 复发：新拉取的数据是前复权口径（重叠日价格被系统性缩放），
        必须被口径校准护栏拦截，且原切片必须保持不变（不能被污染）。"""
        _mk_slice(self.crawler.slices_dir, "000001", [
            {"日期": "2026-07-20", "开盘": 10.0, "收盘": 10.0, "最高": 10.0, "最低": 10.0,
             "成交量": 100.0, "成交额": 1000.0, "symbol": "000001"},
        ])
        # 重叠日 2026-07-20 的收盘价被"前复权"缩放为 6.7（对应实测 688012 的 qfq/raw 量级）
        contaminated_df = pd.DataFrame([
            {"日期": "2026-07-20", "开盘": 6.7, "收盘": 6.7, "最高": 6.7, "最低": 6.7,
             "成交量": 100.0, "成交额": 1000.0},
            {"日期": "2026-07-21", "开盘": 6.77, "收盘": 6.90, "最高": 6.97, "最低": 6.70,
             "成交量": 120.0, "成交额": 1200.0},
        ])
        with mock.patch.object(self.crawler, "fetch_single_with_retry", return_value=contaminated_df):
            ok = self.crawler._fetch_and_save("000001", "20260720", "20260721")
        self.assertFalse(ok, "口径不一致（模拟前复权污染）必须被拒绝写入")
        out = pd.read_parquet(Path(self.crawler.slices_dir) / "000001.parquet")
        self.assertEqual(len(out), 1, "原切片不应被污染数据覆盖")
        self.assertEqual(out.iloc[0]["收盘"], 10.0)

    def test_real_exdiv_jump_not_blocked(self):
        """真实除权：假设 2026-07-20 到 2026-07-21 之间发生真实送股/除权，相邻交易日
        之间价格大幅跳变（40 -> 20）——这是合法波动，不应被口径校准护栏误伤，因为
        护栏只比对"重叠日期本身"，重叠日 2026-07-20 两次查询的收盘价完全一致。"""
        _mk_slice(self.crawler.slices_dir, "000002", [
            {"日期": "2026-07-20", "开盘": 40.0, "收盘": 40.0, "最高": 40.0, "最低": 40.0,
             "成交量": 100.0, "成交额": 4000.0, "symbol": "000002"},
        ])
        new_df = pd.DataFrame([
            {"日期": "2026-07-20", "开盘": 40.0, "收盘": 40.0, "最高": 40.0, "最低": 40.0,
             "成交量": 100.0, "成交额": 4000.0},
            {"日期": "2026-07-21", "开盘": 20.0, "收盘": 20.0, "最高": 20.0, "最低": 20.0,
             "成交量": 200.0, "成交额": 4000.0},  # 除权日：价格腰斩，成交量翻倍，完全合法
        ])
        with mock.patch.object(self.crawler, "fetch_single_with_retry", return_value=new_df):
            ok = self.crawler._fetch_and_save("000002", "20260720", "20260721")
        self.assertTrue(ok, "真实除权造成的相邻日跳变不应被口径校准护栏误拦")
        out = pd.read_parquet(Path(self.crawler.slices_dir) / "000002.parquet")
        self.assertEqual(len(out), 2)

    def test_brand_new_symbol_no_existing_no_gate(self):
        """全新标的（库内无切片）没有重叠基准，护栏不适用，应正常写入。"""
        new_df = pd.DataFrame([
            {"日期": "2026-07-21", "开盘": 5.0, "收盘": 5.1, "最高": 5.2, "最低": 4.9,
             "成交量": 100.0, "成交额": 500.0},
        ])
        with mock.patch.object(self.crawler, "fetch_single_with_retry", return_value=new_df):
            ok = self.crawler._fetch_and_save("000003", "20260721", "20260721")
        self.assertTrue(ok)
        out = pd.read_parquet(Path(self.crawler.slices_dir) / "000003.parquet")
        self.assertEqual(len(out), 1)


if __name__ == "__main__":
    unittest.main()
