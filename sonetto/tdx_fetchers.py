"""通达信 TdxQuant 取数适配层（Phase 1）。

职责：把 tqcenter 的 get_market_data 输出，归一成与现有 Tushare 切片
**逐列一致**的 DataFrame，供 tdx_db/ 全量重铸使用。

隔离边界（重要）：
- 本模块只读 TdxQuant、只产出标准化 DataFrame，不写任何现有库。
- 写盘逻辑在 scripts/tdx/tdx_backfill.py，只写 tdx_db/。
- 与现有 a/update.py / etf_fetchers.py 完全独立，互不 import。

已由 Phase 0 探针验证的事实（见 memory/tdx-integration-phase0）：
- SDK 在 D:/tdx/PYPlugins/user，跨目录 import 可用
- 返回 dict{字段: DataFrame}，DataFrame index=日期、columns=代码
- 字段全 float64：Open/High/Low/Close/Volume/Amount/ForwardFactor/VolInStock
- 单位：Volume=股（直接用）、Amount=万元（×10000→元）
- 复权：dividend_type='none' 取不复权（与现有库 1:1 吻合）
- 必须传显式 end_time（end_time='' + count=-1 只返 1 根）
"""
import os
import sys
import json
import numpy as np
import pandas as pd

from sonetto.storage_io import atomic_write_json as _atomic_write_json
from sonetto.storage_io import atomic_write_parquet as _atomic_write_parquet


def atomic_write_parquet(df, path, **kwargs):
    """写同目录 .tmp 临时文件 + os.replace 原子改名（同目录保证跨卷非原子的坑不会踩到）。"""
    _atomic_write_parquet(path, df, **kwargs)


def atomic_write_json(obj, path, **kwargs):
    """json.dump 的原子版本：写 .tmp + os.replace。"""
    _atomic_write_json(path, obj, **kwargs)

# ---- tqcenter 接入（跨目录 import）----
_TQ_DIR = os.environ.get("TDX_PYPLUGINS_USER", r"D:\tdx\PYPlugins\user")
_tq = None  # 模块级单例


def _ensure_tq():
    """懒初始化 tqcenter，返回 tq 句柄。失败抛异常由调用方处理。"""
    global _tq
    if _tq is not None:
        return _tq
    if _TQ_DIR not in sys.path:
        sys.path.insert(0, _TQ_DIR)
    from tqcenter import tq  # noqa
    tq.initialize(__file__)
    _tq = tq
    return _tq


# ---- 现有切片列规格（逐列复刻，顺序/名称/dtype 均对齐）----
SLICE_COLUMNS = ["日期", "股票代码", "开盘", "收盘", "最高", "最低",
                 "成交量", "成交额", "振幅", "涨跌幅", "涨跌额", "换手率", "symbol"]

AMOUNT_WANYUAN_TO_YUAN = 10000.0  # TDX 成交额 万元 → 元


def is_us_non_tdx(code):
    """美股中 TDX 没有的符号（yfinance 原生指数 ^xxx、期货 xx=F）→ 应走现有源回退。"""
    code = str(code)
    return code.startswith("^") or "=" in code


def to_tdx_code(name, market="A"):
    """切片裸名 → TdxQuant 代码格式（已由探针验证）。

    A股个股（裸码）：6→.SH，0/3→.SZ，4/8/9→.BJ
    A股指数（sh000001/sz399006）：strip 前缀 + .SH/.SZ
    国证指数（980016.CNI）：原样返回
    A股ETF（SH510050/SZ159915）：strip 前缀 + .SH/.SZ
    美股（AAPL）：加 .US（^指数/=F期货 由 is_us_non_tdx 拦截走回退）
    """
    name = str(name).strip()
    if market == "US":
        return f"{name}.US"
    if "." in name:           # 已带后缀（国证 980016.CNI）原样返回
        return name
    low = name.lower()
    if low[:2] in ("sh", "sz") and name[2:].isdigit():   # sh/SH/sz/SZ 前缀（指数+ETF）
        return f"{name[2:]}.{name[:2].upper()}"
    c = name[0]               # 裸 6 位个股
    if c == "6":
        suf = "SH"
    elif c in ("0", "3"):
        suf = "SZ"
    elif c in ("4", "8", "9"):
        suf = "BJ"
    else:
        suf = "SH"            # 兜底
    return f"{name}.{suf}"


# 各 (market, kind) 的目标 schema（与现有切片一致）
INDEX_ETF_COLUMNS = ["日期", "开盘", "收盘", "最高", "最低", "成交量", "成交额", "symbol"]
US_COLUMNS = ["date", "open", "high", "low", "close", "volume", "symbol"]


def target_columns(market, kind):
    if market == "US":
        return US_COLUMNS
    if kind in ("index", "etf"):
        return INDEX_ETF_COLUMNS
    return SLICE_COLUMNS


def _fetch_raw(tdx_code, start, end, period="1d"):
    """取单只 TDX 标的 → 中性 DataFrame[日期,Open,High,Low,Close,Volume,Amount(元)]；无数据返回 None。

    period: '1d' 日线 / '1w' 周线（tqcenter get_market_data valid_periods 均支持）。
    """
    tq = _ensure_tq()
    # 前复权(front)：与现有库 qfq 口径一致（已验证 A股 front==现有 qfq）；
    # 必须 end=今天，使前复权锚定最新价（否则历史值随 end_time 漂移）。
    # 注意：TDX 对美股不做复权（none/front/back 相同 = 原始名义价），美股不可用 front 对齐。
    d = tq.get_market_data(
        field_list=[], stock_list=[tdx_code], period=period,
        start_time=start, end_time=end, count=-1,
        dividend_type="front", fill_data=True,
    )
    if not d or "Close" not in d or tdx_code not in d["Close"].columns:
        return None

    def col(field):
        if field in d and tdx_code in d[field].columns:
            return pd.to_numeric(d[field][tdx_code], errors="coerce")
        return pd.Series(index=d["Close"].index, dtype="float64")

    close = col("Close")
    if close.dropna().empty:
        return None
    raw = pd.DataFrame({
        "日期": pd.to_datetime(close.index).astype("datetime64[ns]"),
        "Open": col("Open").values,
        "High": col("High").values,
        "Low": col("Low").values,
        "Close": close.values,
        "Volume": col("Volume").values,                          # 股，直接用
        "Amount": (col("Amount") * AMOUNT_WANYUAN_TO_YUAN).values,  # 万元→元
    })
    return raw.dropna(subset=["Close"]).reset_index(drop=True)


