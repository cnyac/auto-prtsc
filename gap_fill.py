"""P1: 缺口检测 + 自动补齐 — 扫描切片清单，从多源链填补缺失交易日"""
import datetime
import json
import os
import sys
import time
import logging
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

ROOT = os.path.dirname(os.path.abspath(__file__))

A_STOCK_MANIFEST = os.path.join(ROOT, "quant_data", "slice_manifest.json")
A_INDEX_MANIFEST = os.path.join(ROOT, "quant_data", "index_slice_manifest.json")
US_MANIFEST = os.path.join(ROOT, "quant_data", "us", "slice_manifest.json")
A_SLICES = os.path.join(ROOT, "quant_data", "slices")
A_INDEX_SLICES = os.path.join(ROOT, "quant_data", "index_slices")
US_SLICES = os.path.join(ROOT, "quant_data", "us", "slices")

from config import TUSHARE_TOKEN, XFINLINK_API_KEY
MAX_RETRIES = 2


def _last_trading_day():
    """最近一个已收盘的交易日 (YYYMMDD)"""
    now = datetime.datetime.now()
    d = now.date()
    if now.hour < 16:
        d -= datetime.timedelta(days=1)
    while d.weekday() >= 5:
        d -= datetime.timedelta(days=1)
    return d.strftime("%Y%m%d")


def _detect_gaps():
    """扫描3个清单，返回各市场缺口 {code: (latest_date, target_date)}"""
    target = _last_trading_day()
    gaps = {}

    for market, manifest_path, slices_dir in [
        ("a", A_STOCK_MANIFEST, A_SLICES),
        ("idx", A_INDEX_MANIFEST, A_INDEX_SLICES),
        ("us", US_MANIFEST, US_SLICES),
    ]:
        try:
            with open(manifest_path, "r", encoding="utf-8") as f:
                manifest = json.load(f)
        except Exception:
            continue
        market_gaps = {}
        for code, info in manifest.items():
            if info.get("latest_date", "") < target and os.path.exists(
                os.path.join(slices_dir, f"{code}.parquet")
            ):
                market_gaps[code] = (info["latest_date"], target)
        gaps[market] = market_gaps

    total = sum(len(v) for v in gaps.values())
    logger.info("缺口: A股 %d | 指数 %d | 美股 %d | 合计 %d",
                len(gaps.get("a", {})), len(gaps.get("idx", {})),
                len(gaps.get("us", {})), total)
    return gaps


# ---- A-share data fetchers (date range) ----

def _a_ts_to_code(code):
    """000001 → 000001.SZ"""
    return f"{code}.SH" if code.startswith("6") else f"{code}.SZ"


def _fetch_a_tushare(codes, start, end):
    """Tushare A股日线，按 code 批量获取"""
    import tushare as ts
    pro = ts.pro_api(TUSHARE_TOKEN)
    result = {}
    for code in codes:
        ts_code = _a_ts_to_code(code)
        for attempt in range(MAX_RETRIES):
            try:
                df = pro.daily(ts_code=ts_code, start_date=start, end_date=end)
                if df is not None and not df.empty:
                    df["trade_date"] = pd.to_datetime(df["trade_date"], format="%Y%m%d")
                    df = df.rename(columns={
                        "trade_date": "日期", "open": "开盘", "close": "收盘",
                        "high": "最高", "low": "最低", "vol": "成交量", "amount": "成交额"
                    })
                    df["成交量"] = df["成交量"] * 100
                    df["成交额"] = df["成交额"] * 1000
                    df["symbol"] = code
                    result[code] = df[["日期", "开盘", "收盘", "最高", "最低", "成交量", "成交额", "symbol"]]
                    break
            except Exception as e:
                if attempt < MAX_RETRIES - 1:
                    time.sleep(2 ** attempt + 1)
    return result


def _fetch_a_akshare(codes, start, end):
    """AKShare A股日线，逐只获取"""
    import akshare as ak
    result = {}
    for code in codes:
        try:
            # 不复权，与库内既有口径（Tushare 不复权）一致
            df = ak.stock_zh_a_hist(symbol=code, period="daily",
                                    start_date=start, end_date=end, adjust="")
            if df is not None and not df.empty:
                df["symbol"] = code
                result[code] = df
                time.sleep(0.3)
        except Exception:
            pass
    return result


def _fetch_a_baostock(codes, start, end):
    """Baostock A股日线，逐只查询"""
    import baostock as bs
    bs.login()
    result = {}
    s = f"{start[:4]}-{start[4:6]}-{start[6:8]}"
    e = f"{end[:4]}-{end[4:6]}-{end[6:8]}"
    for code in codes:
        prefix = "sh" if code.startswith(("6", "9")) else "sz"
        sym = f"{prefix}.{code}"
        try:
            rs = bs.query_history_k_data_plus(
                sym, "date,open,close,high,low,volume,amount",
                start_date=s, end_date=e, frequency="d", adjustflag="3")
            if rs.error_code != '0':
                continue
            rows = []
            while rs.next():
                rows.append(rs.get_row_data())
            if rows:
                df = pd.DataFrame(rows, columns=["日期", "开盘", "收盘", "最高", "最低", "成交量", "成交额"])
                df["symbol"] = code
                result[code] = df
        except Exception:
            pass
    bs.logout()
    return result


