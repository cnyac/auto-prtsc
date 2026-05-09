"""测试 AKShare 历史数据接口的单位"""
import akshare as ak
import pandas as pd

# 测试股票：贵州茅台 600519
# 已知数据（2026-05-08）：收盘价约1373元，成交量约3-5万手

print("=" * 60)
print("测试 AKShare 历史数据接口的单位")
print("=" * 60)

# 测试 stock_zh_a_hist
print("\n=== 测试 stock_zh_a_hist ===")
try:
    df1 = ak.stock_zh_a_hist(symbol="600519", period="daily",
                             start_date="20260508", end_date="20260508", adjust="")
    if df1 is not None and not df1.empty:
        print("\n返回的列名:", df1.columns.tolist())
        print("\n数据:")
        print(df1[['日期', '收盘', '成交量', '成交额']])
        vol = df1.iloc[0]['成交量']
        amt = df1.iloc[0]['成交额']
        print(f"\n成交量: {vol:,.0f}")
        print(f"成交额: {amt:,.0f}")
        print(f"\n推断单位:")
        print(f"  成交量: {'手 (需要×100转换)' if vol < 100000 else '股 (无需转换)'}")
        print(f"  说明: 如果是3-5万则为手，300-500万则为股")
        print(f"\n  成交额: {'千元 (需要×1000转换)' if amt < 10000000 else '元 (无需转换)'}")
        print(f"  说明: 如果是几千则为千元，几十亿则为元")
    else:
        print("未获取到数据")
except Exception as e:
    print(f"测试失败: {e}")

# 测试 stock_zh_a_daily
print("\n" + "=" * 60)
print("=== 测试 stock_zh_a_daily ===")
try:
    df2 = ak.stock_zh_a_daily(symbol="sh600519", adjust="")
    if df2 is not None and not df2.empty:
        print("\n返回的列名:", df2.columns.tolist())
        recent = df2.tail(1)
        print("\n最新数据:")
        print(recent[['date', 'close', 'volume', 'amount']])
        vol = recent.iloc[0]['volume']
        amt = recent.iloc[0]['amount']
        print(f"\n成交量: {vol:,.0f}")
        print(f"成交额: {amt:,.0f}")
        print(f"\n推断单位:")
        print(f"  成交量: {'手 (需要×100转换)' if vol < 100000 else '股 (无需转换)'}")
        print(f"  成交额: {'千元 (需要×1000转换)' if amt < 10000000 else '元 (无需转换)'}")
    else:
        print("未获取到数据")
except Exception as e:
    print(f"测试失败: {e}")

print("\n" + "=" * 60)
print("测试完成")
print("=" * 60)
