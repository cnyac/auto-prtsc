# -*- coding: utf-8 -*-
"""外盘源（akshare futures_foreign_hist）映射的承重契约。

伦敦金现货在 yfinance 与新浪美股接口上**都不存在**：`XAUUSD=X` / `XAU=X` 均 404
（"Quote not found"），新浪美股接口只认美股 ticker。所以它必须走独立的外盘源，
而不是挂在 yfinance→新浪 那条降级链上。

**这个测试真正要钉死的是三件事**：

1. 外盘标的必须**独占**取数路径，不许回落到 yfinance/新浪。外盘代码空间与美股
   ticker 空间不相交，某天新浪恰好有了同名 ticker，取回来的就是另一个品种
   （参见 test_us_sina_symbols.py 里 BZ=F → BOSS直聘 的教训）。
2. 外盘标的必须被排除出批量管道，否则只会刷 "possibly delisted" 噪声并被记成 fail。
3. GC=F 不是伦敦金的替身。它是 COMEX 期货连续合约，与 XAU 现货日收益相关仅 0.903
   （GLD 对 GC=F 也是 0.903，说明位移出在期货结算切点上，不在现货侧）；而 XAU 对
   GLD 相关 0.968、XAU/GLD 比值年化漂移 0.38% ≈ GLD 管理费率 0.40%。两者不可互替。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from us.update import _FOREIGN_HIST_SYMBOLS, _SINA_US_SYMBOLS


class TestUsForeignSymbols(unittest.TestCase):

    def test_london_gold_mapped(self):
        """伦敦金现货 → 新浪外盘 XAU。"""
        self.assertEqual(_FOREIGN_HIST_SYMBOLS.get("XAUUSD"), "XAU")

    def test_mapping_stays_minimal(self):
        """只该含已实测取数并交叉验证过的标的；新增必须先跑重叠日校准。"""
        self.assertEqual(set(_FOREIGN_HIST_SYMBOLS), {"XAUUSD"})

    def test_gold_futures_is_not_london_gold(self):
        """GC=F 是 COMEX 期货，不得被当成伦敦金现货塞进外盘映射。"""
        self.assertNotIn("GC=F", _FOREIGN_HIST_SYMBOLS)

    def test_no_overlap_with_sina_map(self):
        """一个 ticker 不能既走外盘源又走新浪美股源，否则取数路径不确定。"""
        self.assertEqual(set(_FOREIGN_HIST_SYMBOLS) & set(_SINA_US_SYMBOLS), set())

    def test_foreign_tickers_bypass_the_yfinance_chain(self):
        """_fetch_us_range 对外盘标的必须独占路由：外盘源失败就返回 None，
        绝不回落到 yfinance / 新浪去取一个同名的别的品种。"""
        import us.update as U

        called = []

        def _boom(ticker, s, e):
            called.append(ticker)
            return None

        orig_f, orig_y, orig_a = (U._fetch_us_range_foreign,
                                  U._fetch_us_range_yfinance,
                                  U._fetch_us_range_akshare)
        try:
            U._fetch_us_range_foreign = lambda t, s, e: None      # 外盘源取空
            U._fetch_us_range_yfinance = _boom
            U._fetch_us_range_akshare = _boom
            self.assertIsNone(U._fetch_us_range("XAUUSD", "2026-01-01", "2026-08-13"))
            self.assertEqual(called, [], "外盘标的不得回落到 yfinance/新浪")
        finally:
            (U._fetch_us_range_foreign, U._fetch_us_range_yfinance,
             U._fetch_us_range_akshare) = orig_f, orig_y, orig_a

    def test_ordinary_tickers_still_use_the_chain(self):
        """普通美股 ticker 不受影响，照走 yfinance → 新浪。"""
        import us.update as U

        called = []

        def _spy(ticker, s, e):
            called.append(ticker)
            return None

        orig_y, orig_a = U._fetch_us_range_yfinance, U._fetch_us_range_akshare
        try:
            U._fetch_us_range_yfinance = _spy
            U._fetch_us_range_akshare = _spy
            U._fetch_us_range("AAPL", "2026-01-01", "2026-08-13")
            self.assertEqual(called, ["AAPL", "AAPL"])
        finally:
            U._fetch_us_range_yfinance, U._fetch_us_range_akshare = orig_y, orig_a


if __name__ == "__main__":
    unittest.main()