# ---- US data fetchers (date range) ----

def _fetch_us_tushare(tickers, start, end):
    """Tushare 美股日线，逐只获取"""
    import tushare as ts
    pro = ts.pro_api(TUSHARE_TOKEN)
    result = {}
    for tkr in tickers:
        try:
            df = pro.us_daily(ts_code=tkr, start_date=start, end_date=end)
            if df is not None and not df.empty:
                df = df.rename(columns={"ts_code": "ticker", "trade_date": "date", "vol": "volume"})
                df["date"] = pd.to_datetime(df["date"], format="%Y%m%d")
                result[tkr] = df[["ticker", "date", "open", "high", "low", "close", "volume"]]
        except Exception:
            pass
    return result


def _fetch_us_xfinlink(tickers, start, end):
    """xfinlink 美股日线，单批最多50只"""
    try:
        import xfinlink as xfl
    except ImportError:
        logger.warning("xfinlink 未安装，跳过")
        return {}
    xfl.set_api_key(XFINLINK_API_KEY)
    result = {}
    s = f"{start[:4]}-{start[4:6]}-{start[6:8]}"
    e = f"{end[:4]}-{end[4:6]}-{end[6:8]}"
    for i in range(0, len(tickers), 50):
        batch = tickers[i:i + 50]
        try:
            df = xfl.prices(batch, start=s, end=e,
                           fields=["open", "high", "low", "close", "volume"])
            if not df.empty:
                for tkr in batch:
                    td = df[df["ticker"] == tkr]
                    if not td.empty:
                        result[tkr] = td
        except Exception:
            pass
        if i + 50 < len(tickers):
            time.sleep(0.5)
    return result


def _fetch_us_yfinance(tickers, start, end):
    """yfinance 美股日线，逐只下载"""
    import yfinance as yf
    result = {}
    s = f"{start[:4]}-{start[4:6]}-{start[6:8]}"
    e = f"{end[:4]}-{end[4:6]}-{end[6:8]}"
    for tkr in tickers:
        for attempt in range(MAX_RETRIES):
            try:
                clean = tkr.replace(".", "-")
                data = yf.download(clean, start=s, end=e, auto_adjust=True,
                                   progress=False)
                if not data.empty:
                    data = data.reset_index()
                    data.columns = [c.lower() for c in data.columns]
                    data["ticker"] = tkr
                    keep = [c for c in ["ticker", "date", "open", "high", "low", "close", "volume"]
                            if c in data.columns]
                    result[tkr] = data[keep]
                    break
            except Exception:
                if attempt < MAX_RETRIES - 1:
                    time.sleep(2 ** attempt + 2)
    return result


def _fetch_us_akshare(tickers, start, end):
    """AKShare 新浪源美股日线 — 逐只获取，无需 VPN"""
    try:
        import akshare as ak
    except ImportError:
        logger.warning("akshare 未安装，跳过")
        return {}
    result = {}
    for i, tkr in enumerate(tickers):
        try:
            raw = ak.stock_us_daily(symbol=tkr, adjust="qfq")
            if raw is None or raw.empty:
                continue
            df = pd.DataFrame({
                "date": pd.to_datetime(raw["date"].values),
                "open": raw["open"].values.astype(float),
                "high": raw["high"].values.astype(float),
                "low": raw["low"].values.astype(float),
                "close": raw["close"].values.astype(float),
                "volume": raw["volume"].values.astype(float),
                "ticker": tkr,
            })
            # Filter to requested date range
            s_dt = pd.to_datetime(f"{start[:4]}-{start[4:6]}-{start[6:8]}")
            e_dt = pd.to_datetime(f"{end[:4]}-{end[4:6]}-{end[6:8]}")
            df = df[(df["date"] >= s_dt) & (df["date"] <= e_dt)]
            if not df.empty:
                result[tkr] = df
            if (i + 1) % 10 == 0:
                time.sleep(0.5)
        except Exception:
            pass
    return result


# ---- Slice & manifest helpers ----

def _append_to_slice(code, new_df, slices_dir, date_col="日期"):
    """将 new_df 追加合并到切片 parquet"""
    fp = os.path.join(slices_dir, f"{code}.parquet")
    try:
        existing = pd.read_parquet(fp)
        combined = pd.concat([existing, new_df], ignore_index=True)
        combined[date_col] = pd.to_datetime(combined[date_col])
        combined = combined.drop_duplicates(subset=[date_col]).sort_values(date_col)
        tmp = fp + ".tmp"
        combined.to_parquet(tmp, engine="pyarrow", compression="snappy")
        os.replace(tmp, fp)
        return True
    except Exception as e:
        logger.warning("%s 写入失败: %s", code, str(e)[:60])
        return False


