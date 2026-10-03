import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sonetto.fallback_fetchers import (
    classify_kind,
    to_baostock_code,
    to_tushare_code,
)
from sonetto.longbridge_fetchers import LongbridgeError


class CodeMappingTests(unittest.TestCase):
    def test_tushare_stock_codes(self):
        self.assertEqual(to_tushare_code("000001"), "000001.SZ")
        self.assertEqual(to_tushare_code("600000"), "600000.SH")
        self.assertEqual(to_tushare_code("300750"), "300750.SZ")
        self.assertEqual(to_tushare_code("830799"), "830799.BJ")

    def test_tushare_index_and_etf_codes(self):
        self.assertEqual(to_tushare_code("sh000001"), "000001.SH")
        self.assertEqual(to_tushare_code("sz399006"), "399006.SZ")
        self.assertEqual(to_tushare_code("980018.CNI"), "980018.CNI")
        self.assertEqual(to_tushare_code("sh510050"), "510050.SH")

    def test_baostock_codes(self):
        self.assertEqual(to_baostock_code("000001"), "sz.000001")
        self.assertEqual(to_baostock_code("600000"), "sh.600000")
        self.assertEqual(to_baostock_code("sh000001"), "sh.000001")
        with self.assertRaises(LongbridgeError):
            to_baostock_code("830799")  # 北交所
        with self.assertRaises(LongbridgeError):
            to_baostock_code("980018.CNI")  # 国证指数

    def test_classify_kind(self):
        self.assertEqual(classify_kind("000001", False), "stock")
        self.assertEqual(classify_kind("sh000001", True), "index")
        self.assertEqual(classify_kind("sz399006", True), "index")
        self.assertEqual(classify_kind("980018.CNI", True), "index")
        self.assertEqual(classify_kind("sh510050", True), "etf")
        self.assertEqual(classify_kind("sz159915", True), "etf")


if __name__ == "__main__":
    unittest.main()
