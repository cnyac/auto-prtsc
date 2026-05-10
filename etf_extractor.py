"""
ETF成分股提取模块 — 独立于Flask的纯数据逻辑，可单独测试。
支持A股ETF（东方财富PCF + akshare）和美股ETF（FMP API + yfinance备用）。
"""

import json
import time
import os
from urllib.request import urlopen, Request
from urllib.error import URLError

# ---- 常量 ----
EM_PCF_URL = "https://fundf10.eastmoney.com/pcf/pcfjson/{code}.json"
from config import FMP_API_KEY
FMP_ETF_HOLDINGS_URL = "https://financialmodelingprep.com/stable/etf/holdings?symbol={symbol}&apikey=" + FMP_API_KEY
REQUEST_TIMEOUT = 10
MAX_RETRIES = 1
ETF_CACHE_TTL = 604800  # 7天缓存
AKSHARE_MIN_INTERVAL = 1.5  # akshare / 东方财富调用最小间隔（秒），防止IP被封
ROOT_DIR = os.path.dirname(os.path.abspath(__file__))

_last_call = 0
_call_lock = __import__('threading').Lock()

def _rate_limit():
    """确保两次网络调用间隔至少 AKSHARE_MIN_INTERVAL 秒。"""
    global _last_call
    with _call_lock:
        elapsed = time.time() - _last_call
        if elapsed < AKSHARE_MIN_INTERVAL:
            time.sleep(AKSHARE_MIN_INTERVAL - elapsed)
        _last_call = time.time()

def _etf_cache_dir(market):
    d = os.path.join(ROOT_DIR, "a" if market == "A" else "us", "etf_cache")
    os.makedirs(d, exist_ok=True)
    return d

