"""A 股 ETF 日线三源取数（Tushare 主 / 腾讯快照 备 / akshare 兜底）。

单位约定（与 docs/数据口径.md 一致）：
  - 成交量统一为 股
  - 成交额统一为 元

公共代码格式：用户级 code 形如 "SH510050" / "SZ159995"（大写前缀 + 6 位数字）。
各源转换在本文件内部完成，调用方只用统一格式。
"""
import os
import sys
import datetime
import pandas as pd

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE_DIR)
sys.path.insert(0, ROOT)

from config import TUSHARE_TOKEN


def _to_ts_code(code):
    """SH510050 -> 510050.SH"""
    return f"{code[2:]}.{code[:2]}"


def _to_tencent_sym(code):
    """SH510050 -> sh510050"""
    return code[:2].lower() + code[2:]


# ---------- Tushare ----------

def fetch_range_tushare(code, start_date, end_date):
    """Tushare fund_daily 区间数据 → DataFrame 或 None。
    vol 单位 手 → 股 (*100)，amount 单位 千元 → 元 (*1000)。
    """
    import tushare as ts
    try:
        pro = ts.pro_api(TUSHARE_TOKEN)
        s = start_date.replace("-", "")
        e = end_date.replace("-", "")
        df = pro.fund_daily(ts_code=_to_ts_code(code), start_date=s, end_date=e)
        if df is None or df.empty:
            return None
        rows = []
        for _, r in df.iterrows():
            close = float(r["close"])
            if close == 0:
                continue
            rows.append({
                "日期": pd.to_datetime(str(r["trade_date"])),
                "开盘": float(r["open"]),
                "收盘": close,
                "最高": float(r["high"]),
                "最低": float(r["low"]),
                "成交量": float(r["vol"]) * 100,
                "成交额": float(r["amount"]) * 1000,
                "symbol": code,
            })
        return pd.DataFrame(rows) if rows else None
    except Exception as e:
        print(f"  [etf_fetch] Tushare 失败 ({code}): {str(e)[:100]}")
        return None


# ---------- 腾讯财经（盘中/盘后快照单日，个股/指数/ETF 通用） ----------

def _to_tencent_sym_generic(code, kind="stock"):
    """通用符号转换：
    - 已带 sh/sz 前缀（如指数 sh000001）→ 原样使用
    - 6/9 开头 → sh 前缀；其余 → sz 前缀
    - ETF 走 SH510050 这种大写前缀格式（沿用 _to_tencent_sym）
    """
    if kind == "etf":
        return _to_tencent_sym(code)
    if code.endswith(".CNI"):
        # 国证指数在腾讯挂深市命名（sz980018），但只收录了其中一部分，缺的由东财兜底
        return f"sz{code[:6]}"
    if code.startswith(("sh", "sz")):
        return code
    return f"sh{code}" if code.startswith(("6", "9")) else f"sz{code}"


def fetch_snapshot_tencent_raw(code, kind="stock"):
    """腾讯财经实时快照 → dict 或 None（个股/指数/ETF 通用底层实现）。

    kind: "stock"（个股）/ "index"（指数）/ "etf"（ETF）—决定符号格式与单位换算。
    单位换算（对齐 docs/数据口径.md）：
      - 个股/ETF：vol × 100 (手→股)，amount × 10000 (万元→元)
      - 指数：vol 保持手（不转换），amount × 10 (万元→千元，对齐指数切片 Tushare 原值约定)
    腾讯字段：[3]=现价 [4]=昨收 [5]=今开 [30]=时间(YYYYMMDDHHMMSS) [33]=最高 [34]=最低 [36]=成交量(手) [37]=成交额(万元)
    """
    import urllib.request, time
    sym = _to_tencent_sym_generic(code, kind)
    url = f"http://qt.gtimg.cn/q={sym}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    text = ""
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=6) as resp:
                text = resp.read().decode("gbk", errors="replace")
            if text and "~" in text:
                break
        except Exception as e:
            if attempt == 2:
                print(f"  [tencent_snapshot] 失败 ({code}, {kind}): {str(e)[:100]}")
                return None
            time.sleep(0.5)
    try:
        parts = text.split("~")
        if len(parts) < 38:
            return None
        close = float(parts[3]) if parts[3] else 0
        if close == 0:
            return None
        prev_close = float(parts[4]) if parts[4] else 0
        open_p = float(parts[5]) if parts[5] else close
        high = float(parts[33]) if parts[33] else close
        low = float(parts[34]) if parts[34] else close
        vol_raw = float(parts[36]) if parts[36] else 0    # 手
        amt_raw = float(parts[37]) if parts[37] else 0    # 万元
        if kind == "index":
            vol = vol_raw               # 手，不转换（对齐指数切片约定）
            amt = amt_raw * 10          # 万元 → 千元
        else:
            vol = vol_raw * 100         # 手 → 股
            amt = amt_raw * 10000       # 万元 → 元
        # 腾讯日期时间字段在 parts[30] (格式 YYYYMMDDHHMMSS)
        raw_ts = parts[30] if len(parts) > 30 and parts[30] else ""
        date_str = raw_ts[:8] if raw_ts else datetime.datetime.now().strftime("%Y%m%d")
        return {
            "日期": pd.to_datetime(date_str),
            "date_str": date_str,
            "timestamp": raw_ts,
            "开盘": open_p, "收盘": close, "昨收": prev_close,
            "最高": high, "最低": low,
            "成交量": vol, "成交额": amt,
            "symbol": code,
        }
    except Exception as e:
        print(f"  [tencent_snapshot] 失败 ({code}, {kind}): {str(e)[:100]}")
        return None


