"""美股全市场爬虫 — yfinance 拉取 2010~今，增量扩展，切片存储"""
import yfinance as yf
import pandas as pd
import duckdb
import os, json, logging, argparse, time, random
from datetime import datetime
from filelock import FileLock, Timeout

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(BASE_DIR, ".."))
SLICES_DIR = os.path.join(ROOT, "quant_data", "us", "slices")
UNIVERSE_PATH = os.path.join(ROOT, "quant_data", "us", "US_Universe.parquet")
MANIFEST_PATH = os.path.join(ROOT, "quant_data", "us", "slice_manifest.json")
STOCK_LIST_FILE = os.path.join(BASE_DIR, "stock_list_russell1000.json")
POOL_FILE = os.path.join(BASE_DIR, "stock_pool.json")
START_DATE = "2010-01-01"
DLQ_FILE = os.path.join(ROOT, "quant_data", "us", "failed_dead_letters.txt")
LOCK_DIR = os.path.join(ROOT, "quant_data", "us", ".locks")

class USMarketCrawler:
    def __init__(self):
        os.makedirs(SLICES_DIR, exist_ok=True)
        self.backup_dir = r"F:\data back up"
        os.makedirs(self.backup_dir, exist_ok=True)
        os.makedirs(LOCK_DIR, exist_ok=True)
        self.manifest = {}
        if os.path.exists(MANIFEST_PATH):
            try:
                with open(MANIFEST_PATH, "r") as f:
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
        self.dead_set = set()
        if os.path.exists(DLQ_FILE):
            with open(DLQ_FILE, "r", encoding="utf-8") as f:
                self.dead_set = {line.strip() for line in f}

    def _save_manifest(self):
        """保存 manifest，实现版本控制（保留最近3个版本）"""
        os.makedirs(os.path.dirname(MANIFEST_PATH), exist_ok=True)

        # 使用文件锁保护写入
        lock_file = os.path.join(LOCK_DIR, "manifest.lock")
        lock = FileLock(lock_file, timeout=10)

        try:
            with lock:
                # 更新版本号和时间戳
                if "_meta" not in self.manifest:
                    self.manifest["_meta"] = {"version": 0, "last_updated": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
                self.manifest["_meta"]["version"] += 1
                self.manifest["_meta"]["last_updated"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

                # 备份旧版本到 F: 盘
                if os.path.exists(MANIFEST_PATH):
                    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                    backup_filename = f"US_manifest.v{self.manifest['_meta']['version']-1}_{timestamp}.json"
                    backup_path = os.path.join(self.backup_dir, backup_filename)
                    try:
                        import shutil
                        shutil.copy2(MANIFEST_PATH, backup_path)
                        logger.info(f"已备份 manifest 到: {backup_path}")
                    except Exception as e:
                        logger.warning(f"备份 manifest 失败: {e}")

                # 保存新版本
                with open(MANIFEST_PATH, "w") as f:
                    json.dump(self.manifest, f, indent=2)

                # 清理旧版本（保留最近3个）
                self._cleanup_old_versions()
        except Timeout:
            logger.warning("保存 manifest 超时（10秒），将在下次运行时重试")

    def _cleanup_old_versions(self):
        """清理旧的 manifest 版本，只保留最近3个"""
        try:
            import glob
            pattern = os.path.join(self.backup_dir, "US_manifest.v*.json")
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

        # 查找所有版本文件
        versions = []
        for fname in os.listdir(manifest_dir):
            if fname.startswith(base_name + ".v") and fname.endswith(".json"):
                full_path = os.path.join(manifest_dir, fname)
                versions.append((os.path.getmtime(full_path), full_path))

        # 按时间排序，删除最旧的
        versions.sort(reverse=True)
        for _, old_path in versions[3:]:
            try:
                os.remove(old_path)
                logger.info(f"清理旧版本: {os.path.basename(old_path)}")
            except Exception as e:
                logger.warning(f"清理失败 {old_path}: {e}")

    def _get_symbols(self):
        path = STOCK_LIST_FILE if os.path.exists(STOCK_LIST_FILE) else POOL_FILE
        if not os.path.exists(path):
            logger.error(f"Stock list not found: {path}")
            return []
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return [s["code"] for s in data["stocks"]]

    def _slice_path(self, symbol):
        return os.path.join(SLICES_DIR, f"{symbol}.parquet")

    def build_full(self):
        symbols = self._get_symbols()
        if not symbols:
            return
        symbols = [s for s in symbols if s not in self.dead_set]
        logger.info(f"全量拉取 {len(symbols)} 只美股，起始 {START_DATE}")
        BATCH = 10
        for i in range(0, len(symbols), BATCH):
            batch = symbols[i:i + BATCH]
            logger.info(f"  批次 [{i+1}-{i+len(batch)}/{len(symbols)}] ...")
            # yfinance 用短横线替代点号 (BRK.B → BRK-B)
            clean_batch = [s.replace(".", "-") for s in batch]
            try:
                data = yf.download(clean_batch, start=START_DATE, auto_adjust=True,
                                   progress=False, group_by="ticker")
                if data.empty:
                    logger.warning(f"  批次为空，跳过")
                    continue
                for sym in batch:
                    self._save_slice(data, sym)
            except Exception as e:
                logger.warning(f"  批次失败: {e}")
                for sym in batch:
                    self._fetch_single(sym)
        self._save_manifest()
        self._merge()

    def extend(self, to_date):
        """向后扩展所有股票到指定日期"""
        symbols = self._get_symbols()
        if not symbols:
            return
        symbols = [s for s in symbols if s not in self.dead_set]
        to_dt = datetime.strptime(to_date, "%Y%m%d")
        to_str = to_dt.strftime("%Y-%m-%d")

        full = []
        incr = []
        skip = 0
        for sym in symbols:
            earliest, latest = self._get_slice_range(sym)
            if earliest is None:
                full.append(sym)
            elif latest < to_date:
                incr.append((sym, latest))
            else:
                skip += 1

        logger.info(f"扩展至 {to_str}: 全量 {len(full)} 只 | 增量 {len(incr)} 只 | 已覆盖 {skip} 只")

        total = len(full) + len(incr)
        done = 0

        BATCH = 10
        for i in range(0, len(full), BATCH):
            batch = full[i:i + BATCH]
            clean_batch = [s.replace(".", "-") for s in batch]
            try:
                data = yf.download(clean_batch, start=START_DATE, end=to_str,
                                   auto_adjust=True, progress=False, group_by="ticker")
                if not data.empty:
                    for sym in batch:
                        self._save_slice(data, sym)
            except Exception as e:
                logger.warning(f"  批次失败: {e}")
                for sym in batch:
                    self._fetch_single(sym)
            done += len(batch)

        for sym, latest_str in incr:
            latest_dt = datetime.strptime(latest_str, "%Y%m%d")
            next_day = (latest_dt + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
            if next_day > to_str:
                done += 1
                continue
            for attempt in range(3):
                try:
                    time.sleep(random.uniform(0.5, 1.5))
                    data = yf.download(sym.replace(".", "-"), start=next_day, end=to_str,
                                       auto_adjust=True, progress=False)
                    if not data.empty:
                        fp = self._slice_path(sym)
                        sd = data.reset_index()
                        sd.columns = [c.lower() for c in sd.columns]
                        sd["symbol"] = sym
                        existing = pd.read_parquet(fp)
                        if "symbol" not in existing.columns:
                            existing["symbol"] = sym
                        sd = pd.concat([existing, sd], ignore_index=True)
                        sd["date"] = pd.to_datetime(sd["date"])
                        sd = sd.drop_duplicates(subset=["date"]).sort_values("date")
                        # 使用文件锁和原子写入
                        lock_file = os.path.join(LOCK_DIR, f"{sym}.lock")
                        lock = FileLock(lock_file, timeout=30)
                        try:
                            with lock:
                                tmp = fp + ".tmp"
                                sd.to_parquet(tmp, engine="pyarrow")
                                os.replace(tmp, fp)
                                self.manifest[sym] = {
                                    "earliest_date": sd["date"].min().strftime("%Y%m%d"),
                                    "latest_date": sd["date"].max().strftime("%Y%m%d")}
                        except Timeout:
                            logger.warning(f"  {sym} 获取文件锁超时（30秒），跳过")
                            continue
                    break
                except Exception as e:
                    wait_s = 2 ** attempt + random.uniform(1, 3)
                    logger.warning(f"  {sym} 第{attempt+1}次失败: {e}")
                    time.sleep(wait_s)
            done += 1

        self._save_manifest()
        self._merge()

    def update(self):
        symbols = self._get_symbols()
        if not symbols:
            return
        symbols = [s for s in symbols if s not in self.dead_set]
        today = datetime.now().strftime("%Y-%m-%d")
        need_update = [s for s in symbols if self._is_outdated(s, today)]
        if not need_update:
            logger.info("所有美股已是最新")
            return
        logger.info(f"需更新 {len(need_update)} 只")
        BATCH = 100
        for i in range(0, len(need_update), BATCH):
            batch = need_update[i:i + BATCH]
            clean_batch = [s.replace(".", "-") for s in batch]
            try:
                data = yf.download(clean_batch, period="5d", auto_adjust=True,
                                   progress=False, group_by="ticker")
                if not data.empty:
                    for sym in batch:
                        self._save_slice(data, sym)
            except Exception:
                logger.warning(f"批量下载失败，退回逐只拉取 ({len(batch)} 只)")
                for sym in batch:
                    self._fetch_single_recent(sym)
        self._save_manifest()
        self._merge()

    def _fetch_single_recent(self, sym):
        """拉取单只美股近期数据 (period='5d')，失败写入死信"""
        for attempt in range(3):
            try:
                time.sleep(random.uniform(0.5, 1.5))
                ticker = yf.Ticker(sym)
                hist = ticker.history(period="5d")
                if not hist.empty:
                    fp = self._slice_path(sym)
                    df = hist.reset_index()
                    df.columns = [c.lower() for c in df.columns]
                    df["symbol"] = sym
                    if os.path.exists(fp):
                        existing = pd.read_parquet(fp)
                        if "symbol" not in existing.columns:
                            existing["symbol"] = sym
                        df = pd.concat([existing, df], ignore_index=True)
                        df["date"] = pd.to_datetime(df["date"])
                        df = df.drop_duplicates(subset=["date"]).sort_values("date")
                    # 使用文件锁和原子写入
                    lock_file = os.path.join(LOCK_DIR, f"{sym}.lock")
                    lock = FileLock(lock_file, timeout=30)
                    try:
                        with lock:
                            tmp = fp + ".tmp"
                            df.to_parquet(tmp)
                            os.replace(tmp, fp)
                            self.manifest[sym] = {
                                "earliest_date": df["date"].min().strftime("%Y%m%d"),
                                "latest_date": df["date"].max().strftime("%Y%m%d")}
                            return True
                    except Timeout:
                        logger.warning(f"  {sym} 获取文件锁超时（30秒），跳过")
                        return False
            except Exception as e:
                wait_s = 2 ** attempt + random.uniform(1, 3)
                if attempt < 2:
                    logger.warning(f"  {sym} 第{attempt+1}次失败，{wait_s:.0f}秒后重试...")
                time.sleep(wait_s)
        logger.warning(f"  {sym} 拉取失败，写入死信")
        with open(self.dlq_file, "a") as f:
            f.write(sym + "\n")
        return False

    def _is_outdated(self, sym, today):
        _, latest = self._get_slice_range(sym)
        return latest is None or latest < today

    def _fetch_single(self, sym):
        """拉取单只美股，最多3次重试+指数退避，失败写入死信队列"""
        for attempt in range(3):
            try:
                time.sleep(random.uniform(0.5, 1.5))
                ticker = yf.Ticker(sym)
                hist = ticker.history(start=START_DATE)
                if not hist.empty:
                    fp = self._slice_path(sym)
                    df = hist.reset_index()
                    df.columns = [c.lower() for c in df.columns]
                    df["symbol"] = sym
                    # 使用文件锁和原子写入
                    lock_file = os.path.join(LOCK_DIR, f"{sym}.lock")
                    lock = FileLock(lock_file, timeout=30)
                    try:
                        with lock:
                            tmp = fp + ".tmp"
                            df.to_parquet(tmp)
                            os.replace(tmp, fp)
                            self.manifest[sym] = {
                                "earliest_date": df["date"].min().strftime("%Y%m%d"),
                                "latest_date": df["date"].max().strftime("%Y%m%d")
                            }
                            return True
                    except Timeout:
                        logger.warning(f"  {sym} 获取文件锁超时（30秒），跳过")
                        return False
            except Exception as e:
                wait_s = 2 ** attempt + random.uniform(1, 3)
                if attempt < 2:
                    logger.warning(f"  {sym} 第{attempt+1}次失败，{wait_s:.0f}秒后重试: {e}")
                time.sleep(wait_s)

        logger.warning(f"  {sym} 拉取失败（已重试3次），写入死信队列")
        with open(DLQ_FILE, "a", encoding="utf-8") as f:
            f.write(sym + "\n")
        self.dead_set.add(sym)
        return False

    def _save_slice(self, data, sym):
        clean_sym = sym.replace(".", "-")
        if clean_sym not in data.columns.get_level_values(0):
            return
        sd = data[clean_sym].dropna().reset_index()
        if sd.empty:
            return
        sd.columns = [c.lower() for c in sd.columns]
        sd["symbol"] = sym
        fp = self._slice_path(sym)
        if os.path.exists(fp):
            existing = pd.read_parquet(fp)
            # 补填 symbol（兼容首次运行缺失 symbol 列的情况）
            if "symbol" not in existing.columns:
                existing["symbol"] = sym
            existing["symbol"] = existing["symbol"].fillna(sym)
            sd = pd.concat([existing, sd], ignore_index=True)
            sd["date"] = pd.to_datetime(sd["date"])
            sd = sd.drop_duplicates(subset=["date"]).sort_values("date")

        # 使用文件锁和原子写入
        lock_file = os.path.join(LOCK_DIR, f"{sym}.lock")
        lock = FileLock(lock_file, timeout=30)
        try:
            with lock:
                tmp = fp + ".tmp"
                sd.to_parquet(tmp, engine="pyarrow")
                os.replace(tmp, fp)
                self.manifest[sym] = {
                    "earliest_date": sd["date"].min().strftime("%Y%m%d"),
                    "latest_date": sd["date"].max().strftime("%Y%m%d")
                }
        except Timeout:
            logger.warning(f"  {sym} 获取文件锁超时（30秒），跳过")

    def _get_slice_range(self, symbol):
        fp = self._slice_path(symbol)
        if not os.path.exists(fp):
            return None, None
        try:
            df = pd.read_parquet(fp)
            if df.empty or "date" not in df.columns:
                return None, None
            dates = pd.to_datetime(df["date"])
            return dates.min().strftime("%Y%m%d"), dates.max().strftime("%Y%m%d")
        except:
            return None, None

    def _merge(self):
        logger.info("合并美股切片 → US_Universe.parquet (DuckDB)...")
        slices_glob = os.path.join(SLICES_DIR, "*.parquet").replace("\\", "/")
        con = duckdb.connect()
        result = con.execute(f"""
            SELECT
                symbol AS symbol,
                CAST("date" AS DATE) AS "日期",
                CAST("open" AS DOUBLE) AS "开盘",
                CAST("close" AS DOUBLE) AS "收盘",
                CAST("high" AS DOUBLE) AS "最高",
                CAST("low" AS DOUBLE) AS "最低",
                CAST("volume" AS DOUBLE) AS "成交量",
                CAST("close" * "volume" AS DOUBLE) AS "成交额",
                CASE WHEN COUNT(*) OVER (
                    PARTITION BY symbol ORDER BY "date"
                    ROWS BETWEEN 19 PRECEDING AND CURRENT ROW
                ) >= 10
                THEN AVG(CAST("close" * "volume" AS DOUBLE)) OVER (
                    PARTITION BY symbol ORDER BY "date"
                    ROWS BETWEEN 19 PRECEDING AND CURRENT ROW
                ) END AS "MA20_成交额"
            FROM read_parquet('{slices_glob}', union_by_name=true)
            WHERE "date" IS NOT NULL
            ORDER BY symbol, "date"
        """)
        df = result.df()
        if df.empty:
            logger.error("无有效数据")
            return
        os.makedirs(os.path.dirname(UNIVERSE_PATH), exist_ok=True)
        df.to_parquet(UNIVERSE_PATH, engine="pyarrow")
        logger.info(f"US_Universe 已保存: {len(df)} 行, {df['symbol'].nunique()} 只")

if __name__ == "__main__":
    p = argparse.ArgumentParser(description="美股全市场爬虫 — yfinance")
    p.add_argument("--update", action="store_true", help="增量更新模式")
    p.add_argument("--extend-to", type=str, help="向后扩展到指定日期 YYYYMMDD")
    p.add_argument("--limit", type=int, help="限制股票数量（测试用）")
    args = p.parse_args()
    crawler = USMarketCrawler()
    if args.limit:
        symbols = crawler._get_symbols()[:args.limit]
        logger.info(f"测试模式: 仅爬取 {len(symbols)} 只")
        for sym in symbols:
            crawler._fetch_single(sym)
        crawler._save_manifest()
        crawler._merge()
    elif args.extend_to:
        crawler.extend(args.extend_to)
    elif args.update:
        crawler.update()
    else:
        crawler.build_full()