# 常用美股ETF列表（用于搜索和验证）
POPULAR_US_ETFS = [
    {"code": "SPY",  "name": "SPDR S&P 500 ETF Trust",       "category": "大盘股"},
    {"code": "IVV",  "name": "iShares Core S&P 500 ETF",     "category": "大盘股"},
    {"code": "VOO",  "name": "Vanguard S&P 500 ETF",         "category": "大盘股"},
    {"code": "QQQ",  "name": "Invesco QQQ Trust",            "category": "科技股"},
    {"code": "IWM",  "name": "iShares Russell 2000 ETF",     "category": "小盘股"},
    {"code": "DIA",  "name": "SPDR Dow Jones ETF Trust",     "category": "大盘股"},
    {"code": "XLF",  "name": "Financial Select Sector SPDR", "category": "金融"},
    {"code": "XLK",  "name": "Technology Select Sector SPDR","category": "科技"},
    {"code": "XLE",  "name": "Energy Select Sector SPDR",    "category": "能源"},
    {"code": "XLV",  "name": "Health Care Select Sector SPDR","category": "医疗"},
    {"code": "XLY",  "name": "Consumer Discretionary SPDR",  "category": "消费"},
    {"code": "XLI",  "name": "Industrial Select Sector SPDR","category": "工业"},
    {"code": "GLD",  "name": "SPDR Gold Trust",              "category": "贵金属"},
    {"code": "TLT",  "name": "iShares 20+ Year Treasury Bond","category": "债券"},
    {"code": "EEM",  "name": "iShares MSCI Emerging Markets","category": "新兴市场"},
    {"code": "EFA",  "name": "iShares MSCI EAFE ETF",        "category": "国际市场"},
    {"code": "VTI",  "name": "Vanguard Total Stock Market",  "category": "全市场"},
    {"code": "BND",  "name": "Vanguard Total Bond Market",   "category": "债券"},
    {"code": "VWO",  "name": "Vanguard FTSE Emerging Markets","category": "新兴市场"},
    {"code": "VNQ",  "name": "Vanguard Real Estate ETF",     "category": "房地产"},
    {"code": "ARKK", "name": "ARK Innovation ETF",           "category": "科技创新"},
    {"code": "SOXX", "name": "iShares Semiconductor ETF",    "category": "半导体"},
    {"code": "SMH",  "name": "VanEck Semiconductor ETF",     "category": "半导体"},
    {"code": "IBB",  "name": "iShares Biotechnology ETF",    "category": "生物科技"},
    {"code": "XBI",  "name": "SPDR Biotech ETF",             "category": "生物科技"},
    {"code": "VGT",  "name": "Vanguard Information Tech ETF","category": "科技"},
    {"code": "VIG",  "name": "Vanguard Dividend Appreciation","category": "红利"},
    {"code": "VTV",  "name": "Vanguard Value ETF",            "category": "价值股"},
    {"code": "VUG",  "name": "Vanguard Growth ETF",           "category": "成长股"},
    {"code": "VT",   "name": "Vanguard Total World Stock ETF","category": "全球市场"},
    {"code": "BNDX", "name": "Vanguard Total Intl Bond ETF",  "category": "国际债券"},
    {"code": "AGG",  "name": "iShares Core US Aggregate Bond","category": "债券"},
    {"code": "LQD",  "name": "iShares iBoxx Inv Grade Corp Bd","category": "公司债"},
    {"code": "HYG",  "name": "iShares iBoxx High Yield Corp Bd","category": "高收益债"},
    {"code": "SCHD", "name": "Schwab US Dividend Equity ETF", "category": "红利"},
    {"code": "JEPI", "name": "JPMorgan Equity Premium Income","category": "收益型"},
    {"code": "RSP",  "name": "Invesco S&P 500 Equal Weight",  "category": "大盘股"},
    {"code": "MDY",  "name": "SPDR S&P MidCap 400 ETF",       "category": "中盘股"},
    {"code": "IJR",  "name": "iShares Core S&P Small-Cap ETF","category": "小盘股"},
    {"code": "IWF",  "name": "iShares Russell 1000 Growth",   "category": "成长股"},
    {"code": "IWD",  "name": "iShares Russell 1000 Value",    "category": "价值股"},
    {"code": "XLP",  "name": "Consumer Staples Select SPDR",  "category": "消费"},
    {"code": "XLU",  "name": "Utilities Select Sector SPDR",  "category": "公用事业"},
    {"code": "XLB",  "name": "Materials Select Sector SPDR",  "category": "原材料"},
    {"code": "XLRE", "name": "Real Estate Select Sector SPDR","category": "房地产"},
    {"code": "XLC",  "name": "Communication Services SPDR",   "category": "通信"},
    {"code": "KRE",  "name": "SPDR S&P Regional Banking ETF", "category": "银行"},
    {"code": "GDX",  "name": "VanEck Gold Miners ETF",        "category": "矿业"},
    {"code": "SLV",  "name": "iShares Silver Trust",          "category": "贵金属"},
    {"code": "USO",  "name": "United States Oil Fund",        "category": "能源"},
    {"code": "UNG",  "name": "United States Natural Gas Fund","category": "能源"},
]

RETRY_DELAYS = [2, 4, 8]

def _yf_retry(func):
    """yfinance 调用重试包装，处理限流。"""
    last_err = None
    for i, delay in enumerate(RETRY_DELAYS):
        try:
            return func()
        except Exception as e:
            last_err = str(e)
            if "Rate limited" in last_err or "Too Many Requests" in last_err:
                if i < len(RETRY_DELAYS) - 1:
                    import time
                    time.sleep(delay)
                    continue
    raise Exception(last_err or "yfinance 调用失败")


# ---- ETF 成分股本地缓存 ----

def _etf_cache_path(etf_code, market):
    return os.path.join(_etf_cache_dir(market), f"{etf_code.strip().upper()}.json")

def _etf_cache_get(etf_code, market):
    path = _etf_cache_path(etf_code, market)
    if not os.path.exists(path):
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        age = time.time() - data.get("cached_at", 0)
        if age < ETF_CACHE_TTL:
            return data["stocks"]
    except Exception:
        pass
    return None

def _etf_cache_set(etf_code, stocks, market):
    path = _etf_cache_path(etf_code, market)
    data = {"cached_at": time.time(), "etf_code": etf_code.strip().upper(), "stocks": stocks}
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _http_get_json(url):
    _rate_limit()
    last_err = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            req = Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
                body = resp.read().decode("utf-8")
                return json.loads(body), None
        except (URLError, json.JSONDecodeError, OSError, ValueError) as e:
            last_err = str(e)
            if attempt < MAX_RETRIES:
                time.sleep(1)
    return None, last_err


