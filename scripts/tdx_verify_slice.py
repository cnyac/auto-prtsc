"""验证 tdx_db 切片与现有切片：schema 一致 + 同日数值对账。"""
import pandas as pd, numpy as np

code = "000001"
old = pd.read_parquet(f"quant_data/slices/{code}.parquet")
new = pd.read_parquet(f"tdx_db/quant_data/slices/{code}.parquet")

print("=== schema 对比 ===")
print("列一致:", list(old.columns) == list(new.columns))
print("dtype 一致:", [str(t) for t in old.dtypes] == [str(t) for t in new.dtypes])
print("new 行数:", len(new), " 区间:", new["日期"].min().date(), "→", new["日期"].max().date())
print("old 行数:", len(old), " 区间:", old["日期"].min().date(), "→", old["日期"].max().date())

# 同日对账（取两边都有的最近 3 天）
o = old.set_index("日期"); n = new.set_index("日期")
common = sorted(set(o.index) & set(n.index))[-3:]
print("\n=== 同日对账（最近 3 个重叠交易日）===")
for d in common:
    print(f"\n{d.date()}:")
    for c in ["开盘","收盘","最高","最低","成交量","成交额"]:
        ov = o.loc[d, c]; nv = n.loc[d, c]
        ov = ov.iloc[0] if hasattr(ov,'iloc') else ov
        nv = nv.iloc[0] if hasattr(nv,'iloc') else nv
        r = (nv/ov) if ov else float('nan')
        print(f"  {c:5s} 现有={ov:<16.4f} TDX={nv:<16.4f} 比值={r:.4f}")

# 单位自洽：TDX 成交额 ≈ 成交量×均价？
last = n.iloc[-1]
implied = last["成交量"] * (last["最高"]+last["最低"])/2
print(f"\n=== TDX 单位自洽（最新行）===")
print(f"  成交量(股)×均价 ≈ {implied:,.0f} 元   成交额 = {last['成交额']:,.0f} 元   比值={last['成交额']/implied:.3f}")
print("  (比值≈1 → 成交量=股、成交额=元 正确)")
print("\n  振幅/涨跌幅/涨跌额/换手率 全NaN:",
      new[["振幅","涨跌幅","涨跌额","换手率"]].isna().all().all())
