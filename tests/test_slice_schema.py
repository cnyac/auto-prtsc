"""slice_schema.py 的单元测试：schema 校验（多余列丢弃/必需列缺失拒绝/合法数据不受影响）
+ 断档护栏（尾部断层拦截/历史中间缺口回填放行/批量占比区分停牌与系统性故障）。

纯本地对象测试，不读写任何 quant_data 下的真实文件，不调用任何网络/API。
"""
import sys
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from slice_schema import SCHEMAS, check_continuity, evaluate_gap_batch, validate_schema  # noqa: E402


class ValidateSchemaTests(unittest.TestCase):
    def test_drops_unknown_extra_column_etf_real_scenario(self):
        """真实场景：a/etf_fetchers.py 腾讯快照兜底会带一个"昨收"字段（现象A 的 ETF 部分）。"""
        df = pd.DataFrame([{
            "日期": "2026-07-28", "开盘": 1.0, "收盘": 1.0, "最高": 1.0, "最低": 1.0,
            "成交量": 100.0, "成交额": 100.0, "symbol": "SH510050", "昨收": 0.99,
        }])
        out = validate_schema(df, "a_index_etf", symbol="SH510050", source="Tencent")
        self.assertIsNotNone(out)
        self.assertNotIn("昨收", out.columns)
        for col in SCHEMAS["a_index_etf"]["required"]:
            self.assertIn(col, out.columns)

    def test_drops_unknown_extra_columns_us_xfinlink_real_scenario(self):
        """真实场景：xfinlink 源带 entity_id/entity_name/gics_sector/ticker（现象A 的美股部分，
        917 只切片多出的正是这几列）。"""
        df = pd.DataFrame([{
            "date": pd.Timestamp("2026-07-28"), "open": 1, "high": 1, "low": 1,
            "close": 1, "volume": 100, "symbol": "AAPL",
            "entity_id": "x1", "entity_name": "Apple", "gics_sector": "Tech", "ticker": "AAPL",
        }])
        out = validate_schema(df, "us_stock", symbol="AAPL", source="xfinlink")
        self.assertIsNotNone(out)
        for extra in ("entity_id", "entity_name", "gics_sector", "ticker"):
            self.assertNotIn(extra, out.columns)
        for col in SCHEMAS["us_stock"]["required"]:
            self.assertIn(col, out.columns)

    def test_rejects_missing_required_column(self):
        df = pd.DataFrame([{
            "日期": "2026-07-28", "开盘": 1.0, "收盘": 1.0, "最高": 1.0,
            # 缺"最低"这个必需列
            "成交量": 100.0, "成交额": 100.0, "symbol": "000001",
        }])
        out = validate_schema(df, "a_stock", symbol="000001", source="test")
        self.assertIsNone(out)

    def test_valid_8col_a_stock_data_unaffected(self):
        """现有多条合法写盘路径（快照写入器/update_single_stock/quarterly 区间拉取）本就只
        产出核心 8 列，不应被拒绝，也不应被改动。"""
        df = pd.DataFrame([{
            "日期": "2026-07-28", "开盘": 1.0, "收盘": 1.0, "最高": 1.0, "最低": 1.0,
            "成交量": 100.0, "成交额": 100.0, "symbol": "000001",
        }])
        out = validate_schema(df.copy(), "a_stock", symbol="000001", source="test")
        self.assertIsNotNone(out)
        pd.testing.assert_frame_equal(out.reset_index(drop=True), df.reset_index(drop=True))

    def test_valid_13col_a_stock_data_unaffected(self):
        """catch_up_update 按日批量写入产出的完整 13 列不应被丢任何列。"""
        df = pd.DataFrame([{
            "日期": "2026-07-28", "股票代码": "000001", "开盘": 1.0, "收盘": 1.0,
            "最高": 1.0, "最低": 1.0, "成交量": 100.0, "成交额": 100.0,
            "振幅": 0.1, "涨跌幅": 0.1, "涨跌额": 0.01, "换手率": 0.5, "symbol": "000001",
        }])
        out = validate_schema(df.copy(), "a_stock", symbol="000001", source="test")
        self.assertIsNotNone(out)
        self.assertEqual(set(out.columns), set(df.columns))

    def test_none_and_empty_passthrough(self):
        self.assertIsNone(validate_schema(None, "a_stock"))
        empty = pd.DataFrame()
        result = validate_schema(empty, "a_stock")
        self.assertTrue(result.empty)


class ContinuityGuardTests(unittest.TestCase):
    def test_tail_gap_blocked(self):
        """尾部追加出现真实断层（跨越 23 个交易日，对应现象B的窗口）必须被拦截。"""
        existing_last = pd.Timestamp("2026-05-13")
        new_first = pd.Timestamp("2026-06-16")
        self.assertFalse(check_continuity(existing_last, new_first, "XSHG"))

    def test_backfill_midhistory_gap_allowed(self):
        """新数据首日 <= 库内末日 = 回填历史中间缺口，必须放行（接下来要补 05-14~06-15
        这 23 天正是靠这条规则）。"""
        existing_last = pd.Timestamp("2026-06-15")
        new_first = pd.Timestamp("2026-05-14")
        self.assertTrue(check_continuity(existing_last, new_first, "XSHG"))

    def test_normal_next_trading_day_allowed(self):
        existing_last = pd.Timestamp("2026-07-21")
        new_first = pd.Timestamp("2026-07-22")
        self.assertTrue(check_continuity(existing_last, new_first, "XSHG"))

    def test_isolated_suspension_not_flagged_as_systemic(self):
        """批次里 2%（40/2000）标的续接处出现缺口——判定为个别停牌恢复，不拒绝。"""
        candidates = {}
        for i in range(2000):
            key = f"S{i:04d}"
            if i < 40:
                candidates[key] = (pd.Timestamp("2026-05-13"), pd.Timestamp("2026-06-16"))
            else:
                candidates[key] = (pd.Timestamp("2026-07-21"), pd.Timestamp("2026-07-22"))
        gapped, is_systemic = evaluate_gap_batch(candidates, market="XSHG")
        self.assertEqual(len(gapped), 40)
        self.assertFalse(is_systemic)

    def test_mass_failure_flagged_as_systemic(self):
        """批次里 40%（800/2000）标的同时出现完全相同的缺口——比例接近现象B真实事故
        (~36.6%)，必须判定为系统性故障并整体拒绝。"""
        candidates = {}
        for i in range(2000):
            key = f"S{i:04d}"
            if i < 800:
                candidates[key] = (pd.Timestamp("2026-05-13"), pd.Timestamp("2026-06-16"))
            else:
                candidates[key] = (pd.Timestamp("2026-07-21"), pd.Timestamp("2026-07-22"))
        gapped, is_systemic = evaluate_gap_batch(candidates, market="XSHG")
        self.assertEqual(len(gapped), 800)
        self.assertTrue(is_systemic)

    def test_empty_candidates_not_systemic(self):
        gapped, is_systemic = evaluate_gap_batch({}, market="XSHG")
        self.assertEqual(gapped, set())
        self.assertFalse(is_systemic)


if __name__ == "__main__":
    unittest.main()
