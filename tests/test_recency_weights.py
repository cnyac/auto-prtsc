"""近因加权的承重契约。

近因加权是可选匹配方式，整个「不影响现有匹配」的承诺压在两条性质上：

1. `recency_w=None` 时逐点乘的是标量 1.0（IEEE754 恒等运算），结果必须与
   未引入该参数时**逐位相同**——不是「近似相等」，是 bit-exact。
2. 权重归一化到 Σw = L，使加权距离与等权距离共用上界 √L，因此得分映射
   `(1 - dist/√L) * 100`、80 分候选闸门、下游基线全部无需改动。

任一条被破坏，现有匹配方式的分数就会静默漂移。这些测试就是拿来钉死它们的。
"""
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sonetto.engine import (  # noqa: E402
    _build_ma_deviation_matrix,
    _effective_n,
    _recency_weights,
    vectorized_matching,
)

LENGTHS = (5, 9, 12, 30, 60, 120)


def _fixture():
    """固定种子的价格/成交量矩阵，保证逐位比较可复现。"""
    rng = np.random.default_rng(20260731)
    prices = rng.random((60, 220)) * 50 + 10
    volume = rng.random((60, 220)) * 1e8
    return prices, volume


class NormalizationTests(unittest.TestCase):
    def test_sum_equals_L(self):
        """Σw = L —— 分数尺度不变的唯一支点，改半衰期公式时必须保留。"""
        for L in LENGTHS:
            with self.subTest(L=L):
                self.assertAlmostEqual(_recency_weights(L).sum(), L, places=9)

    def test_upper_bound_is_sqrt_L(self):
        """最坏情形（归一化序列全 0 对全 1）加权距离仍恰为 √L，故得分下界守在 0。"""
        for L in LENGTHS:
            with self.subTest(L=L):
                w = _recency_weights(L)
                worst = np.sqrt(np.sum(w * (np.ones(L) - np.zeros(L)) ** 2))
                self.assertAlmostEqual(worst, np.sqrt(L), places=9)


class DirectionTests(unittest.TestCase):
    def test_weights_increase_toward_present(self):
        """方向护栏：末端（今天）权重最大。

        权重数组一旦被写反，就会变成「厚古薄今」——分数看着正常，
        含义完全颠倒，且不会有任何报错。
        """
        for L in LENGTHS:
            with self.subTest(L=L):
                w = _recency_weights(L)
                self.assertTrue(np.all(np.diff(w) > 0))
                self.assertEqual(int(np.argmax(w)), L - 1)

    def test_halflife_ratio_gives_expected_spread(self):
        """半衰期 = L/2 → 末端/首端约 4:1（老板拍板的默认强度）。"""
        w = _recency_weights(60, halflife_ratio=0.5)
        self.assertAlmostEqual(w[-1] / w[0], 4.0, delta=0.25)

    def test_effective_n_stays_high(self):
        """有效样本数须保住 ~87%。压太狠等于偷偷缩短窗口，匹配数会暴增、区分度崩。"""
        for L in (9, 30, 60):
            with self.subTest(L=L):
                self.assertGreater(_effective_n(_recency_weights(L)) / L, 0.85)


class BitIdentityTests(unittest.TestCase):
    """核心回归：关闭近因加权时，结果必须与改动前逐位相同。

    等权（Σ=L 的全 1 向量）与「不传权重」在数学上等价，故两者必须
    bit-exact 相同；任何一方走了不同的数值路径都会在这里暴露。
    """

    def _cases(self, prices, volume, L):
        ma = _build_ma_deviation_matrix(prices)
        return [
            ("纯价格", {}),
            ("成交量加权", dict(volume_matrix=volume, target_volume=volume[3, -L:],
                                vol_weight=0.30)),
            ("均线加权", dict(ma_dev_matrix=ma, target_ma=ma[3, -L:, :], ma_weight=0.20)),
            ("量+均线", dict(volume_matrix=volume, target_volume=volume[3, -L:],
                             ma_dev_matrix=ma, target_ma=ma[3, -L:, :],
                             vol_weight=0.25, ma_weight=0.15)),
        ]

    def test_none_is_bit_identical_to_uniform(self):
        prices, volume = _fixture()
        for L in (9, 30, 60):
            target = prices[3, -L:]
            for label, kw in self._cases(prices, volume, L):
                with self.subTest(L=L, channel=label):
                    off = vectorized_matching(prices, target, recency_w=None, **kw)
                    uniform = vectorized_matching(prices, target,
                                                  recency_w=np.ones(L), **kw)
                    self.assertTrue(
                        np.array_equal(off, uniform),
                        f"{label} L={L} 出现漂移，最大偏差 {np.abs(off - uniform).max():.3e}")

    def test_weighting_actually_changes_results(self):
        """反向哨兵：加权必须真的改变结果。

        否则上面的逐位相同测试可能是因为权重根本没接进距离计算——
        那样两条测试会同时「通过」，却什么都没保住。
        """
        prices, volume = _fixture()
        for L in (9, 30, 60):
            target = prices[3, -L:]
            for label, kw in self._cases(prices, volume, L):
                with self.subTest(L=L, channel=label):
                    off = vectorized_matching(prices, target, recency_w=None, **kw)
                    on = vectorized_matching(prices, target,
                                             recency_w=_recency_weights(L), **kw)
                    self.assertFalse(np.array_equal(off, on))

    def test_weighted_scores_stay_in_range(self):
        """加权后得分仍须落在 [0, 100]，即 √L 上界没有被突破。"""
        prices, volume = _fixture()
        for L in (9, 30, 60):
            target = prices[3, -L:]
            for label, kw in self._cases(prices, volume, L):
                with self.subTest(L=L, channel=label):
                    s = vectorized_matching(prices, target,
                                            recency_w=_recency_weights(L), **kw)
                    self.assertGreaterEqual(s.min(), 0.0)
                    self.assertLessEqual(s.max(), 100.0)


if __name__ == "__main__":
    unittest.main()
