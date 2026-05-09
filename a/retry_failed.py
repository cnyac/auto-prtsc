"""补爬失败的股票切片，只爬现有切片中缺失的标的"""
import akshare as ak
import pandas as pd
import os, time, random, logging, sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from a.build_universe import IroncladAShareCrawler

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    handlers=[logging.StreamHandler()]
)
logger = logging.getLogger(__name__)

crawler = IroncladAShareCrawler()

# 获取当前市场快照
df_spot = ak.stock_zh_a_spot_em()
df_spot["代码"] = df_spot["代码"].astype(str)
df_spot = df_spot[df_spot["代码"].str.startswith(("6", "0", "3"))]
symbols = set(df_spot["代码"].tolist())
logger.info(f"市场快照: {len(symbols)} 只")

# 已有切片
existing = set()
if os.path.exists(crawler.slices_dir):
    for f in os.listdir(crawler.slices_dir):
        if f.endswith(".parquet"):
            existing.add(f.replace(".parquet", ""))

missing = sorted(symbols - existing)
logger.info(f"已有切片: {len(existing)} | 缺少: {len(missing)} 只")

if not missing:
    logger.info("没有缺失的股票，无需补爬。")
    sys.exit(0)

# 爬取缺失的股票，从20100101到最新
end_date = crawler.end_date_str
start_date = "20100101"
success = 0
failed = []

for sym in missing:
    df = crawler.fetch_single_with_retry(sym, start_date=start_date, end_date=end_date, max_retries=3)
    if df is None or "日期" not in df.columns:
        failed.append(sym)
        logger.warning(f"失败: {sym}")
        continue
    # 保存为切片
    fp = os.path.join(crawler.slices_dir, f"{sym}.parquet")
    df.to_parquet(fp, engine="pyarrow")
    dates = pd.to_datetime(df["日期"])
    crawler.manifest[sym] = {
        "earliest_date": dates.min().strftime("%Y%m%d"),
        "latest_date": dates.max().strftime("%Y%m%d")
    }
    success += 1
    logger.info(f"成功: {sym} ({dates.min().strftime('%Y%m%d')} ~ {dates.max().strftime('%Y%m%d')})")

# 保存失败的到 dead_letter
if failed:
    with open(crawler.dlq_file, "a") as f:
        for sym in failed:
            f.write(sym + "\n")
    logger.warning(f"补爬完成: 成功 {success}, 失败 {len(failed)}, 已追加到 dead_letter")

# 更新 manifest
crawler._save_manifest()
logger.info(f"补爬完成: 成功 {success} / {len(missing)}")

# 重新合并
logger.info("开始重新合并数据...")
crawler.merge_and_calculate()
