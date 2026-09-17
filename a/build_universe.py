#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import os
import sys
import json
import time
import pandas as pd
from datetime import datetime, timedelta
from filelock import FileLock, Timeout
import logging

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from slice_schema import check_price_calibration
from backup_utils import available_backup_dir

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

DEFAULT_BACKUP_DIR = os.environ.get("AUTO_PRTSC_BACKUP_DIR", r"F:\data back up")


class IroncladAShareCrawler:
    def __init__(self, base_dir="quant_data", start_date="20200101", end_date=None,
                 backup_dir=None):
        self.base_dir = base_dir
        self.slices_dir = os.path.join(base_dir, "slices")
        self.manifest_path = os.path.join(base_dir, "A_Share_manifest.json")
        self.dlq_file = os.path.join(base_dir, "dlq.jsonl")
        self.backup_dir = available_backup_dir(backup_dir, logger)
        self.lock_dir = os.path.join(base_dir, ".locks")
        os.makedirs(self.slices_dir, exist_ok=True)
        if self.backup_dir:
            os.makedirs(self.backup_dir, exist_ok=True)
        os.makedirs(self.lock_dir, exist_ok=True)

        self.start_date_str = start_date
        self.end_date_str = end_date or datetime.now().strftime("%Y%m%d")

        # 加载或初始化 manifest
        if os.path.exists(self.manifest_path):
            try:
                with open(self.manifest_path, "r") as f:
                    self.manifest = json.load(f)
                # 确保有 _meta 字段
                if "_meta" not in self.manifest:
                    self.manifest["_meta"] = {
                        "version": 0,
                        "last_updated": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    }
            except Exception:
                logger.warning("manifest 损坏，已重建")
                self.manifest = {
                    "_meta": {
                        "version": 0,
                        "last_updated": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    }
                }
        else:
            self.manifest = {
                "_meta": {
                    "version": 0,
                    "last_updated": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                }
            }

    def _save_manifest(self):
        """保存 manifest，实现版本控制（保留最近3个版本）"""
        os.makedirs(os.path.dirname(self.manifest_path), exist_ok=True)

        # 使用文件锁保护写入
        lock_file = os.path.join(self.lock_dir, "manifest.lock")
        lock = FileLock(lock_file, timeout=10)

        try:
            with lock:
                # 更新版本号和时间戳
                if "_meta" not in self.manifest:
                    self.manifest["_meta"] = {"version": 0, "last_updated": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
                self.manifest["_meta"]["version"] += 1
                self.manifest["_meta"]["last_updated"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

                # 备份旧版本到 F: 盘
                if self.backup_dir and os.path.exists(self.manifest_path):
                    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                    backup_filename = f"A_Share_manifest.v{self.manifest['_meta']['version']-1}_{timestamp}.json"
                    backup_path = os.path.join(self.backup_dir, backup_filename)
                    try:
                        import shutil
                        shutil.copy2(self.manifest_path, backup_path)
                        logger.info(f"已备份 manifest 到: {backup_path}")
                    except Exception as e:
                        logger.warning(f"备份 manifest 失败: {e}")

                # 保存新版本
                with open(self.manifest_path, "w") as f:
                    json.dump(self.manifest, f, indent=2)

                # 清理旧版本（保留最近3个）
                self._cleanup_old_manifest_versions()
        except Timeout:
            logger.warning("保存 manifest 超时（10秒），将在下次运行时重试")

    def _cleanup_old_manifest_versions(self):
        """清理旧的 manifest 备份，保留最近3个版本"""
        if not self.backup_dir:
            return
        try:
            import glob
            pattern = os.path.join(self.backup_dir, "A_Share_manifest.v*.json")
            backups = sorted(glob.glob(pattern), reverse=True)

            if len(backups) > 3:
                for old_backup in backups[3:]:
                    try:
                        os.remove(old_backup)
                        logger.info(f"清理旧版本: {os.path.basename(old_backup)}")
                    except Exception as e:
                        logger.warning(f"清理失败 {old_backup}: {e}")
        except Exception as e:
            logger.warning(f"清理旧版本时出错: {e}")

    def _get_slice_range(self, symbol):
        """返回已有切片的 (earliest_date, latest_date) YYYYMMDD 字符串，无则 (None, None)"""
        fp = os.path.join(self.slices_dir, f"{symbol}.parquet")
        if not os.path.exists(fp):
            return None, None
        try:
            df = pd.read_parquet(fp)
            if df.empty or "日期" not in df.columns:
                return None, None
            dates = pd.to_datetime(df["日期"])
            return dates.min().strftime("%Y%m%d"), dates.max().strftime("%Y%m%d")
        except Exception:
            return None, None

    def get_market_snapshot(self, max_retries=3):
        import akshare as ak

        logger.info("正在拉取全市场基础快照...")
        for attempt in range(max_retries):
            try:
                df_spot = ak.stock_zh_a_spot_em()
                df_spot["代码"] = df_spot["代码"].astype(str)
                df_spot = df_spot[df_spot["代码"].str.startswith(("6", "0", "3"))]
                logger.info(f"快照拉取成功，共计 {len(df_spot)} 只潜在标的。")
                return df_spot["代码"].tolist()
            except Exception as e:
                wait_time = 5 * (attempt + 1)
                logger.warning(f"快照拉取失败 (尝试 {attempt+1}/{max_retries})，等待 {wait_time} 秒...")
                if attempt < max_retries - 1:
                    time.sleep(wait_time)
        logger.error("快照拉取失败，无法继续。")
        return []

    def fetch_single_with_retry(self, symbol, start_date, end_date, max_retries=3):
        import akshare as ak

        for attempt in range(max_retries):
            try:
                # 不复权，与 quant_data/slices 现存口径（Tushare pro.daily 不复权）一致，
                # 已实测 adjust="" 与 Tushare 基准逐日吻合（见口径校准调研）
                df = ak.stock_zh_a_hist(symbol=symbol, period="daily", start_date=start_date, end_date=end_date, adjust="")
                if df is not None and not df.empty:
                    # 单位转换：stock_zh_a_hist 返回的成交量是"手"，需要×100转换为"股"
                    # 成交额已经是"元"，无需转换
                    if '成交量' in df.columns:
                        df['成交量'] = df['成交量'] * 100  # 手 → 股
                    return df
            except Exception as e:
                if attempt < max_retries - 1:
                    time.sleep(2)
        return None

    def _backup_corrupted_slice(self, symbol):
        """备份损坏的切片文件到F盘"""
        fp = os.path.join(self.slices_dir, f"{symbol}.parquet")
        if not os.path.exists(fp):
            return

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_name = f"{timestamp}_{symbol}.parquet"
        backup_path = os.path.join(self.backup_dir, backup_name)

        try:
            import shutil
            shutil.move(fp, backup_path)
            logger.warning(f"切片损坏已备份: {symbol} -> {backup_path}")
        except Exception as e:
            logger.error(f"备份失败 {symbol}: {e}")

    def _fetch_and_save(self, symbol, start_date, end_date):
        """拉取并写入切片，已有切片时合并并去重。返回 True 表示成功"""
        df = self.fetch_single_with_retry(symbol, start_date=start_date, end_date=end_date)
        if df is None or "日期" not in df.columns:
            self._write_to_dlq(symbol, "数据拉取失败")
            return False

        fp = os.path.join(self.slices_dir, f"{symbol}.parquet")

        # 使用文件锁保护写入
        lock_file = os.path.join(self.lock_dir, f"{symbol}.lock")
        lock = FileLock(lock_file, timeout=30)

        try:
            with lock:
                if os.path.exists(fp):
                    try:
                        existing = pd.read_parquet(fp)
                    except Exception as e:
                        logger.warning(f"切片损坏检测: {symbol}, 错误: {e}")
                        self._backup_corrupted_slice(symbol)
                        existing = None
                    if existing is not None:
                        # 口径校准护栏：start_date 传入的是库内 latest_date（含），与 existing
                        # 天然有 1 天以上重叠，借此比对重叠日收盘价，拦截复权口径不一致
                        # （如误用前复权/后复权源）写入不复权库。真实除权不会改写某个具体历史
                        # 日期本身的收盘价，因此不会被此检查误伤（见 check_price_calibration 说明）。
                        ok, diff = check_price_calibration(existing, df)
                        if not ok:
                            diff_str = "无法计算" if diff is None else f"{diff:.4%}"
                            logger.error(
                                f"{symbol} 口径校准失败：与库内重叠日收盘价偏差 {diff_str}，"
                                f"超过容差，疑似复权口径不一致，拒绝写入"
                            )
                            self._write_to_dlq(symbol, f"口径校准失败(重叠日收盘价偏差{diff_str})")
                            return False
                        df = pd.concat([existing, df], ignore_index=True)
                        df["日期"] = pd.to_datetime(df["日期"])
                        df = df.drop_duplicates(subset=["日期"]).sort_values("日期")

                # 原子写入
                tmp = fp + ".tmp"
                df.to_parquet(tmp, engine="pyarrow")
                os.replace(tmp, fp)

                dates = pd.to_datetime(df["日期"])
                self.manifest[symbol] = {
                    "earliest_date": dates.min().strftime("%Y%m%d"),
                    "latest_date": dates.max().strftime("%Y%m%d")
                }
                return True
        except Timeout:
            logger.warning(f"  {symbol} 获取文件锁超时（30秒），跳过")
            return False

    def _write_to_dlq(self, symbol, error_msg=""):
        """写入死信队列，包含时间戳"""
        entry = {
            "symbol": symbol,
            "timestamp": datetime.now().isoformat(),
            "error": str(error_msg)[:200]
        }

        # 读取现有DLQ
        dlq_entries = []
        if os.path.exists(self.dlq_file):
            try:
                with open(self.dlq_file, "r", encoding="utf-8") as f:
                    for line in f:
                        if line.strip():
                            try:
                                dlq_entries.append(json.loads(line))
                            except:
                                # 兼容旧格式（纯文本）
                                dlq_entries.append({
                                    "symbol": line.strip(),
                                    "timestamp": datetime.now().isoformat(),
                                    "error": "legacy entry"
                                })
            except:
                pass

        # 追加新条目
        dlq_entries.append(entry)

        # 去重（保留最新的）
        seen = {}
        for e in dlq_entries:
            sym = e.get("symbol", "")
            if sym:
                seen[sym] = e

        # 清理超过30天的条目
        cutoff = datetime.now() - timedelta(days=30)
        filtered = []
        for e in seen.values():
            try:
                ts = datetime.fromisoformat(e["timestamp"])
                if ts >= cutoff:
                    filtered.append(e)
            except:
                # 无法解析时间戳，保留
                filtered.append(e)

        # 写回DLQ
        with open(self.dlq_file, "w", encoding="utf-8") as f:
            for e in filtered:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")

    def crawl_all(self):
        logger.info("开始全量建库...")
        symbols = self.get_market_snapshot()
        if not symbols:
            return

        total = len(symbols)
        success = 0
        for i, symbol in enumerate(symbols, 1):
            logger.info(f"[{i}/{total}] 正在拉取 {symbol}...")
            if self._fetch_and_save(symbol, self.start_date_str, self.end_date_str):
                success += 1
            if i % 50 == 0:
                self._save_manifest()
                logger.info(f"已保存 manifest (进度: {i}/{total})")

        self._save_manifest()
        logger.info(f"全量建库完成: 成功 {success}/{total}")

    def incremental_update(self):
        logger.info("开始增量更新...")
        symbols = list(self.manifest.keys())
        # 排除 _meta 字段
        symbols = [s for s in symbols if s != "_meta"]

        if not symbols:
            logger.warning("manifest 为空，请先执行全量建库")
            return

        total = len(symbols)
        success = 0
        for i, symbol in enumerate(symbols, 1):
            info = self.manifest.get(symbol, {})
            latest = info.get("latest_date", self.start_date_str)
            logger.info(f"[{i}/{total}] 更新 {symbol} (从 {latest})...")
            if self._fetch_and_save(symbol, latest, self.end_date_str):
                success += 1
            if i % 50 == 0:
                self._save_manifest()
                logger.info(f"已保存 manifest (进度: {i}/{total})")

        self._save_manifest()
        logger.info(f"增量更新完成: 成功 {success}/{total}")

    def merge_and_calculate(self):
        logger.info("正在合并所有数据切片 (DuckDB加速)...")
        final_file = os.path.join(self.base_dir, "A_Share_Universe.parquet")

        try:
            import duckdb
            con = duckdb.connect(":memory:")
            query = f"""
                SELECT * FROM read_parquet('{self.slices_dir}/*.parquet')
                ORDER BY "日期", "股票代码"
            """
            market_df = con.execute(query).df()
            con.close()
        except Exception as e:
            logger.warning(f"DuckDB 加速失败，回退到 pandas: {e}")
            all_dfs = []
            for file in os.listdir(self.slices_dir):
                if file.endswith(".parquet"):
                    fp = os.path.join(self.slices_dir, file)
                    try:
                        df = pd.read_parquet(fp)
                        all_dfs.append(df)
                    except Exception:
                        pass
            if all_dfs:
                market_df = pd.concat(all_dfs, ignore_index=True)
                market_df = market_df.sort_values(["日期", "股票代码"])
            else:
                market_df = pd.DataFrame()

        if market_df.empty:
            logger.error("没有有效数据可以合并。")
            return

        market_df.to_parquet(final_file, engine="pyarrow")
        logger.info(f"Universe 已保存至: {final_file}")

        # 生成详情文件
        detail_file = os.path.join(self.base_dir, "A_Share_detail.json")
        detail = {}
        for symbol in self.manifest.keys():
            if symbol == "_meta":
                continue
            fp = os.path.join(self.slices_dir, f"{symbol}.parquet")
            if os.path.exists(fp):
                try:
                    df = pd.read_parquet(fp)
                    detail[symbol] = {
                        "name": symbol,
                        "count": len(df)
                    }
                except:
                    pass

        with open(detail_file, "w", encoding="utf-8") as f:
            json.dump(detail, f, ensure_ascii=False, indent=2)
        logger.info(f"详情文件已保存至: {detail_file}")


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--mode", choices=["build", "update", "merge"], default="build")
    p.add_argument("--start", default="20200101")
    p.add_argument("--end", default=None)
    args = p.parse_args()

    crawler = IroncladAShareCrawler(
        start_date=args.start,
        end_date=args.end,
        backup_dir=DEFAULT_BACKUP_DIR,
    )

    if args.mode == "build":
        crawler.crawl_all()
        crawler.merge_and_calculate()
    elif args.mode == "update":
        crawler.incremental_update()
        crawler.merge_and_calculate()
    elif args.mode == "merge":
        crawler.merge_and_calculate()
