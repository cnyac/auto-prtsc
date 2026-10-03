"""DetailStore 契约：取出的每只标的必须与旧的 groupby→dict 实现逐位相同。

旧实现抄在下面作为基准，改 DetailStore 时不要动它。
"""
import numpy as np
import pandas as pd

from sonetto.engine import DetailStore


def _old_load(df):
    result = {}
    for code, grp in df.groupby('code'):
        grp = grp.set_index('date').sort_index()
        grp.index = pd.to_datetime(grp.index)
        cols = [c for c in ['open', 'close', 'high', 'low', 'volume', 'amount'] if c in grp.columns]
        result[code] = grp[cols].ffill().fillna(0)
    return result


def _frame():
    # 乱序、跨标的交错、带 NaN（含首行 NaN → fillna(0)，中段 NaN → 只能用本标的前值 ffill）
    return pd.DataFrame({
        'date': ['2024-01-03', '2024-01-02', '2024-01-02', '2024-01-04', '2024-01-03', '2024-01-05'],
        'code': ['B', 'A', 'B', 'A', 'A', 'B'],
        'close': [2.0, np.nan, 1.0, 3.0, np.nan, np.nan],
        'open': [2.1, 1.1, np.nan, 3.1, 2.2, 5.5],
        'high': [2.5, 1.5, 1.5, 3.5, 2.5, 6.0],
        'low': [1.5, 0.5, 0.5, 2.5, 1.5, 5.0],
        'volume': [10.0, 20.0, 30.0, 40.0, np.nan, 60.0],
    })


def test_matches_old_implementation_exactly():
    df = _frame()
    old, new = _old_load(df), DetailStore(df)
    for code in ('A', 'B'):
        assert code in new
        pd.testing.assert_frame_equal(old[code], new[code], check_exact=True, check_freq=False)
    assert 'C' not in new


def test_ffill_does_not_leak_across_codes():
    df = _frame()
    # A 的首行 close 是 NaN，不得被 B 的值前向填充
    assert DetailStore(df)['A'].iloc[0]['close'] == 0.0
