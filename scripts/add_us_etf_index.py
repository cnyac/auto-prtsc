# -*- coding: utf-8 -*-
"""
一次性脚本：向美股池补充指数 / 主流 ETF，并把已知中文 / 英文公司名写入 name 字段。

流程：
1. 读取 us/stock_pool_filtered.json
2. 对 ADD_LIST 中每个新 ticker 调 update_single_stock_us 拉取历史
3. yfinance 成功的加入 pool；失败的打印到失败清单
4. 对 NAME_OVERRIDES 中已存在的 ticker 覆盖 name 字段
5. 写回 stock_pool_filtered.json
6. 调用 build_from_universe 重建宽表（名称映射会从 pool 重生）
"""
import os
import sys
import json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

POOL_PATH = os.path.join(ROOT, "us", "stock_pool_filtered.json")
WIDE_PATH = os.path.join(ROOT, "us", "US_Daily_Close_Wide.parquet")

# ====================================================================
# 中文 / 英文公司名映射 —— 用户清单 + 用户希望补的中文名
# 没有官方中文名的标的保留英文公司名；池子里没列到的小盘股不动
# ====================================================================
NAME_OVERRIDES = {
    # 用户清单中明确提供的中文名
    "LIN": "林德",
    "NFLX": "奈飞",
    "DE": "迪尔",
    "DAL": "达美航空",
    "ISRG": "直觉外科",
    "MP": "MP Materials",
    "GM": "通用汽车",
    "KO": "可口可乐",
    "LMT": "洛克希德马丁",
    "NUE": "纽柯钢铁",
    "CAT": "卡特彼勒",
    "FCX": "麦克莫兰铜金",
    "TSLA": "特斯拉",
    "BRK.B": "伯克希尔哈撒韦B",
    "JPM": "摩根大通",
    "COST": "好市多",
    "WMT": "沃尔玛",
    "LLY": "礼来",
    "NVDA": "英伟达",
    "AVGO": "博通",
    "MSFT": "微软",
    "GOOGL": "谷歌A",
    "META": "Meta",
    "AAPL": "苹果",
    "AMZN": "亚马逊",
    "BKNG": "Booking Holdings",
    "HD": "家得宝",
    "GS": "高盛",
    "BX": "黑石",
    "IBIT": "iShares比特币信托ETF",
    "CEG": "Constellation Energy",
    "MU": "美光科技",
    "AMD": "超威半导体",
    "PLTR": "Palantir",
    # 用户清单中的 ETF / 主题（即将新增）
    "IWM": "罗素2000指数ETF",
    "RSP": "标普500等权ETF",
    "QQQ": "纳斯达克100ETF",
    "SPY": "标普500ETF",
    "XLE": "能源精选行业ETF",
    "VIXY": "短期VIX期货ETF",
    "GLD": "SPDR黄金ETF",
    "UUP": "美元做多ETF",
    "USO": "美国原油ETF",
    "ETHA": "iShares以太币信托ETF",
    # 流动性最强 / 热度最高的扩展（中文名）
    "DIA": "道琼斯指数ETF",
    "VTI": "Vanguard全市场ETF",
    "VOO": "Vanguard标普500ETF",
    "EFA": "iShares MSCI EAFE ETF",
    "EEM": "iShares MSCI新兴市场ETF",
    "XLF": "金融精选行业ETF",
    "XLK": "科技精选行业ETF",
    "XLV": "医疗保健精选行业ETF",
    "XLY": "可选消费精选行业ETF",
    "XLP": "必需消费精选行业ETF",
    "XLI": "工业精选行业ETF",
    "XLU": "公用事业精选行业ETF",
    "XLB": "原材料精选行业ETF",
    "XLRE": "房地产精选行业ETF",
    "XLC": "通信服务精选行业ETF",
    "SOXX": "iShares半导体ETF",
    "SMH": "VanEck半导体ETF",
    "ARKK": "ARK创新ETF",
    "KWEB": "中概互联网ETF",
    "XBI": "SPDR标普生物科技ETF",
    "ITA": "iShares美国航空航天与国防ETF",
    "TLT": "iShares 20年+长债ETF",
    "IEF": "iShares 7-10年中债ETF",
    "SHY": "iShares 1-3年短债ETF",
    "HYG": "iShares高收益债ETF",
    "LQD": "iShares投资级公司债ETF",
    "SLV": "iShares白银信托",
    "GDX": "VanEck金矿股ETF",
    "UNG": "美国天然气基金",
    "DBA": "Invesco农产品ETF",
    # yfinance 原生指数
    "^GSPC": "标普500指数",
    "^DJI": "道琼斯工业平均指数",
    "^IXIC": "纳斯达克综合指数",
    "^RUT": "罗素2000指数",
    "^VIX": "VIX恐慌指数",
    "^TNX": "10年期美国国债收益率",
}