def _update_manifest(manifest_path, code, new_latest):
    """更新单个 symbol 的 latest_date"""
    try:
        with open(manifest_path, "r", encoding="utf-8") as f:
            m = json.load(f)
        if code in m:
            m[code]["latest_date"] = new_latest
            with open(manifest_path, "w", encoding="utf-8") as f:
                json.dump(m, f, indent=2)
    except Exception as e:
        logger.warning("清单更新失败 %s: %s", code, str(e)[:60])


# ---- Main ----

def fill_gaps():
    """缺口检测 → 多源链补齐 → 写入切片 + 更新清单"""
    gaps = _detect_gaps()
    if not any(gaps.values()):
        logger.info("无缺口")
        return

    # --- A股 ---
    a_codes = list(gaps.get("a", {}).keys())
    if a_codes:
        _, target = next(iter(gaps["a"].values()))
        first_latest = min(info[0] for info in gaps["a"].values())
        logger.info("A股缺口: %d 只, %s → %s", len(a_codes), first_latest, target)

        filled = _fetch_a_tushare(a_codes, first_latest, target)
        remaining = [c for c in a_codes if c not in filled]
        if remaining:
            logger.info("Tushare 补 %d, 剩余 %d 降至 AKShare", len(filled), len(remaining))
            f2 = _fetch_a_akshare(remaining, first_latest, target)
            filled.update(f2)
            remaining = [c for c in remaining if c not in f2]
        if remaining:
            f3 = _fetch_a_baostock(remaining, first_latest, target)
            filled.update(f3)
            remaining = [c for c in remaining if c not in f3]

        for code, df in filled.items():
            if _append_to_slice(code, df, A_SLICES, "日期"):
                latest = pd.to_datetime(df["日期"]).max().strftime("%Y%m%d")
                _update_manifest(A_STOCK_MANIFEST, code, latest)
        logger.info("A股补齐: %d/%d", len(filled), len(a_codes))
        if remaining:
            logger.warning("A股 %d 只无法补齐: %s", len(remaining), remaining[:5])

    # --- A股指数 ---
    idx_codes = list(gaps.get("idx", {}).keys())
    if idx_codes:
        _, target = next(iter(gaps["idx"].values()))
        first_latest = min(info[0] for info in gaps["idx"].values())
        # 从 "sz399001" 提取纯代码
        bare_map = {c[2:]: c for c in idx_codes}
        logger.info("指数缺口: %d 只, %s → %s", len(idx_codes), first_latest, target)

        filled = _fetch_a_tushare(list(bare_map.keys()), first_latest, target)
        idx_filled = {}
        for bare, df in filled.items():
            sym = bare_map.get(bare)
            if sym:
                idx_filled[sym] = df
        for sym, df in idx_filled.items():
            if _append_to_slice(sym, df, A_INDEX_SLICES, "日期"):
                latest = pd.to_datetime(df["日期"]).max().strftime("%Y%m%d")
                _update_manifest(A_INDEX_MANIFEST, sym, latest)
        logger.info("指数补齐: %d/%d", len(idx_filled), len(idx_codes))

    # --- 美股 ---
    us_codes = list(gaps.get("us", {}).keys())
    if us_codes:
        _, target = next(iter(gaps["us"].values()))
        first_latest = min(info[0] for info in gaps["us"].values())
        logger.info("美股缺口: %d 只, %s → %s", len(us_codes), first_latest, target)

        filled = _fetch_us_tushare(us_codes, first_latest, target)
        remaining = [c for c in us_codes if c not in filled]
        if remaining:
            f2 = _fetch_us_xfinlink(remaining, first_latest, target)
            filled.update(f2)
            remaining = [c for c in remaining if c not in f2]
        if remaining:
            f3 = _fetch_us_yfinance(remaining, first_latest, target)
            filled.update(f3)
            remaining = [c for c in remaining if c not in f3]
        if remaining:
            f4 = _fetch_us_akshare(remaining, first_latest, target)
            filled.update(f4)
            remaining = [c for c in remaining if c not in f4]

        for tkr, df in filled.items():
            if _append_to_slice(tkr, df, US_SLICES, "date"):
                latest = pd.to_datetime(df["date"]).max().strftime("%Y%m%d")
                _update_manifest(US_MANIFEST, tkr, latest)
        logger.info("美股补齐: %d/%d", len(filled), len(us_codes))
        if remaining:
            logger.warning("美股 %d 只无法补齐: %s", len(remaining), remaining[:5])

    logger.info("缺口填充完成")


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="P1: 缺口检测与自动补齐")
    p.add_argument("--dry-run", action="store_true", help="仅检测，不写入")
    args = p.parse_args()
    if args.dry_run:
        gaps = _detect_gaps()
        for market, codes in gaps.items():
            if codes:
                print(f"\n{market}:")
                for code, (since, to) in list(codes.items())[:10]:
                    print(f"  {code}: {since} → {to}")
                if len(codes) > 10:
                    print(f"  ... 共 {len(codes)} 只")
    else:
        fill_gaps()