# ==================== A股ETF ====================

def search_a_share_etfs(query):
    try:
        _rate_limit()
        import akshare as ak
        df = ak.fund_etf_spot_em()
        results = []
        q_lower = query.lower().strip()
        for _, row in df.iterrows():
            code = str(row.get("代码", "")).strip()
            name = str(row.get("名称", "")).strip()
            if not code or not name:
                continue
            if q_lower in code.lower() or q_lower in name.lower():
                results.append({
                    "code": code,
                    "name": name,
                    "price": str(row.get("最新价", "")),
                    "type": str(row.get("类型", "")),
                })
        results.sort(key=lambda x: (0 if x["code"].startswith(query) else 1, x["code"]))
        return results[:30], None
    except ImportError:
        return [], "akshare 未安装"
    except Exception as e:
        return [], str(e)


def fetch_a_share_etf_constituents(etf_code, bypass_cache=False):
    code = etf_code.strip()

    if not bypass_cache:
        cached = _etf_cache_get(code, "A")
        if cached is not None:
            return cached, None

    data, err = _http_get_json(EM_PCF_URL.format(code=code))
    if data is not None:
        try:
            stocks = _parse_eastmoney_pcf(data, code)
            if stocks:
                _etf_cache_set(code, stocks, "A")
                return stocks, None
        except Exception:
            pass

    stocks, fallback_err = _fetch_akshare_holdings(code)
    if stocks:
        _etf_cache_set(code, stocks, "A")
        return stocks, None

    combined_err = f"PCF和akshare均获取失败。PCF: {err or '无'}；季报: {fallback_err or '无'}"
    return [], combined_err


def _parse_eastmoney_pcf(data, etf_code):
    stocks = []
    fund_info = data.get("fundinfo", data)
    pcf_list = fund_info.get("pcfList", fund_info.get("list", []))

    if not pcf_list:
        return []

    total_mkt_val = 0
    raws = []
    for item in pcf_list:
        code = str(item.get("code", item.get("证券代码", ""))).strip()
        name = str(item.get("name", item.get("证券简称", ""))).strip()
        mkt_val_str = str(item.get("mktVal", item.get("市值", "0"))).replace(",", "")

        if not code or len(code) < 5:
            continue

        try:
            mkt_val = float(mkt_val_str)
        except (ValueError, TypeError):
            mkt_val = 0

        raws.append({"code": code, "name": name, "mkt_val": mkt_val})
        total_mkt_val += mkt_val

    if not raws:
        return []

    for r in raws:
        weight = round(r["mkt_val"] / total_mkt_val * 100, 2) if total_mkt_val > 0 else 0
        stocks.append({
            "code": r["code"],
            "name": r["name"],
            "weight": weight,
            "market": "A",
        })

    stocks.sort(key=lambda x: x["weight"], reverse=True)
    return stocks


def _fetch_akshare_holdings(etf_code):
    try:
        _rate_limit()
        import akshare as ak
        import datetime
        year = str(datetime.date.today().year)
        df = ak.fund_portfolio_hold_em(symbol=etf_code, date=year)
        if df is None or df.empty:
            return [], "无季报数据"

        stocks = []
        for _, row in df.iterrows():
            code = str(row.get("股票代码", "")).strip()
            name = str(row.get("股票名称", "")).strip()
            weight_str = str(row.get("占净值比例", row.get("weight", "0"))).replace("%", "").strip()
            try:
                weight = float(weight_str)
            except (ValueError, TypeError):
                weight = 0

            if not code or len(code) < 5:
                continue

            stocks.append({
                "code": code,
                "name": name,
                "weight": round(weight, 2),
                "market": "A",
            })

        stocks.sort(key=lambda x: x["weight"], reverse=True)
        return stocks, None
    except ImportError:
        return [], "akshare 未安装"
    except Exception as e:
        return [], str(e)


# ==================== 美股ETF ====================

def search_us_etfs(query):
    q = query.strip().upper()
    results = []

    for etf in POPULAR_US_ETFS:
        if q in etf["code"].upper() or q.lower() in etf["name"].lower():
            results.append({
                "code": etf["code"],
                "name": etf["name"],
                "category": etf["category"],
            })

    if not results and q and 1 <= len(q) <= 6:
        info = _validate_us_ticker(q)
        if info:
            results.append(info)

    return results[:30], None


