"""双库交叉验证（Phase 4 闸门）：tdx_db vs 现有库。

对账：宽表列覆盖、Close 同日一致性、切片计数、provenance、宽表可加载。
用法：python scripts/tdx_validate_db.py
"""
import os
import json
import glob
import random
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TDX = os.path.join(ROOT, "tdx_db")


def hr(t):
    print('\n' + '=' * 60 + '\n' + t + '\n' + '=' * 60)


def cmp_wide(label, old_p, new_p):
    o = pd.read_parquet(old_p)
    n = pd.read_parquet(new_p)
    oc, nc = set(o.columns), set(n.columns)
    print(f'\n[{label}] 现有 shape={o.shape}  TDX shape={n.shape}')
    print(f'   现有有/TDX无 ({len(oc - nc)}): {sorted(oc - nc)[:15]}')
    print(f'   TDX有/现有无 ({len(nc - oc)}): {sorted(nc - oc)[:15]}')
    # Close 同日对账：随机抽 6 个共有列，比最近共有日期
    common_cols = sorted(oc & nc)
    common_idx = sorted(set(o.index) & set(n.index))
    if common_cols and common_idx:
        d = common_idx[-1]
        bad = 0
        sample = random.sample(common_cols, min(40, len(common_cols)))
        for c in sample:
            ov, nv = o.loc[d, c], n.loc[d, c]
            if pd.notna(ov) and pd.notna(nv) and ov != 0 and nv != 0:
                if abs(nv / ov - 1) > 0.01:
                    bad += 1
        print(f'   最近共有日 {d}: 抽样 {len(sample)} 列 Close 偏差>1% 的列数={bad}')


hr('1. 宽表列覆盖 + Close 对账')
cmp_wide('A日线', 'a/A_Share_Daily_Close_Wide.parquet', 'tdx_db/a/A_Share_Daily_Close_Wide.parquet')
cmp_wide('US日线', 'us/US_Daily_Close_Wide.parquet', 'tdx_db/us/US_Daily_Close_Wide.parquet')
cmp_wide('A_ETF', 'a/A_Share_ETF_Daily_Close_Wide.parquet', 'tdx_db/a/A_Share_ETF_Daily_Close_Wide.parquet')

hr('2. 切片计数')
for label, old_d, new_d in [
    ('A个股', 'quant_data/slices', 'tdx_db/quant_data/slices'),
    ('指数', 'quant_data/index_slices', 'tdx_db/quant_data/index_slices'),
    ('ETF', 'quant_data/etf_slices', 'tdx_db/quant_data/etf_slices'),
    ('美股', 'quant_data/us/slices', 'tdx_db/quant_data/us/slices'),
]:
    no = len(glob.glob(os.path.join(ROOT, old_d, '*.parquet')))
    nn = len(glob.glob(os.path.join(ROOT, new_d, '*.parquet')))
    print(f'   {label}: 现有={no}  TDX={nn}  {"OK" if no == nn else "差异!"}')

hr('3. provenance 来源分布')
prov = json.load(open(os.path.join(TDX, 'provenance.json'), encoding='utf-8'))
from collections import Counter
print('  ', dict(Counter(prov.values())))

hr('4. 宽表可加载 + 全宽表文件清单')
for f in sorted(glob.glob(os.path.join(TDX, 'a', '*.parquet')) +
                glob.glob(os.path.join(TDX, 'us', '*.parquet'))):
    df = pd.read_parquet(f)
    print(f'   {os.path.relpath(f, TDX)}: {df.shape}')