def _to_eastmoney_secids(code):
    """指数 code → 东财 secid 候选（按优先级）。0=深市/国证 1=沪市 2=中证。
    sh/sz 前缀的中证系列（sh930651 等）真身在中证命名空间，故交易所之后追加 2。"""
    num = code[-6:] if code.startswith(("sh", "sz")) else code[:6]
    if code.endswith(".CNI"):
        return [f"0.{num}"]
    if code.endswith(".CSI"):
        return [f"2.{num}"]
    return [f"{1 if code.startswith('sh') else 0}.{num}", f"2.{num}"]


def fetch_snapshot_eastmoney_index(code):
    """东财指数实时快照 → 与 fetch_snapshot_tencent_raw(kind="index") 同构的 dict 或 None。

    用于腾讯未收录的指数：绝大部分国证 .CNI、中证 .CSI、sh930xxx。
    单位：f5 成交量=手（与腾讯同值，不转换），f6 成交额=元 → ÷1000 对齐指数切片的千元。
    东财对连续请求会直接断开连接，故失败重试一次。
    """
    import json
    import time
    import urllib.request
    secids = ",".join(_to_eastmoney_secids(code))
    url = ("https://push2.eastmoney.com/api/qt/ulist.np/get?fltt=2"
           f"&secids={secids}&fields=f2,f5,f6,f15,f16,f17,f18,f124")
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"})
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read())
            diff = (data.get("data") or {}).get("diff") or []
            if not diff:
                return None
            r = diff[0]  # 按候选优先级取第一个存在的
            close, prev_close = r["f2"], r["f18"]
            # 停牌/未开盘时价格字段为 "-"
            if not isinstance(close, (int, float)) or close == 0:
                return None
            ts = datetime.datetime.fromtimestamp(
                r["f124"], datetime.timezone(datetime.timedelta(hours=8)))
            raw_ts = ts.strftime("%Y%m%d%H%M%S")
            num = lambda v, d: float(v) if isinstance(v, (int, float)) else d
            return {
                "日期": pd.to_datetime(raw_ts[:8]),
                "date_str": raw_ts[:8],
                "timestamp": raw_ts,
                "开盘": num(r["f17"], close), "收盘": float(close),
                "昨收": num(prev_close, 0),
                "最高": num(r["f15"], close), "最低": num(r["f16"], close),
                "成交量": num(r["f5"], 0), "成交额": num(r["f6"], 0) / 1000,
                "symbol": code,
            }
        except Exception as e:
            print(f"  [eastmoney_snapshot] 失败 ({code}, 第{attempt + 1}次): {str(e)[:100]}")
            time.sleep(0.5)
    return None


def fetch_index_snapshot(code):
    """指数盘中快照：腾讯优先，未收录（返回空）时回落东财。中证 .CSI 腾讯全无，直接走东财。"""
    if not code.endswith(".CSI"):
        snap = fetch_snapshot_tencent_raw(code, kind="index")
        if snap is not None:
            return snap
    return fetch_snapshot_eastmoney_index(code)


def fetch_snapshot_tencent(code):
    """腾讯财经实时快照 → 单日 dict 或 None（ETF 专用，向后兼容原签名）。
    返回字段与切片一致；用于盘中/盘后无 Tushare 数据时的兜底。
    vol = 成交手数 × 100 (转为股)，amount = 成交额万元 × 10000 (转为元)。
    """
    snap = fetch_snapshot_tencent_raw(code, kind="etf")
    if snap is None:
        return None
    return {
        "日期": snap["日期"],
        "开盘": snap["开盘"], "收盘": snap["收盘"],
        "最高": snap["最高"], "最低": snap["最低"],
        "成交量": snap["成交量"], "成交额": snap["成交额"],
        "昨收": snap["昨收"],
        "symbol": snap["symbol"],
    }


# ---------- akshare 兜底 ----------

def fetch_range_akshare(code, start_date, end_date):
    """akshare fund_etf_hist_em 区间数据 → DataFrame 或 None。
    akshare 返回的 ETF 历史：成交量单位 手，成交额单位 元。需 vol×100，amount 不变。
    """
    import akshare as ak
    try:
        # akshare 入参不含前缀
        sym = code[2:]
        df = ak.fund_etf_hist_em(symbol=sym, period="daily",
                                 start_date=start_date.replace("-", ""),
                                 end_date=end_date.replace("-", ""),
                                 adjust="")
        if df is None or df.empty:
            return None
        rows = []
        for _, r in df.iterrows():
            close = float(r.get("收盘", 0))
            if close == 0:
                continue
            rows.append({
                "日期": pd.to_datetime(str(r.get("日期", ""))),
                "开盘": float(r.get("开盘", close)),
                "收盘": close,
                "最高": float(r.get("最高", close)),
                "最低": float(r.get("最低", close)),
                "成交量": float(r.get("成交量", 0)) * 100,   # 手 → 股
                "成交额": float(r.get("成交额", 0)),         # 已是元
                "symbol": code,
            })
        return pd.DataFrame(rows) if rows else None
    except Exception as e:
        print(f"  [etf_fetch] akshare 失败 ({code}): {str(e)[:100]}")
        return None


def fetch_range_multi(code, start_date, end_date):
    """三源兜底取区间数据：Tushare → akshare → (区间无法用腾讯，仅当日快照)。
    返回 (DataFrame, source_name) 或 (None, None)。
    """
    for fn, name in [
        (lambda: fetch_range_tushare(code, start_date, end_date), "Tushare"),
        (lambda: fetch_range_akshare(code, start_date, end_date), "akshare"),
    ]:
        df = fn()
        if df is not None and not df.empty:
            return df, name
    return None, None
