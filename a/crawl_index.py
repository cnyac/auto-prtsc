"""A股指数扩池 — 从 Tushare 指数列表里找出库中还没有的沪深指数，拉全量历史存成切片（纯 Tushare）。

只收 index_basic 的 SSE / SZSE 两个命名空间；国证 .CNI、中证 .CSI 的扩池范围待定
（见 docs/数据待办.md 第 8 条），按需单独补，不在这里批量拉。
已在 manifest 里的指数一律跳过 —— 日常续更归 a/update.py，这里只负责"新增"。

单位沿用指数切片约定：成交量/成交额 = Tushare 原值（手/千元），不做转换。
"""
import os, sys, time, json, argparse, logging

import pandas as pd
import tushare as ts

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import TUSHARE_TOKEN
from sonetto.storage_io import atomic_write_json
from a.update import INDEX_SLICES_DIR, INDEX_MANIFEST_PATH, _write_a_slice

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

DLQ_FILE = os.path.join(os.path.dirname(INDEX_SLICES_DIR), "index_failed_dead_letters.txt")
TS_ROW_LIMIT = 8000   # pro.index_daily 单次最多返回的行数，达到即说明被截断，需往前翻页
THROTTLE_SEC = 0.12   # 与 a/update.py 指数区间查询一致的节流

_SUFFIX_TO_PREFIX = {"SH": "sh", "SZ": "sz"}


def get_index_list(pro):
    """Tushare index_basic 的 SSE + SZSE 指数 → [{symbol, code, ts_code, name}]。
    切片前缀按 ts_code 后缀定（.SH→sh / .SZ→sz），不按代码首位猜。
    例外：深交所列表里 98xxxx 是国证指数，切片名统一用 `.CNI`（docs/运行护栏.md「指数切片命名」：
    通达信只认这个形式；其中 980016/17/18/22/27/30 在 Tushare 只挂在 .SZ 下，库里早以 .CNI 存在，
    按 sz 前缀命名会重复建一份错名切片）。取数仍用原 ts_code。"""
    indices, seen = [], set()
    for market in ("SSE", "SZSE"):
        df = pro.index_basic(market=market, fields="ts_code,name")
        for r in df.itertuples():
            code, suffix = r.ts_code.split(".")
            prefix = _SUFFIX_TO_PREFIX.get(suffix)
            if prefix is None or not (len(code) == 6 and code.isdigit()):
                continue
            symbol = f"{code}.CNI" if suffix == "SZ" and code.startswith("98") else prefix + code
            if symbol not in seen:
                seen.add(symbol)
                indices.append({"symbol": symbol, "code": code, "ts_code": r.ts_code,
                                "name": str(r.name).strip()})
        logger.info(f"  Tushare {market}: 累计 {len(indices)} 只")
    return indices


def fetch_full_history(pro, ts_code, symbol):
    """按 ts_code 精确取全量日线（不走 .CSI 兜底，免得给新切片造"sh 前缀却是中证"的错名）。
    超过单次行数上限时按 end_date 往前翻页拼齐。返回切片格式 DataFrame 或 None。"""
    frames, end = [], None
    while True:
        time.sleep(THROTTLE_SEC)
        df = pro.index_daily(ts_code=ts_code, **({"end_date": end} if end else {}))
        if df is None or df.empty:
            break
        frames.append(df)
        if len(df) < TS_ROW_LIMIT:
            break
        earliest = pd.to_datetime(df["trade_date"].min(), format="%Y%m%d")
        end = (earliest - pd.Timedelta(days=1)).strftime("%Y%m%d")
    if not frames:
        return None
    df = pd.concat(frames, ignore_index=True).drop_duplicates(subset=["trade_date"])
    df = df[df["close"].astype(float) != 0]
    if df.empty:
        return None
    return pd.DataFrame({
        "日期": pd.to_datetime(df["trade_date"].astype(str), format="%Y%m%d"),
        "开盘": df["open"].astype(float), "收盘": df["close"].astype(float),
        "最高": df["high"].astype(float), "最低": df["low"].astype(float),
        "成交量": df["vol"].astype(float), "成交额": df["amount"].astype(float),
        "symbol": symbol,
    })


def _set_manifest_meta(symbol, code, name):
    """_write_a_slice 只同步日期；新条目的 code/name 在这里补上。"""
    with open(INDEX_MANIFEST_PATH, "r", encoding="utf-8") as f:
        manifest = json.load(f)
    manifest.setdefault(symbol, {}).update({"code": code, "name": name})
    atomic_write_json(INDEX_MANIFEST_PATH, manifest, indent=2, ensure_ascii=False)


def crawl_indices(limit=None, dry_run=False):
    pro = ts.pro_api(TUSHARE_TOKEN)
    dead_set = set()
    if os.path.exists(DLQ_FILE):
        with open(DLQ_FILE, "r", encoding="utf-8") as f:
            dead_set = {line.strip() for line in f}
    manifest = {}
    if os.path.exists(INDEX_MANIFEST_PATH):
        with open(INDEX_MANIFEST_PATH, "r", encoding="utf-8") as f:
            manifest = json.load(f)

    # 按裸 6 位代码判重：库里同一指数可能是历史遗留的另一种命名（如 sz980001 vs 980001.CNI），
    # 只比文件名会重复建一份。
    have = {k[2:] if k[:2] in ("sh", "sz") else k.split(".")[0] for k in manifest if k != "_meta"}
    have |= {s[2:] if s[:2] in ("sh", "sz") else s.split(".")[0] for s in dead_set}
    indices = get_index_list(pro)
    pending = [i for i in indices if i["code"] not in have]
    logger.info(f"列表 {len(indices)} 只 | 库中已有 {len(indices) - len(pending)} 只（含死信 {len(dead_set)}）| 待新增 {len(pending)} 只")
    if limit:
        pending = pending[:limit]
    if dry_run:
        for idx in pending:
            print(f"  {idx['symbol']}  {idx['name']}")
        return 0

    success = 0
    for i, idx in enumerate(pending, 1):
        sym = idx["symbol"]
        logger.info(f"[{i}/{len(pending)}] {sym} {idx['name']}")
        try:
            df = fetch_full_history(pro, idx["ts_code"], sym)
            if df is None:
                raise ValueError("Tushare 无行情")
            _write_a_slice(os.path.join(INDEX_SLICES_DIR, f"{sym}.parquet"), None, df,
                           symbol=sym, is_index=True)
            _set_manifest_meta(sym, idx["code"], idx["name"])
            success += 1
        except Exception as e:
            logger.warning(f"  {sym} 失败，写入死信: {str(e)[:80]}")
            with open(DLQ_FILE, "a", encoding="utf-8") as f:
                f.write(sym + "\n")
    logger.info(f"完成: 新增 {success}/{len(pending)}")
    return success


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="A股指数扩池（Tushare SSE+SZSE）")
    p.add_argument("--limit", type=int, help="只处理前 N 只（测试用）")
    p.add_argument("--dry-run", action="store_true", help="只列出待新增的指数，不下载")
    args = p.parse_args()
    crawl_indices(limit=args.limit, dry_run=args.dry_run)
