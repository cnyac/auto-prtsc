"""中证行业指数爬虫 — 下载 930xxx 系列行业指数（使用 efinance）"""
import efinance as ef
import pandas as pd
import os, json, logging

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE_DIR)
INDEX_SLICES_DIR = os.path.join(ROOT, "quant_data", "index_slices")
MANIFEST_PATH = os.path.join(ROOT, "quant_data", "index_slice_manifest.json")

# 中证行业指数列表（930xxx 系列）
CSI_INDUSTRY_INDICES = [
    ('930651', 'CS计算机'),
    ('930652', 'CS传媒'),
    ('930697', 'CS电子'),
    ('930698', 'CS通信'),
    ('930699', 'CS医药'),
    ('930700', 'CS食品饮料'),
    ('930701', 'CS家电'),
    ('930702', 'CS汽车'),
    ('930703', 'CS房地产'),
    ('930704', 'CS建筑'),
    ('930705', 'CS钢铁'),
    ('930706', 'CS化工'),
    ('930707', 'CS机械'),
    ('930708', 'CS电力设备'),
    ('930709', 'CS国防军工'),
    ('930710', 'CS银行'),
    ('930711', 'CS非银金融'),
    ('930712', 'CS煤炭'),
    ('930713', 'CS有色金属'),
    ('930714', 'CS石油石化'),
    ('930715', 'CS交通运输'),
    ('930716', 'CS轻工制造'),
    ('930717', 'CS纺织服饰'),
    ('930718', 'CS商贸零售'),
    ('930719', 'CS农林牧渔'),
    ('930720', 'CS综合'),
    ('930721', 'CS建材'),
    ('930722', 'CS环保'),
    ('930723', 'CS美容护理'),
    ('930724', 'CS社会服务'),
    ('930725', 'CS公用事业'),
]


def download_csi_industry_index(code, name):
    """使用 efinance 下载中证行业指数"""
    try:
        logger.info(f"  下载 {code} {name}...")
        df = ef.stock.get_quote_history(code)
        if df is None or len(df) == 0:
            logger.warning(f"  {code} 返回空数据")
            return None

        # efinance 返回的列名是中文，需要映射
        # 列: 股票代码, 股票名称, 日期, 开盘, 收盘, 最高, 最低, 成交量, 成交额, 振幅, 涨跌幅, 涨跌额, 换手率
        df = df.rename(columns={
            '日期': 'date',
            '开盘': 'open',
            '收盘': 'close',
            '最高': 'high',
            '最低': 'low',
            '成交额': 'amount',
        })

        # 转换日期格式
        df['date'] = pd.to_datetime(df['date'])
        df = df.sort_values('date')

        return df[['date', 'open', 'close', 'high', 'low', 'amount']]
    except Exception as e:
        logger.error(f"  {code} 下载失败: {e}")
        return None


def save_to_slice(symbol, df, code, name):
    """将指数日线转换为切片格式并保存"""
    fp = os.path.join(INDEX_SLICES_DIR, f"{symbol}.parquet")

    out = pd.DataFrame({
        "日期": pd.to_datetime(df["date"]),
        "开盘": df["open"].astype(float),
        "收盘": df["close"].astype(float),
        "最高": df["high"].astype(float),
        "最低": df["low"].astype(float),
        "成交量": 0.0,
        "成交额": df["amount"].astype(float),
        "symbol": symbol,
    })

    if os.path.exists(fp):
        existing = pd.read_parquet(fp)
        out = pd.concat([existing, out], ignore_index=True)
        out["日期"] = pd.to_datetime(out["日期"])
        out = out.drop_duplicates(subset=["日期"]).sort_values("日期")

    out.to_parquet(fp, engine="pyarrow")
    logger.info(f"  保存 {symbol}: {len(out)} 条记录")
    return out


def crawl_csi_industry_indices():
    """主流程：下载所有中证行业指数"""
    os.makedirs(INDEX_SLICES_DIR, exist_ok=True)

    # 加载现有 manifest
    manifest = {}
    if os.path.exists(MANIFEST_PATH):
        try:
            with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
                manifest = json.load(f)
        except Exception:
            pass

    success = 0
    failed = []

    logger.info(f"开始下载 {len(CSI_INDUSTRY_INDICES)} 只中证行业指数...")

    for code, name in CSI_INDUSTRY_INDICES:
        symbol = f"sh{code}"  # 中证指数都是上海的

        # 检查是否已存在
        if symbol in manifest:
            logger.info(f"[{success+len(failed)+1}/{len(CSI_INDUSTRY_INDICES)}] {symbol} {name} - 已存在，跳过")
            continue

        logger.info(f"[{success+len(failed)+1}/{len(CSI_INDUSTRY_INDICES)}] {symbol} {name}")

        df = download_csi_industry_index(code, name)
        if df is None:
            failed.append((code, name))
            continue

        slice_df = save_to_slice(symbol, df, code, name)
        dates = pd.to_datetime(slice_df["日期"])
        manifest[symbol] = {
            "code": code,
            "name": name,
            "earliest_date": dates.min().strftime("%Y%m%d"),
            "latest_date": dates.max().strftime("%Y%m%d"),
        }
        success += 1

        # 每 5 个保存一次
        if success % 5 == 0:
            with open(MANIFEST_PATH, "w", encoding="utf-8") as f:
                json.dump(manifest, f, indent=2, ensure_ascii=False)

    # 最终保存
    with open(MANIFEST_PATH, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)

    logger.info(f"\n完成: 成功 {success}/{len(CSI_INDUSTRY_INDICES)}")
    if failed:
        logger.warning(f"失败 {len(failed)} 只: {', '.join([f[0] for f in failed])}")

    return manifest


if __name__ == "__main__":
    crawl_csi_industry_indices()
