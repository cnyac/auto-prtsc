"""全库验证：tdx_db A股个股切片的 schema 一致性 + 单位自洽 + 回退一致性。"""
import os, json, glob, random
import pandas as pd, numpy as np

OUT = "tdx_db/quant_data/slices"
SRC = "quant_data/slices"
REF_COLS = ["日期","股票代码","开盘","收盘","最高","最低","成交量","成交额","振幅","涨跌幅","涨跌额","换手率","symbol"]
REF_DTYPES = ["datetime64[ns]","str","float64","float64","float64","float64","float64","float64","float64","float64","float64","float64","str"]

prov = json.load(open("tdx_db/provenance.json", encoding="utf-8"))
tdx_codes = [c for c,s in prov.items() if s=="tdx"]
fb_codes  = [c for c,s in prov.items() if s=="legacy_fallback"]
files = glob.glob(os.path.join(OUT,"*.parquet"))
print(f"切片文件={len(files)}  provenance: tdx={len(tdx_codes)} fallback={len(fb_codes)}")

# 1. 全库 schema 一致性
bad_cols = bad_dtype = 0
for f in files:
    df = pd.read_parquet(f)
    if list(df.columns)!=REF_COLS: bad_cols+=1
    if [str(t) for t in df.dtypes]!=REF_DTYPES: bad_dtype+=1
print(f"\n[1] schema 一致性: 列不符={bad_cols}  dtype不符={bad_dtype}  (应都为0)")

# 2. TDX 源单位自洽抽样（成交量×均价 ≈ 成交额，比值应≈1）
print("\n[2] TDX源单位自洽抽样(比值应≈1):")
for c in random.sample(tdx_codes, 8):
    df = pd.read_parquet(os.path.join(OUT,f"{c}.parquet")).dropna(subset=["成交量","成交额","收盘"])
    df = df[df["成交量"]>0].tail(20)
    if df.empty: print(f"  {c}: 无有效量"); continue
    implied = (df["成交量"]*(df["最高"]+df["最低"])/2)
    ratio = (df["成交额"]/implied).median()
    print(f"  {c}: 中位比值={ratio:.3f}  末日={df['日期'].max().date()} 行数={len(pd.read_parquet(os.path.join(OUT,f'{c}.parquet')))}")

# 3. 回退切片 = 现有源副本（逐字节内容应一致）
print("\n[3] 回退切片与现有源一致性抽样:")
for c in random.sample(fb_codes, min(5,len(fb_codes))):
    a = pd.read_parquet(os.path.join(OUT,f"{c}.parquet"))
    b = pd.read_parquet(os.path.join(SRC,f"{c}.parquet"))
    print(f"  {c}: 与现有源 equals={a.equals(b)}  末日={pd.Timestamp(a['日期'].max()).date()}")

# 4. 覆盖面对账
src_codes = {os.path.splitext(os.path.basename(f))[0] for f in glob.glob(os.path.join(SRC,'*.parquet'))}
out_codes = {os.path.splitext(os.path.basename(f))[0] for f in files}
print(f"\n[4] 覆盖面: 现有库={len(src_codes)} TDX库={len(out_codes)} 缺失={len(src_codes-out_codes)}")
