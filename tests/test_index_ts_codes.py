# -*- coding: utf-8 -*-
"""指数 ts_code 多命名空间兜底的承重契约。

Tushare 的指数按 market 裂成多个命名空间，切片文件名是历史遗留的单一形式，
对不上就静默停更（查恒返回空 → 每次记 fail 但没人看）。已知两处裂口：

1. 国证：一部分只在 `.CNI` 下有行情，另一部分只在 `.SZ` 下，国证官网两批都认。
   切片名统一 `.CNI`（通达信只认这个形式，改名会让 TDX 管道取不到数）。
   **删掉这条兜底 = 6 只指数静默停更**（2026-07-01 起冻结整整一个月才被发现）。

2. 中证：`sh`/`sz` 前缀的切片里混着一批真身在 `.CSI` 的中证指数。
   **删掉这条兜底 = 31 只指数静默停更**（sh0008xx 14 只 + sh930xxx 16 只冻结在
   2024-01-08，sz931800 冻结在 2022-07-08，直到 2026-08-13 才发现）。

两条兜底都只能加在取数侧，不能靠改文件名解决。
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

    def test_sh_sz_falls_back_to_csi(self):
        """sh/sz 必须先试交易所后缀，再试 .CSI —— 顺序不能反（绝大多数就是交易所那只）。

        兜底覆盖真身在 CSI 的那批中证指数（下面三只是实测冻结样本）。
        """
        self.assertEqual(_index_ts_codes("sh000001"), ["000001.SH", "000001.CSI"])
        self.assertEqual(_index_ts_codes("sz399006"), ["399006.SZ", "399006.CSI"])
        self.assertEqual(_index_ts_codes("sh000801"), ["000801.SH", "000801.CSI"])
        self.assertEqual(_index_ts_codes("sh930651"), ["930651.SH", "930651.CSI"])
        self.assertEqual(_index_ts_codes("sz931800"), ["931800.SZ", "931800.CSI"])

    def test_unknown_shape_passes_through(self):
        self.assertEqual(_index_ts_codes("930723.SH"), ["930723.SH"])

    def test_cni_suffix_is_case_insensitive(self):
        self.assertEqual(_index_ts_codes("980017.cni"), ["980017.cni", "980017.SZ"])


if __name__ == "__main__":
    unittest.main()