# 新增的 ticker（不在现有池中的）—— 池里已有的不放进来
ADD_LIST = [
    # 用户清单中缺的
    "IWM", "RSP", "QQQ", "SPY", "XLE", "VIXY", "UUP", "USO", "ETHA",
    # 大盘 / 板块 ETF
    "DIA", "VTI", "VOO", "EFA", "EEM",
    "XLF", "XLK", "XLV", "XLY", "XLP", "XLI", "XLU", "XLB", "XLRE", "XLC",
    # 主题 / 行业
    "SOXX", "SMH", "ARKK", "KWEB", "XBI", "ITA",
    # 债券
    "TLT", "IEF", "SHY", "HYG", "LQD",
    # 商品 / 金属
    "SLV", "GDX", "UNG", "DBA",
    # yfinance 原生指数
    "^GSPC", "^DJI", "^IXIC", "^RUT", "^VIX", "^TNX",
]


def main():
    with open(POOL_PATH, "r", encoding="utf-8") as f:
        pool = json.load(f)

    existing_codes = {s["code"] for s in pool["stocks"]}
    print(f"现有池子: {len(existing_codes)} 只")

    # 1. 拉取新 ticker
    from us.update import update_single_stock_us

    to_add = [t for t in ADD_LIST if t not in existing_codes]
    print(f"待新增: {len(to_add)} 只 → {to_add}")

    succeeded = []
    failed = []
    for i, ticker in enumerate(to_add, 1):
        print(f"\n[{i}/{len(to_add)}] {ticker} 拉取中...")
        try:
            ok = update_single_stock_us(ticker)
        except Exception as e:
            print(f"  ✗ 异常: {e}")
            ok = False
        if ok:
            slice_path = os.path.join(ROOT, "quant_data", "us", "slices", f"{ticker}.parquet")
            if os.path.exists(slice_path):
                # 进一步验证切片确实有数据
                try:
                    import pandas as pd
                    df = pd.read_parquet(slice_path)
                    if df.empty:
                        print(f"  ✗ 切片为空")
                        failed.append(ticker)
                        continue
                    print(f"  ✓ 切片行数: {len(df)}, 最新: {df['date'].max()}")
                    succeeded.append(ticker)
                except Exception as e:
                    print(f"  ✗ 切片读取失败: {e}")
                    failed.append(ticker)
            else:
                print(f"  ✗ 切片文件不存在")
                failed.append(ticker)
        else:
            failed.append(ticker)

    # 2. 把成功的加入 pool
    for ticker in succeeded:
        name = NAME_OVERRIDES.get(ticker, ticker)
        pool["stocks"].append({
            "code": ticker,
            "name": name,
            "market": "US",
        })

    # 3. 对池内已存在的 ticker 应用 name override
    overridden = 0
    for s in pool["stocks"]:
        if s["code"] in NAME_OVERRIDES:
            new_name = NAME_OVERRIDES[s["code"]]
            if s.get("name") != new_name:
                s["name"] = new_name
                overridden += 1

    # 4. 写回 pool
    with open(POOL_PATH, "w", encoding="utf-8") as f:
        json.dump(pool, f, ensure_ascii=False, indent=2)

    print(f"\n========== 汇总 ==========")
    print(f"新增成功: {len(succeeded)} → {succeeded}")
    print(f"新增失败: {len(failed)} → {failed}")
    print(f"已有名字覆盖: {overridden} 只")
    print(f"池子总数: {len(pool['stocks'])}")

    return len(failed)


if __name__ == "__main__":
    sys.exit(main())