def _validate_us_ticker(ticker):
    try:
        import yfinance as yf
        def _call():
            t = yf.Ticker(ticker.strip().upper())
            info = t.info
            if not info or info.get("quoteType", "") == "":
                raise ValueError("invalid ticker")
            name = info.get("longName") or info.get("shortName") or ticker
            category = info.get("category") or info.get("quoteType", "")
            return {"code": ticker.strip().upper(), "name": name, "category": category}
        return _yf_retry(_call)
    except Exception:
        return None


def fetch_us_etf_constituents(ticker, bypass_cache=False):
    code = ticker.strip().upper()

    if not bypass_cache:
        cached = _etf_cache_get(code, "US")
        if cached is not None:
            return cached, None

    import concurrent.futures
    import threading

    result = [None, None]
    done = threading.Event()

    def _fetch():
        stocks, err = _fetch_fmp_etf(code)
        if stocks:
            result[0], result[1] = stocks, None
            done.set()
            return
        fmp_err = err
        stocks, err = _fetch_yf_etf(code)
        if stocks:
            result[0], result[1] = stocks, None
        else:
            result[0], result[1] = [], f"FMP: {fmp_err}; yfinance: {err}"
        done.set()

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(_fetch)
        try:
            future.result(timeout=45)
        except concurrent.futures.TimeoutError:
            done.wait(0.5)
            if result[0]:
                return result[0], "部分结果（数据源超时）"
            return [], "ETF数据获取超时（45s），请稍后重试"

    if result[0] and done.is_set():
        _etf_cache_set(code, result[0], "US")
    return result[0] or [], result[1]


def _fetch_fmp_etf(code):
    """通过 FMP API 获取 ETF 成分股。"""
    try:
        data, err = _http_get_json(FMP_ETF_HOLDINGS_URL.format(symbol=code))
        if data is None:
            return [], err
        if not isinstance(data, list) or len(data) == 0:
            return [], "无持仓数据"
        stocks = []
        for item in data:
            asset = str(item.get("asset", "")).strip()
            name = str(item.get("name", "")).strip()
            pct = item.get("weightPercentage", 0)
            try:
                weight = float(pct)
            except (ValueError, TypeError):
                weight = 0
            if not asset:
                continue
            stocks.append({
                "code": asset,
                "name": name or asset,
                "weight": round(weight, 2),
                "market": "US",
            })
        stocks.sort(key=lambda x: x["weight"], reverse=True)
        return stocks, None
    except Exception as e:
        return [], str(e)


def _fetch_yf_etf(code):
    """yfinance 备用 ETF 成分股提取。"""
    try:
        import yfinance as yf

        def _call():
            t = yf.Ticker(code)
            funds = t.funds_data
            if funds is None:
                raise ValueError("无法获取该ETF的基金数据")
            top = funds.top_holdings
            if top is None or (hasattr(top, 'empty') and top.empty):
                raise ValueError("该ETF暂无公开持仓数据")
            stocks = []
            for _, row in top.iterrows():
                sym = str(row.get("symbol", "")).strip()
                name = str(row.get("holdingName", "")).strip()
                pct = row.get("holdingPercent", 0)
                try:
                    weight = float(pct)
                except (ValueError, TypeError):
                    weight = 0
                if not sym:
                    continue
                stocks.append({
                    "code": sym,
                    "name": name or sym,
                    "weight": round(weight, 2),
                    "market": "US",
                })
            stocks.sort(key=lambda x: x["weight"], reverse=True)
            return stocks

        return _yf_retry(_call), None

    except ImportError:
        return [], "请先安装 yfinance: pip install yfinance"
    except Exception as e:
        return [], str(e)


# ==================== 统一接口 ====================

def fetch_etf_constituents(etf_code, market, bypass_cache=False):
    if market == "A":
        return fetch_a_share_etf_constituents(etf_code, bypass_cache=bypass_cache)
    elif market == "US":
        return fetch_us_etf_constituents(etf_code, bypass_cache=bypass_cache)
    else:
        return [], f"不支持的市场类型: {market}"
