# -*- coding: utf-8 -*-
"""美股 `^` 指数 → 新浪代码映射的承重契约。

新浪不认 yfinance 的 `^GSPC` 写法（`ak.stock_us_daily(symbol="^GSPC")` 直接
IndexError）。不映射的话 akshare 兜底对这批标的恒等于不存在，等于只剩 yfinance
单源——一抖就 503 阻断匹配（2026-08-12 用户跑 ^GSPC 撞的就是这个）。

**这个测试真正要钉死的是「不该映射什么」**：BZ=F 在新浪确实能查到 `BZ`，但那是
BOSS直聘（2021-06-11 上市，$16），不是布伦特原油（2007 年起，$89）。凭代码形似
加映射 = 把中概股行情写进原油切片。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from us.update import _SINA_US_SYMBOLS, _to_sina_symbol


class TestSinaUsSymbols(unittest.TestCase):

    def test_verified_index_mappings(self):
        """三只已实测可取数的指数。"""
        self.assertEqual(_to_sina_symbol("^GSPC"), ".INX")
        self.assertEqual(_to_sina_symbol("^DJI"), ".DJI")
        self.assertEqual(_to_sina_symbol("^IXIC"), ".IXIC")

    def test_brent_must_not_map_to_sina_bz(self):
        """BZ=F 绝不可映射 —— 新浪的 BZ 是 BOSS直聘，不是布伦特原油。"""
        self.assertNotIn("BZ=F", _SINA_US_SYMBOLS)
        self.assertEqual(_to_sina_symbol("BZ=F"), "BZ=F")

    def test_sourceless_tickers_stay_unmapped(self):
        """新浪实测无源的，保持原样走 yfinance 单源，不许瞎猜代码。"""
        for tk in ("^RUT", "^VIX", "^TNX", "GC=F"):
            self.assertNotIn(tk, _SINA_US_SYMBOLS)
            self.assertEqual(_to_sina_symbol(tk), tk)

    def test_ordinary_tickers_pass_through(self):
        self.assertEqual(_to_sina_symbol("AAPL"), "AAPL")
        self.assertEqual(_to_sina_symbol("BRK-B"), "BRK-B")

    def test_mapping_stays_minimal(self):
        """映射表只该含已核实的三只；新增必须先实测取数并核对量纲/价位。"""
        self.assertEqual(set(_SINA_US_SYMBOLS), {"^GSPC", "^DJI", "^IXIC"})


if __name__ == "__main__":
    unittest.main()
