"""catch_up_update 写入的振幅字段。

原先该列直接写入 pct_chg（涨跌幅），两者是不同指标——涨跌幅只看收盘对昨收，
振幅看当日最高最低对昨收，除非当日恰好单边到顶否则必不相等。
"""
import sys
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import a.update as au  # noqa: E402


class AmplitudeTests(unittest.TestCase):
    def test_standard_definition(self):
        # 昨收 10，最高 11，最低 9.5 → (11-9.5)/10*100 = 15.0
        r = pd.Series({"high": 11.0, "low": 9.5, "pre_close": 10.0, "pct_chg": 2.0})
        self.assertAlmostEqual(au._amplitude(r), 15.0)

    def test_not_equal_to_pct_chg(self):
        """回归：振幅不得再等于涨跌幅。"""
        r = pd.Series({"high": 11.0, "low": 9.5, "pre_close": 10.0, "pct_chg": 2.0})
        self.assertNotAlmostEqual(au._amplitude(r), 2.0)

    def test_flat_day_is_zero(self):
        """真实无波动的一天，振幅确实是 0——0 只在这种情形下才允许出现。"""
        r = pd.Series({"high": 10.0, "low": 10.0, "pre_close": 10.0, "pct_chg": 0.0})
        self.assertAlmostEqual(au._amplitude(r), 0.0)

    def test_missing_pre_close_is_nan(self):
        for pre in (None, float("nan"), 0.0):
            r = pd.Series({"high": 11.0, "low": 9.5, "pre_close": pre, "pct_chg": 2.0})
            self.assertTrue(pd.isna(au._amplitude(r)), f"pre_close={pre} 应返回 NaN")

    def test_missing_field_is_nan(self):
        r = pd.Series({"high": 11.0, "low": 9.5})
        self.assertTrue(pd.isna(au._amplitude(r)))


if __name__ == "__main__":
    unittest.main()
