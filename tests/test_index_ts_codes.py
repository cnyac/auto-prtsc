# -*- coding: utf-8 -*-
"""国证指数 ts_code 双命名空间兜底的承重契约。

背景：国证指数在 Tushare 裂成两个命名空间——一部分只在 `.CNI` 下有行情，
另一部分只在 `.SZ` 下有，而国证官网两批都认。切片文件名统一用 `.CNI`
（通达信只认这个形式，改名会让 TDX 管道取不到数），所以只能在取数侧对
`.CNI` 追加 `.SZ` 兜底。

**删掉这条兜底 = 6 只指数静默停更**（2026-07-01 起冻结整整一个月才被发现）。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from a.update import _index_ts_codes


class TestIndexTsCodes(unittest.TestCase):

    def test_cni_falls_back_to_sz(self):
        """.CNI 必须先试自己，再试 .SZ —— 顺序不能反（多数国证指数 .CNI 就是对的）。"""
        self.assertEqual(_index_ts_codes("980017.CNI"), ["980017.CNI", "980017.SZ"])
        self.assertEqual(_index_ts_codes("980029.CNI"), ["980029.CNI", "980029.SZ"])

    def test_sh_sz_prefixed_are_unchanged_and_single(self):
        """沪深指数只有一种 ts_code，不得多发一次无谓请求。"""
        self.assertEqual(_index_ts_codes("sh000001"), ["000001.SH"])
        self.assertEqual(_index_ts_codes("sz399006"), ["399006.SZ"])

    def test_unknown_shape_passes_through(self):
        self.assertEqual(_index_ts_codes("930723.SH"), ["930723.SH"])

    def test_cni_suffix_is_case_insensitive(self):
        self.assertEqual(_index_ts_codes("980017.cni"), ["980017.cni", "980017.SZ"])


if __name__ == "__main__":
    unittest.main()