def _shape_a_stock(raw, bare):
    """→ A股个股 13 列 Chinese schema。"""
    nan = np.nan
    out = pd.DataFrame({
        "日期": raw["日期"], "股票代码": str(bare),
        "开盘": raw["Open"], "收盘": raw["Close"], "最高": raw["High"], "最低": raw["Low"],
        "成交量": raw["Volume"], "成交额": raw["Amount"],
        "振幅": nan, "涨跌幅": nan, "涨跌额": nan, "换手率": nan,  # 留空（引擎不依赖）
        "symbol": str(bare),
    }, columns=SLICE_COLUMNS)
    out["股票代码"] = out["股票代码"].astype(str)
    out["symbol"] = out["symbol"].astype(str)
    for c in ["开盘", "收盘", "最高", "最低", "成交量", "成交额", "振幅", "涨跌幅", "涨跌额", "换手率"]:
        out[c] = out[c].astype("float64")
    return out


def _shape_a_index_etf(raw, bare):
    """→ A股指数/ETF 8 列 Chinese schema。"""
    out = pd.DataFrame({
        "日期": raw["日期"],
        "开盘": raw["Open"], "收盘": raw["Close"], "最高": raw["High"], "最低": raw["Low"],
        "成交量": raw["Volume"], "成交额": raw["Amount"],
        "symbol": str(bare),
    }, columns=INDEX_ETF_COLUMNS)
    out["symbol"] = out["symbol"].astype(str)
    for c in ["开盘", "收盘", "最高", "最低", "成交量", "成交额"]:
        out[c] = out[c].astype("float64")
    return out


def _shape_us(raw, ticker):
    """→ 美股 7 列 English schema（无 amount；build 用 union_by_name 只取这些列）。"""
    out = pd.DataFrame({
        "date": raw["日期"],
        "open": raw["Open"], "high": raw["High"], "low": raw["Low"], "close": raw["Close"],
        "volume": raw["Volume"], "symbol": str(ticker),
    }, columns=US_COLUMNS)
    out["symbol"] = out["symbol"].astype(str)
    for c in ["open", "high", "low", "close", "volume"]:
        out[c] = out[c].astype("float64")
    return out


def refresh_daily_cache(name, market="A"):
    """让客户端从通达信服务器补拉这只标的的日K 缓存（tq.refresh_kline，只取行情）。
    「盘后数据下载」只覆盖股票与常用指数，国证/深证细分指数本地日线可停在数月前，
    TQ 取数就只返回当天一根；刷新后即可取到完整区间（2026-09-25 实测 sz399299）。"""
    tq = _ensure_tq()
    return '"ErrorId":"0"' in str(tq.refresh_kline([to_tdx_code(name, market)], "1d"))


def fetch_daily(name, start="20100101", end=None, market="A", kind="stock"):
    """取单只标的日线（不复权），按 (market,kind) 输出对应 schema。

    name: 切片裸名（A股个股 '000001'、指数 'sh000001'/'980016.CNI'、ETF 'SH510050'、美股 'AAPL'）
    无数据返回带正确列的空 DataFrame，调用方据此判失败/回退。
    """
    if end is None:
        end = pd.Timestamp.today().strftime("%Y%m%d")
    code = to_tdx_code(name, market)
    raw = _fetch_raw(code, start, end)
    if raw is None or raw.empty:
        return pd.DataFrame(columns=target_columns(market, kind))
    if market == "US":
        return _shape_us(raw, name)
    if kind in ("index", "etf"):
        return _shape_a_index_etf(raw, name)
    return _shape_a_stock(raw, name)


def fetch_stock_daily(bare_code, start="20100101", end=None, market="A"):
    """兼容包装：A股个股 13 列。"""
    return fetch_daily(bare_code, start=start, end=end, market=market, kind="stock")


def fetch_weekly(name, start="20100101", end=None, market="A", kind="stock"):
    """取单只 A 股标的周K（TDX 原生 period='1w'，非日线拼接）。

    契约（跨周期匹配「周K目标→日K库」）：个股/指数统一输出 8 列指数 schema
    `日期,开盘,收盘,最高,最低,成交量,成交额,symbol`。
    复权/单位与日线同口径：个股前复权（front，end=今天防锚点漂移）、
    Volume=股、Amount=万元→元（由 _fetch_raw 统一转换）。
    周中取数会返回当周未完成的部分周K——照常输出，未完成周的排除由匹配层负责。
    美股无周线管道（kind/market 仅接受 A 股 stock/index）。
    """
    if market != "A" or kind not in ("stock", "index"):
        raise ValueError(f"fetch_weekly 仅支持 A 股 stock/index（got market={market}, kind={kind}）")
    if end is None:
        end = pd.Timestamp.today().strftime("%Y%m%d")
    code = to_tdx_code(name, market)
    raw = _fetch_raw(code, start, end, period="1w")
    if raw is None or raw.empty:
        return pd.DataFrame(columns=INDEX_ETF_COLUMNS)
    return _shape_a_index_etf(raw, name)
