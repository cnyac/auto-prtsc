# -*- coding: utf-8 -*-
"""分块匹配的承重契约。

`sliding_window_view` 本身是零拷贝视图，但归一化那一步会把它物化成
(标的数 × 窗口数 × L) float64。美股池上 L=40 就是 1.13 GiB
（917×4139×40×8），原写法 `np.sum(rw * (norm_w - norm_t)**2, axis=2)`
还会连开 4 份临时数组；开均线偏离率再来 5 轮。2026-08-14 用户实测报
"Unable to allocate 1.13 GiB for an array with shape (917, 4139, 40)"。

各标的之间完全独立（归一化与求和都只在 axis=2 上做），所以按标的分块
**必须逐位不改变分数** —— 这是这个测试的全部意义：一旦分块把数值搅了，
80 分候选闸门、`(1-dist/√L)*100` 的得分映射、历史报告的可比性全部失效。
"""
import os
import sys
import unittest

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sonetto import engine
from sonetto.engine import vectorized_matching, _build_ma_deviation_matrix, _chunk_size


def _reference(prices_matrix, target_pattern, volume_matrix=None, target_volume=None,
               ma_dev_matrix=None, target_ma=None, vol_weight=0.0, ma_weight=0.0,
               recency_w=None):
    """分块之前的原实现，逐字保留作为数值基准。改分块逻辑时不要动它。"""
    L = len(target_pattern)
    rw = 1.0 if recency_w is None else np.asarray(recency_w, dtype=float)
    t_min, t_max = np.min(target_pattern), np.max(target_pattern)
    norm_t = (target_pattern - t_min) / (t_max - t_min + 1e-9)
    windows = sliding_window_view(prices_matrix, window_shape=L, axis=1)
    w_min = np.min(windows, axis=2, keepdims=True)
    w_max = np.max(windows, axis=2, keepdims=True)
    norm_w = (windows - w_min) / (w_max - w_min + 1e-9)
    dist_price = np.sqrt(np.sum(rw * (norm_w - norm_t) ** 2, axis=2))

    dist_vol = np.zeros_like(dist_price)
    if volume_matrix is not None and target_volume is not None:
        vol_windows = sliding_window_view(volume_matrix, window_shape=L, axis=1)
        log_vol_w = np.log1p(vol_windows)
        lv_min = np.min(log_vol_w, axis=2, keepdims=True)
        lv_max = np.max(log_vol_w, axis=2, keepdims=True)
        norm_vol_w = (log_vol_w - lv_min) / (lv_max - lv_min + 1e-9)
        log_vol_t = np.log1p(target_volume)
        norm_vol_t = (log_vol_t - log_vol_t.min()) / (log_vol_t.max() - log_vol_t.min() + 1e-9)
        dist_vol = np.sqrt(np.sum(rw * (norm_vol_w - norm_vol_t) ** 2, axis=2))

    dist_ma = np.zeros_like(dist_price)
    if ma_dev_matrix is not None and target_ma is not None:
        lst = []
        for k in range(5):
            ma_wins_k = sliding_window_view(ma_dev_matrix[:, :, k], window_shape=L, axis=1)
            mn = np.min(ma_wins_k, axis=2, keepdims=True)
            mx = np.max(ma_wins_k, axis=2, keepdims=True)
            norm_w_k = (ma_wins_k - mn) / (mx - mn + 1e-9)
            t_k = target_ma[:, k]
            norm_t_k = (t_k - t_k.min()) / (t_k.max() - t_k.min() + 1e-9)
            lst.append(np.sqrt(np.sum(rw * (norm_w_k - norm_t_k) ** 2, axis=2)))
        dist_ma = np.mean(lst, axis=0)

    w_p = 1.0 - vol_weight - ma_weight
    dist = np.sqrt(w_p * dist_price ** 2 + vol_weight * dist_vol ** 2 + ma_weight * dist_ma ** 2)
    return np.clip((1 - dist / np.sqrt(L)) * 100, 0, 100)


