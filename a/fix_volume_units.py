"""验证成交量和成交额单位一致性（仅报告，不自动修复）

说明：
  本工具用于检测数据中可能存在的单位不一致问题。
  检测方法：日环比增长 >50 倍视为异常。

  注意：真实的成交量暴增（如重大利好、ST摘帽）也可能触发此检测，
       因此本工具仅报告异常，不自动修复，需要人工判断。

  所有数据源应在获取时就完成单位转换，而非事后修复。
"""
import pandas as pd
import os
from pathlib import Path
import logging

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).parent
ROOT = BASE_DIR.parent
SLICES_DIR = ROOT / "quant_data" / "slices"
INDEX_SLICES_DIR = ROOT / "quant_data" / "index_slices"


def detect_volume_anomaly(parquet_path, threshold=50):
    """检测成交量和成交额异常突增（仅报告，不修复）

    Args:
        parquet_path: parquet 文件路径
        threshold: 异常阈值（倍数），默认50倍

    Returns:
        (has_anomaly, volume_spikes, amount_spikes): 是否有异常, 成交量异常列表, 成交额异常列表
    """
    try:
        df = pd.read_parquet(parquet_path)
        if len(df) < 2:
            return False, [], []

        df = df.sort_values("日期").reset_index(drop=True)

        # 计算成交量日环比变化率
        df["volume_change"] = df["成交量"].pct_change(fill_method=None)

        # 计算成交额日环比变化率
        df["amount_change"] = df["成交额"].pct_change(fill_method=None)

        # 检测异常：日环比增长超过 50 倍（5000%）
        volume_spikes = df[df["volume_change"] > threshold][["日期", "成交量", "volume_change"]].to_dict('records')
        amount_spikes = df[df["amount_change"] > threshold][["日期", "成交额", "amount_change"]].to_dict('records')

        has_anomaly = len(volume_spikes) > 0 or len(amount_spikes) > 0
        return has_anomaly, volume_spikes, amount_spikes

    except Exception as e:
        logger.error(f"处理 {parquet_path.name} 失败: {e}")
        return False, [], []


def process_directory(directory, dir_name):
    """处理指定目录的所有切片文件（仅检测，不修复）

    Args:
        directory: 目录路径
        dir_name: 目录名称（用于日志）

    Returns:
        anomalies: 异常文件列表
    """
    if not directory.exists():
        logger.warning(f"{dir_name}目录不存在: {directory}")
        return []

    logger.info(f"开始扫描{dir_name}: {directory}")

    anomalies = []
    total_files = 0

    parquet_files = list(directory.glob("*.parquet"))
    logger.info(f"找到 {len(parquet_files)} 个切片文件")

    for parquet_file in parquet_files:
        total_files += 1
        has_anomaly, vol_spikes, amt_spikes = detect_volume_anomaly(parquet_file)

        if has_anomaly:
            anomalies.append({
                'file': parquet_file.name,
                'volume_spikes': vol_spikes,
                'amount_spikes': amt_spikes
            })

        # 每处理 500 个文件输出一次进度
        if total_files % 500 == 0:
            logger.info(f"进度: {total_files}/{len(parquet_files)}")

    return anomalies


def main():
    """主函数：扫描所有切片文件并报告异常数据（不修复）"""
    # 处理股票切片
    stock_anomalies = process_directory(SLICES_DIR, "股票切片")

    # 处理指数切片
    index_anomalies = process_directory(INDEX_SLICES_DIR, "指数切片")

    # 汇总统计
    total_stock_anomalies = len(stock_anomalies)
    total_index_anomalies = len(index_anomalies)
    total_anomalies = total_stock_anomalies + total_index_anomalies

    logger.info(f"\n{'='*60}")
    logger.info(f"异常检测报告:")
    logger.info(f"  股票异常文件数: {total_stock_anomalies}")
    logger.info(f"  指数异常文件数: {total_index_anomalies}")
    logger.info(f"  总异常文件数: {total_anomalies}")

    if total_anomalies > 0:
        logger.warning("\n⚠️  发现异常数据点，请人工检查：")
        logger.warning("注意：真实的成交量暴增（如重大利好、ST摘帽）也可能触发此检测")

        # 显示前10个股票异常
        for item in stock_anomalies[:10]:
            logger.warning(f"\n  {item['file']}:")
            for spike in item['volume_spikes']:
                logger.warning(f"    成交量异常: {spike['日期']} 增长 {spike['volume_change']:.1f}x")
            for spike in item['amount_spikes']:
                logger.warning(f"    成交额异常: {spike['日期']} 增长 {spike['amount_change']:.1f}x")

        if total_stock_anomalies > 10:
            logger.warning(f"\n  ... 还有 {total_stock_anomalies - 10} 个股票文件有异常")

        # 显示指数异常
        if index_anomalies:
            logger.warning(f"\n指数异常:")
            for item in index_anomalies[:5]:
                logger.warning(f"\n  {item['file']}:")
                for spike in item['volume_spikes']:
                    logger.warning(f"    成交量异常: {spike['日期']} 增长 {spike['volume_change']:.1f}x")
                for spike in item['amount_spikes']:
                    logger.warning(f"    成交额异常: {spike['日期']} 增长 {spike['amount_change']:.1f}x")
    else:
        logger.info("\n✓ 未发现异常数据点")

    logger.info(f"{'='*60}")


if __name__ == "__main__":
    main()
