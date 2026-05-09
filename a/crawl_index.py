"""A股指数爬虫 — 下载沪深市场指数日线数据，存入切片（AKShare + Tushare 双源补齐）"""
import akshare as ak
import tushare as ts
import pandas as pd
import os, sys, time, random, json, argparse, logging, re

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import TUSHARE_TOKEN

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE_DIR)
INDEX_SLICES_DIR = os.path.join(ROOT, "quant_data", "index_slices")
MANIFEST_PATH = os.path.join(ROOT, "quant_data", "index_slice_manifest.json")
DLQ_FILE = os.path.join(ROOT, "quant_data", "index_failed_dead_letters.txt")


def get_index_list():
    """获取沪深市场指数列表 — AKShare 主力 + Tushare 补齐 398/980/931 系列
    返回 (indices, akshare_ok) — akshare_ok 为 False 时后续应跳过 AKShare 下载"""
    indices = []
    seen = set()
    akshare_ok = False

    # —— 主力源：AKShare 中证指数 （000/399） ——
    try:
        logger.info("获取中证指数列表 (AKShare)...")
        df = ak.index_all_cni()
        codes = df.iloc[:, 0].astype(str)
        names = df.iloc[:, 1].astype(str)

        for c, n in zip(codes, names):
            if c.startswith(("000", "399")):
                prefix = "sh" if c.startswith("0") else "sz"
                symbol = f"{prefix}{c}"
                if symbol not in seen:
                    seen.add(symbol)
                    indices.append({"symbol": symbol, "code": c, "name": str(n).strip()})
        akshare_ok = True
        logger.info(f"  AKShare: {len(indices)} 只沪深指数")
    except Exception as e:
        logger.warning(f"AKShare 获取指数列表失败: {e}，全部使用 Tushare")

    # —— 补充源：Tushare SZSE + SSE 补齐（覆盖 980/398/931 系列 + 上证 000 系列） ——
    try:
        logger.info("获取指数列表 (Tushare SZSE + SSE)...")
        pro = ts.pro_api(TUSHARE_TOKEN)
        added = 0
        for market in ("SZSE", "SSE"):
            try:
                df_mkt = pro.index_basic(market=market)
                for _, r in df_mkt.iterrows():
                    code = r["ts_code"].replace(".SZ", "").replace(".SH", "")
                    if not re.match(r"^\d{6}$", code):
                        continue
                    prefix = "sh" if code.startswith("0") else "sz"
                    symbol = f"{prefix}{code}"
                    if symbol not in seen:
                        seen.add(symbol)
                        name = str(r.get("name", "")).strip()
                        indices.append({"symbol": symbol, "code": code, "name": name})
                        added += 1
            except Exception as e:
                logger.warning(f"  Tushare {market} 失败: {e}")
        logger.info(f"  Tushare 补齐: {added} 只 (SZSE+SSE)")
    except Exception as e:
        logger.warning(f"Tushare 获取指数列表失败: {e}")

    logger.info(f"共 {len(indices)} 只指数（含双源）")
    return indices, akshare_ok


def download_index_daily(symbol, max_retries=3):
    """下载单只指数日线 via 腾讯源，返回 DataFrame (columns: date,open,close,high,low,amount)"""
    for attempt in range(max_retries):
        try:
            time.sleep(random.uniform(1.5, 3.0))
            df = ak.stock_zh_index_daily_tx(symbol=symbol)
            if df is not None and not df.empty:
                return df
            logger.warning(f"  {symbol} 返回空数据 (尝试 {attempt+1})")
        except Exception as e:
            wait = 2 ** attempt + random.uniform(3, 8)
            if attempt < max_retries - 1:
                logger.warning(f"  {symbol} 失败 (尝试 {attempt+1}): {str(e)[:60]}，{wait:.0f}s后重试")
            time.sleep(wait)
    return None


