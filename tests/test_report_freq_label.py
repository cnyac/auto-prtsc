# -*- coding: utf-8 -*-
"""报告文件名频率后缀的承重契约。

核心风险：Sonetto 报告管理器靠正则解析文件名，解析失败的报告不会被收录。
这里把「加后缀」与「仍被 Sonetto 认得」两件事一起钉死。
"""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sonetto.engine import build_report_filename

# 与 report-manager/main.js:63 的 OLD_REPORT_PATTERN 逐字一致。
# 改这里之前先去改 main.js，反之亦然。
SONETTO_PATTERN = re.compile(r"^(\d{8})_([^_]+)_(.+)\.html$")


class TestReportFilenameFrequency(unittest.TestCase):

    def test_daily_filename_is_byte_identical_to_before(self):
        """日线刻意不加后缀：历史报告与新报告的命名必须逐字相同。"""
        self.assertEqual(
            build_report_filename("20260803", "000001", "平安银行", "D"),
            "20260803_000001_平安银行.html",
        )
        # frequency 未传（旧调用方）也走同一条路径
        self.assertEqual(
            build_report_filename("20260803", "000001", "平安银行"),
            "20260803_000001_平安银行.html",
        )

    def test_weekly_and_w2d_share_the_same_suffix(self):
        """用户决策：文件名只区分"看的是哪种K线"，W 与 W2D 都标周线。
        池子用日线还是周线属于方法细节，由报告内的 mode badge 承载。"""
        expected = "20260803_000001_平安银行_周线.html"
        self.assertEqual(build_report_filename("20260803", "000001", "平安银行", "W"), expected)
        self.assertEqual(build_report_filename("20260803", "000001", "平安银行", "W2D"), expected)

    def test_3d2d_gets_its_own_suffix(self):
        """3日K→日K 标 "3日线"，与周线区分开。"""
        self.assertEqual(
            build_report_filename("20260803", "000001", "平安银行", "3D2D"),
            "20260803_000001_平安银行_3日线.html",
        )

    def test_all_frequencies_stay_parseable_by_sonetto(self):
        """加后缀后 Sonetto 仍须能解析出正确的日期与代码。"""
        for freq in (None, "D", "W", "W2D", "3D2D", "M", "M2D"):
            with self.subTest(frequency=freq):
                name = build_report_filename("20260803", "000001", "平安银行", freq)
                m = SONETTO_PATTERN.match(name)
                self.assertIsNotNone(m, f"Sonetto 无法解析：{name}")
                self.assertEqual(m.group(1), "20260803")
                self.assertEqual(m.group(2), "000001")

    def test_index_code_with_dot_stays_parseable(self):
        """国证指数 ts_code 形如 980018.CNI，含点不含下划线，仍须可解析。"""
        name = build_report_filename("20260803", "980018.CNI", "国证2000", "W")
        m = SONETTO_PATTERN.match(name)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(2), "980018.CNI")
        self.assertEqual(m.group(3), "国证2000_周线")


if __name__ == "__main__":
    unittest.main()
