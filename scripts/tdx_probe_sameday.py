"""同日跨源对账：确认 TDX 单位 + 复权口径 与现有 Tushare 切片的关系。"""
import sys, pandas as pd
sys.path.insert(0, r"D:\tdx\PYPlugins\user")
from tqcenter import tq
tq.initialize(__file__)

df = pd.read_parquet("quant_data/slices/000001.parquet")
df["日期"] = pd.to_datetime(df["日期"])
last = df.iloc[-1]; day = last["日期"]; ymd = day.strftime("%Y%m%d")
print("现有切片最后一日:", ymd)

d = tq.get_market_data(field_list=[], stock_list=["000001.SZ"], period="1d",
                       start_time=ymd, end_time=ymd, count=-1, dividend_type="none", fill_data=True)
print("== 同日同源对账 000001 @", ymd, "==")
for zh, en in [("开盘","Open"),("收盘","Close"),("最高","High"),("最低","Low"),("成交量","Volume"),("成交额","Amount")]:
    t = float(d[en]["000001.SZ"].iloc[-1]); s = float(last[zh])
    print(f"  {zh}/{en:7s} TDX={t:<16.4f} Tushare={s:<16.4f} 比值={t/s if s else float('nan'):.5f}")

d2 = tq.get_market_data(field_list=["Close"], stock_list=["000001.SZ"], period="1d",
                        start_time=ymd, end_time=ymd, count=-1, dividend_type="front", fill_data=True)
print("  复权对比: 不复权Close=%.4f  前复权Close=%.4f  ForwardFactor=%.6f" % (
    float(d["Close"]["000001.SZ"].iloc[-1]), float(d2["Close"]["000001.SZ"].iloc[-1]),
    float(d["ForwardFactor"]["000001.SZ"].iloc[-1])))