def download_index_daily_tushare(symbol, max_retries=3):
    """下载单只指数日线 via Tushare，返回 DataFrame (columns: date,open,close,high,low,amount)"""
    code = symbol.replace("sh", "").replace("sz", "")
    suffix = ".SH" if symbol.startswith("sh") else ".SZ"
    ts_code = f"{code}{suffix}"
    pro = ts.pro_api(TUSHARE_TOKEN)
    for attempt in range(max_retries):
        try:
            time.sleep(random.uniform(0.3, 0.8))
            df = pro.index_daily(ts_code=ts_code)
            if df is not None and not df.empty:
                df = df.rename(columns={
                    "trade_date": "date",
                    "vol": "volume",
                })
                df["date"] = pd.to_datetime(df["date"], format="%Y%m%d")
                df = df.sort_values("date")
                return df[["date", "open", "close", "high", "low", "amount"]]
            logger.warning(f"  {symbol} Tushare 返回空数据 (尝试 {attempt+1})")
        except Exception as e:
            wait = 2 ** attempt + random.uniform(1, 3)
            if attempt < max_retries - 1:
                logger.warning(f"  {symbol} Tushare 失败 (尝试 {attempt+1}): {str(e)[:60]}，{wait:.0f}s后重试")
            time.sleep(wait)
    return None


def save_to_slice(symbol, df):
    """将指数日线转换为股票切片格式并保存"""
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
    return out


def crawl_indices(limit=None, start_from=None):
    """主流程：获取列表 → 逐只下载 → 保存切片 → 生成 manifest"""
    os.makedirs(INDEX_SLICES_DIR, exist_ok=True)

    dead_set = set()
    if os.path.exists(DLQ_FILE):
        with open(DLQ_FILE, "r", encoding="utf-8") as f:
            dead_set = {line.strip() for line in f}

    manifest = {}
    if os.path.exists(MANIFEST_PATH):
        try:
            with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
                manifest = json.load(f)
        except Exception:
            pass

    indices, akshare_ok = get_index_list()
    indices = [i for i in indices if i["symbol"] not in dead_set]

    pending = []
    skipped = 0
    for idx in indices:
        if idx["symbol"] in manifest:
            skipped += 1
        else:
            pending.append(idx)

    logger.info(f"需下载: {len(pending)} | 已是最新: {skipped} | 死亡: {len(dead_set)}")

    if start_from:
        for i, idx in enumerate(pending):
            if idx["symbol"] == start_from:
                pending = pending[i:]
                break
        logger.info(f"从 {start_from} 继续，剩余 {len(pending)} 只")

    if limit:
        pending = pending[:limit]
        logger.info(f"限制数量: {limit}")

    success = 0
    for i, idx in enumerate(pending):
        sym = idx["symbol"]
        name = idx["name"]
        logger.info(f"[{i+1}/{len(pending)}] {sym} {name}")

        # 优先 AKShare 腾讯源，失败则用 Tushare（AKShare 列表失败则直接走 Tushare）
        df = None
        if akshare_ok:
            df = download_index_daily(sym)
        if df is None:
            if akshare_ok:
                logger.info(f"  {sym} AKShare 失败，尝试 Tushare...")
            df = download_index_daily_tushare(sym)
        if df is None:
            logger.warning(f"  {sym} 双源下载均失败，写入死信")
            with open(DLQ_FILE, "a", encoding="utf-8") as f:
                f.write(sym + "\n")
            continue

        slice_df = save_to_slice(sym, df)
        dates = pd.to_datetime(slice_df["日期"])
        manifest[sym] = {
            "code": idx["code"],
            "name": name,
            "earliest_date": dates.min().strftime("%Y%m%d"),
            "latest_date": dates.max().strftime("%Y%m%d"),
        }
        success += 1

        if success % 10 == 0:
            with open(MANIFEST_PATH, "w", encoding="utf-8") as f:
                json.dump(manifest, f, indent=2, ensure_ascii=False)

    with open(MANIFEST_PATH, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)

    logger.info(f"完成: 成功 {success}/{len(pending)}")
    return manifest


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="A股指数爬虫")
    p.add_argument("--limit", type=int, help="限制下载数量（测试用）")
    p.add_argument("--start-from", help="从指定 symbol 继续（断点续传）")
    args = p.parse_args()

    manifest = crawl_indices(limit=args.limit, start_from=args.start_from)
    total = len(manifest)
    names = [f"{v['code']} {v['name']}" for v in manifest.values()]
    print(f"\n已下载 {total} 只指数:")
    for n in names[:20]:
        print(f"  {n}")
    if total > 20:
        print(f"  ... 共 {total} 只")