def _recency_weights(L, halflife_ratio=0.5):
    hl = L * halflife_ratio
    w = np.exp(np.log(2) * (np.arange(L) - (L - 1)) / hl)
    return w / w.sum() * L


class TestMatchChunking(unittest.TestCase):

    def _cases(self, pm, vm, mad, tp, tv, tma, rw):
        return [
            ('纯价格', {}),
            ('成交额', dict(volume_matrix=vm, target_volume=tv, vol_weight=0.3)),
            ('均线', dict(ma_dev_matrix=mad, target_ma=tma, ma_weight=0.2)),
            ('量+均线', dict(volume_matrix=vm, target_volume=tv, ma_dev_matrix=mad,
                           target_ma=tma, vol_weight=0.25, ma_weight=0.15)),
            ('近因', dict(recency_w=rw)),
            ('全开+近因', dict(volume_matrix=vm, target_volume=tv, ma_dev_matrix=mad,
                            target_ma=tma, vol_weight=0.25, ma_weight=0.15, recency_w=rw)),
        ]

    def test_chunked_is_bit_identical(self):
        """分块结果必须与原实现逐位相同 —— 不是"近似"，是 array_equal。"""
        rng = np.random.default_rng(20260814)
        for n_stocks, n_days, L in [(60, 300, 20), (137, 512, 40), (33, 180, 9)]:
            pm = rng.random((n_stocks, n_days)) * 100 + 10
            vm = rng.random((n_stocks, n_days)) * 1e7
            mad = _build_ma_deviation_matrix(pm)
            tp, tv, tma = pm[0, -L:].copy(), vm[0, -L:].copy(), mad[0, -L:, :].copy()
            rw = _recency_weights(L)
            for name, kw in self._cases(pm, vm, mad, tp, tv, tma, rw):
                with self.subTest(shape=(n_stocks, n_days), L=L, channel=name):
                    self.assertTrue(
                        np.array_equal(_reference(pm, tp, **kw),
                                       vectorized_matching(pm, tp, **kw)),
                        f"{name} 分块后数值变了")

    def test_chunk_boundary_does_not_align_with_stock_count(self):
        """块大小刻意取到不能整除标的数，确保尾块（短块）也走对。"""
        rng = np.random.default_rng(7)
        pm = rng.random((97, 240)) * 50 + 5
        tp = pm[3, -16:].copy()
        orig = engine._MATCH_CHUNK_BYTES
        try:
            for per_stock_blocks in (1, 7, 10, 96, 97, 500):
                engine._MATCH_CHUNK_BYTES = per_stock_blocks * (240 - 16 + 1) * 16 * 8
                with self.subTest(chunk=per_stock_blocks):
                    self.assertTrue(np.array_equal(_reference(pm, tp),
                                                   vectorized_matching(pm, tp)))
        finally:
            engine._MATCH_CHUNK_BYTES = orig

    def test_chunk_size_never_zero(self):
        """窗口再大也至少切 1 只，否则 range(0, n, 0) 直接 ValueError。"""
        self.assertGreaterEqual(_chunk_size(n_windows=10 ** 6, L=150), 1)
        self.assertGreaterEqual(_chunk_size(n_windows=1, L=1), 1)

    def test_peak_memory_stays_bounded(self):
        """美股池量级下峰值内存必须远低于全量物化的 1.13 GiB。"""
        import tracemalloc
        rng = np.random.default_rng(3)
        n_stocks, n_days, L = 917, 4178, 40
        pm = rng.random((n_stocks, n_days)) * 100 + 10
        tp = pm[0, -L:].copy()
        full_bytes = n_stocks * (n_days - L + 1) * L * 8
        tracemalloc.start()
        vectorized_matching(pm, tp)
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        self.assertLess(peak, full_bytes / 2,
                        f"峰值 {peak/1024**2:.0f} MB 未显著低于全量物化 "
                        f"{full_bytes/1024**3:.2f} GiB")


if __name__ == "__main__":
    unittest.main()
