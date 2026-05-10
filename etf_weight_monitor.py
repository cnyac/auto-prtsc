"""
ETF权重每日监控模块 — 独立于形态匹配主流程。
每日采集A股/美股主流ETF前10大权重股，存储历史，检测异常，生成HTML报告。

数据源优先级（A股）:
  1. 东方财富 EM PCF（主要来源）
  2. akshare 季报持仓（兜底）
"""

import os
import datetime
import json
import time
from urllib.request import urlopen, Request
from urllib.error import URLError

import pandas as pd

from etf_extractor import fetch_us_etf_constituents

EM_PCF_URL = "https://fundf10.eastmoney.com/pcf/pcfjson/{code}.json"
REQUEST_TIMEOUT = 10
_AKSHARE_MIN_INTERVAL = 1.5
_last_call = 0
_call_lock = __import__('threading').Lock()


def _rate_limit():
    global _last_call
    with _call_lock:
        elapsed = time.time() - _last_call
        if elapsed < _AKSHARE_MIN_INTERVAL:
            time.sleep(_AKSHARE_MIN_INTERVAL - elapsed)
        _last_call = time.time()


def _http_get_json(url):
    _rate_limit()
    last_err = None
    for attempt in range(2):
        try:
            req = Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
                body = resp.read().decode("utf-8")
                return json.loads(body), None
        except (URLError, json.JSONDecodeError, OSError, ValueError) as e:
            last_err = str(e)
            if attempt == 0:
                time.sleep(1)
    return None, last_err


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
        stocks.append({"code": r["code"], "name": r["name"], "weight": weight, "market": "A"})
    stocks.sort(key=lambda x: x["weight"], reverse=True)
    return stocks

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
WEIGHTS_DIR = os.path.join(ROOT_DIR, "quant_data", "etf_weights")
REPORTS_DIR = os.path.join(ROOT_DIR, "etf_weight_reports")

ANOMALY_WEIGHT_THRESHOLD = 1.5  # pct-point absolute weight change
ANOMALY_RANK_THRESHOLD = 3      # rank position shift

TRACKED_ETFS = {
    "A": [
        # 宽基
        "510050", "510210", "510150", "159949", "159845",
        # 债券（通常无股票持仓，报告显示"无持仓数据"）
        "511090", "511260", "511270",
        # 金融
        "512800", "512070", "159841", "512200",
        # 科技/信息
        "512720", "515880", "159995", "562500", "159732",
        # 消费
        "512690", "159766", "159869",
        # 医药/医疗
        "159929", "159883", "159647",
        # 新能源/能源
        "516160", "516390", "515790", "516110", "515220", "159981",
        # 工业/农业
        "512680", "515210", "516950", "159825",
        # 原材料/贵金属
        "518880", "516780", "159870",
        # 跨境/港股
        "513300", "159920",
        # LOF（商品类，通常无股票持仓）
        "501018",
    ],
    "US": [
        # 宽基
        "VTI", "VOO", "QQQ", "IWM",
        # 债券/货币/波动率（通常无股票持仓）
        "TLT", "VGIT", "UUP", "VIXY",
        # 科技
        "SMH", "IGV", "BOTZ", "ARKX",
        # 汽车/交通/国防
        "DRIV", "JETS", "ITA",
        # 医疗/金融
        "XLV", "IAI", "KIE", "FTXO",
        # 消费/零售
        "XLP", "PEJ", "RTH", "PBJ", "XRT",
        # 公用/基建
        "XLU", "PAVE", "XHB",
        # 能源/贵金属（商品类）
        "XLE", "UCO", "GLD", "GDX",
        # 主题/加密（通常无传统股票持仓）
        "BUZZ", "IBIT", "ETHA",
    ],
}

ETF_NAMES = {
    "510050": "上证50ETF",      "510210": "上证指数ETF",    "510150": "消费ETF",
    "159949": "创业板50ETF",    "159845": "中证1000ETF",
    "511090": "30年国债ETF",    "511260": "十年国债ETF",    "511270": "10年地方债ETF",
    "512800": "银行ETF",        "512070": "证券保险ETF",    "159841": "证券ETF",
    "512200": "房地产ETF",
    "512720": "计算机ETF",      "515880": "通信ETF",        "159995": "芯片ETF",
    "562500": "机器人ETF",      "159732": "消费电子ETF",
    "512690": "酒ETF",          "159766": "旅游ETF",        "159869": "游戏ETF",
    "159929": "医药ETF",        "159883": "医疗器械ETF",    "159647": "中药ETF",
    "516160": "新能源ETF",      "516390": "新能源汽车ETF",  "515790": "光伏ETF",
    "516110": "汽车ETF",        "515220": "煤炭ETF",        "159981": "能源化工ETF",
    "512680": "军工ETF",        "515210": "钢铁ETF",        "516950": "基建ETF",
    "159825": "农业ETF",
    "518880": "黄金ETF",        "516780": "稀土ETF",        "159870": "化工ETF",
    "513300": "纳斯达克ETF",    "159920": "恒生ETF",        "501018": "南方原油LOF",
    "VTI": "全市场ETF",         "VOO": "标普500",           "QQQ": "纳斯达克100",
    "IWM": "罗素2000",
    "TLT": "20年国债",          "VGIT": "3-10年国债",       "UUP": "美元做多",
    "VIXY": "VIX期货",
    "SMH": "半导体",            "IGV": "科技软件",          "BOTZ": "机器人AI",
    "ARKX": "太空国防",
    "DRIV": "电动汽车",         "JETS": "航空",             "ITA": "美国国防",
    "XLV": "医疗保健",          "IAI": "投资服务",          "KIE": "保险",
    "FTXO": "智能银行",
    "XLP": "必需消费",          "PEJ": "休闲娱乐",          "RTH": "零售25",
    "PBJ": "食品饮料",          "XRT": "标普零售",
    "XLU": "公用事业",          "PAVE": "基础设施",         "XHB": "房屋建筑",
    "XLE": "能源",              "UCO": "原油两倍",          "GLD": "黄金",
    "GDX": "黄金矿业",
    "BUZZ": "情绪ETF",          "IBIT": "比特币",           "ETHA": "以太币",
}


# ==================== 存储层 ====================

def _db_path(code, market):
    return os.path.join(WEIGHTS_DIR, f"{market}_{code}.parquet")


def _db_append(code, market, date_str, top10):
    """将当日top10写入parquet，幂等（已有当日数据则跳过）。"""
    path = _db_path(code, market)
    rows = [{"date": date_str, "rank": r["rank"], "code": r["code"],
              "name": r["name"], "weight": r["weight"]} for r in top10]
    new_df = pd.DataFrame(rows)

    if os.path.exists(path):
        existing = pd.read_parquet(path)
        if date_str in set(existing["date"]):
            return
        combined = pd.concat([existing, new_df], ignore_index=True)
    else:
        combined = new_df

    combined = combined.sort_values(["date", "rank"]).reset_index(drop=True)
    tmp = path + ".tmp"
    combined.to_parquet(tmp, engine="pyarrow")
    os.replace(tmp, path)


def _db_get_prev(code, market, date_str):
    """返回date_str之前最近一天的持仓列表，没有则返回None。"""
    path = _db_path(code, market)
    if not os.path.exists(path):
        return None
    df = pd.read_parquet(path)
    prev_dates = sorted(d for d in df["date"].unique() if d < date_str)
    if not prev_dates:
        return None
    prev_date = prev_dates[-1]
    rows = df[df["date"] == prev_date].sort_values("rank")
    return rows.to_dict("records")


def _db_get_history(code, market, n=7):
    """返回最近n天的DataFrame，没有则返回None。"""
    path = _db_path(code, market)
    if not os.path.exists(path):
        return None
    df = pd.read_parquet(path)
    if df.empty:
        return None
    recent_dates = sorted(df["date"].unique())[-n:]
    return df[df["date"].isin(recent_dates)].sort_values(["date", "rank"])


# ==================== 数据采集 ====================

def _fetch_a_weights(etf_code, date_str):
    """
    A股ETF权重获取，优先级：
    1. EM PCF（东方财富）
    2. akshare 季报（兜底）
    返回 [{code, name, weight, market}, ...] 已按weight降序，可能为空。
    """
    # 东方财富 EM PCF
    data, err = _http_get_json(EM_PCF_URL.format(code=etf_code))
    if data is not None:
        try:
            stocks = _parse_eastmoney_pcf(data, etf_code)
            if stocks:
                print(f"  [{etf_code}] 数据来源: EM PCF ({len(stocks)}只)")
                return stocks
        except Exception:
            pass

    # akshare 季报兜底
    stocks, fallback_err = _fetch_akshare_holdings_direct(etf_code)
    if stocks:
        print(f"  [{etf_code}] 数据来源: akshare季报 ({len(stocks)}只)")
        return stocks

    print(f"  [{etf_code}] 无法获取持仓数据 (PCF: {err}; akshare: {fallback_err})")
    return []


def _fetch_akshare_holdings_direct(etf_code):
    """直接调用akshare季报，不经过cache。"""
    try:
        import akshare as ak
        import time
        time.sleep(1.5)  # 遵守现有的速率限制
        year = str(datetime.date.today().year)
        df = ak.fund_portfolio_hold_em(symbol=etf_code, date=year)
        if df is None or df.empty:
            return [], "无季报数据"
        stocks = []
        for _, row in df.iterrows():
            code = str(row.get("股票代码", "")).strip()
            name = str(row.get("股票名称", "")).strip()
            w_str = str(row.get("占净值比例", row.get("weight", "0"))).replace("%", "").strip()
            try:
                weight = float(w_str)
            except (ValueError, TypeError):
                weight = 0
            if not code or len(code) < 5:
                continue
            stocks.append({"code": code, "name": name, "weight": round(weight, 2), "market": "A"})
        stocks.sort(key=lambda x: x["weight"], reverse=True)
        return stocks, None
    except ImportError:
        return [], "akshare 未安装"
    except Exception as e:
        return [], str(e)


def _fetch_weights(etf_code, market, date_str):
    """获取指定ETF前10大权重股，带rank字段。"""
    if market == "A":
        stocks = _fetch_a_weights(etf_code, date_str)
    else:
        stocks, _ = fetch_us_etf_constituents(etf_code, bypass_cache=True)

    top10 = stocks[:10]
    return [{"rank": i + 1, **s} for i, s in enumerate(top10)]


def collect_all(a_date, us_date):
    """采集所有追踪ETF的权重数据并写入本地存储。"""
    os.makedirs(WEIGHTS_DIR, exist_ok=True)
    results = {"A": {}, "US": {}}

    print(f"\n[ETF权重] 采集A股数据 (日期: {a_date})")
    for code in TRACKED_ETFS["A"]:
        try:
            top10 = _fetch_weights(code, "A", a_date)
            if top10:
                _db_append(code, "A", a_date, top10)
                results["A"][code] = "ok"
            else:
                results["A"][code] = "no_data"
        except Exception as e:
            results["A"][code] = f"error: {str(e)[:60]}"
            print(f"  [{code}] 异常: {e}")

    print(f"\n[ETF权重] 采集美股数据 (日期: {us_date})")
    for code in TRACKED_ETFS["US"]:
        try:
            top10 = _fetch_weights(code, "US", us_date)
            if top10:
                _db_append(code, "US", us_date, top10)
                results["US"][code] = "ok"
            else:
                results["US"][code] = "no_data"
        except Exception as e:
            results["US"][code] = f"error: {str(e)[:60]}"
            print(f"  [{code}] 异常: {e}")

    ok_a = sum(1 for v in results["A"].values() if v == "ok")
    ok_us = sum(1 for v in results["US"].values() if v == "ok")
    print(f"\n[ETF权重] 采集完成: A股 {ok_a}/{len(TRACKED_ETFS['A'])} | 美股 {ok_us}/{len(TRACKED_ETFS['US'])}")
    return results


# ==================== 异常检测 ====================

def detect_anomalies(prev, curr):
    """
    比较前一日(prev)与当日(curr)前10持仓，返回异常列表。
    每项: {type, code, name, detail, severity}
    """
    if not prev or not curr:
        return []

    prev_map = {r["code"]: r for r in prev}
    curr_map = {r["code"]: r for r in curr}
    anomalies = []

    for code, cr in curr_map.items():
        if code in prev_map:
            pr = prev_map[code]
            delta = cr["weight"] - pr["weight"]
            if abs(delta) >= ANOMALY_WEIGHT_THRESHOLD:
                severity = "high" if abs(delta) >= 3.0 else "medium"
                anomalies.append({
                    "type": "weight_change",
                    "code": code,
                    "name": cr["name"],
                    "detail": f"权重 {pr['weight']:.2f}% → {cr['weight']:.2f}% ({delta:+.2f}ppt)",
                    "severity": severity,
                })
            rank_delta = abs(cr["rank"] - pr["rank"])
            if rank_delta >= ANOMALY_RANK_THRESHOLD:
                anomalies.append({
                    "type": "rank_shift",
                    "code": code,
                    "name": cr["name"],
                    "detail": f"排名 #{pr['rank']} → #{cr['rank']}",
                    "severity": "medium",
                })
        else:
            anomalies.append({
                "type": "new_entry",
                "code": code,
                "name": cr["name"],
                "detail": f"新进前10，当前权重 {cr['weight']:.2f}%，排名 #{cr['rank']}",
                "severity": "medium",
            })

    for code, pr in prev_map.items():
        if code not in curr_map:
            anomalies.append({
                "type": "exit",
                "code": code,
                "name": pr["name"],
                "detail": f"退出前10，上日权重 {pr['weight']:.2f}%，排名 #{pr['rank']}",
                "severity": "medium",
            })

    return anomalies


# ==================== 报告生成 ====================

_SEVERITY_COLOR = {"high": "#ef4444", "medium": "#f59e0b"}
_TYPE_LABEL = {
    "weight_change": "权重变动",
    "new_entry": "新进前10",
    "exit": "退出前10",
    "rank_shift": "排名变化",
}


def _etf_section_html(code, market, curr_date, prev_date, curr, prev, anomalies):
    name = ETF_NAMES.get(code, code)
    src_label = f"{market} · {code}"

    if not curr:
        return f"""
<div class="etf-card">
  <div class="etf-header"><span class="etf-title">{name}</span>
    <span class="etf-meta">{src_label} · {curr_date}</span></div>
  <div class="no-data">无持仓数据（债券/商品/货币类ETF）</div>
</div>"""

    anomaly_html = ""
    if anomalies:
        rows = "".join(
            f'<tr><td style="color:{_SEVERITY_COLOR.get(a["severity"],"#ccc")}">'
            f'{_TYPE_LABEL.get(a["type"], a["type"])}</td>'
            f'<td>{a["code"]}</td><td>{a["name"]}</td><td>{a["detail"]}</td></tr>'
            for a in anomalies
        )
        anomaly_html = f"""
<table class="anomaly-table">
  <thead><tr><th>类型</th><th>代码</th><th>名称</th><th>详情</th></tr></thead>
  <tbody>{rows}</tbody>
</table>"""

    prev_map = {r["code"]: r for r in (prev or [])}
    holding_rows = []
    for r in curr:
        pr = prev_map.get(r["code"])
        delta = ""
        delta_style = ""
        if pr is not None:
            d = r["weight"] - pr["weight"]
            delta = f"{d:+.2f}"
            delta_style = "color:#22c55e" if d > 0 else ("color:#ef4444" if d < 0 else "color:#94a3b8")
        holding_rows.append(
            f'<tr><td>{r["rank"]}</td><td>{r["code"]}</td><td>{r["name"]}</td>'
            f'<td>{r["weight"]:.2f}%</td>'
            f'<td style="{delta_style}">{delta}</td></tr>'
        )
    rows_html = "".join(holding_rows)
    prev_info = f"对比: {prev_date}" if prev_date else "（无前日数据）"

    return f"""
<div class="etf-card{"  etf-alert" if anomalies else ""}">
  <div class="etf-header">
    <span class="etf-title">{name}</span>
    <span class="etf-meta">{src_label} · {curr_date} · {prev_info}</span>
    {"<span class='alert-badge'>⚠ " + str(len(anomalies)) + "项异动</span>" if anomalies else ""}
  </div>
  {anomaly_html}
  <table class="holding-table">
    <thead><tr><th>#</th><th>代码</th><th>名称</th><th>权重</th><th>变化(ppt)</th></tr></thead>
    <tbody>{rows_html}</tbody>
  </table>
</div>"""


def generate_daily_report(a_date, us_date):
    os.makedirs(REPORTS_DIR, exist_ok=True)

    sections_a = []
    for code in TRACKED_ETFS["A"]:
        curr_rows = _load_date(code, "A", a_date)
        prev_rows = _db_get_prev(code, "A", a_date)
        anomalies = detect_anomalies(prev_rows, curr_rows)
        prev_date = prev_rows[0]["date"] if prev_rows else None
        sections_a.append(_etf_section_html(code, "A", a_date, prev_date, curr_rows, prev_rows, anomalies))

    sections_us = []
    for code in TRACKED_ETFS["US"]:
        curr_rows = _load_date(code, "US", us_date)
        prev_rows = _db_get_prev(code, "US", us_date)
        anomalies = detect_anomalies(prev_rows, curr_rows)
        prev_date = prev_rows[0]["date"] if prev_rows else None
        sections_us.append(_etf_section_html(code, "US", us_date, prev_date, curr_rows, prev_rows, anomalies))

    body_a = "".join(sections_a)
    body_us = "".join(sections_us)

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>ETF权重日报 {a_date}</title>
{_REPORT_STYLE}
</head>
<body>
<div class="header">
  <h1>ETF权重日报</h1>
  <div class="meta">A股: {a_date} &nbsp;|&nbsp; 美股: {us_date} &nbsp;|&nbsp; 生成时间: {datetime.datetime.now().strftime("%Y-%m-%d %H:%M")}</div>
</div>
<div class="market-section">
  <div class="market-title">A股 ETF</div>
  {body_a}
</div>
<div class="market-section">
  <div class="market-title">美股 ETF</div>
  {body_us}
</div>
</body>
</html>"""

    path = os.path.join(REPORTS_DIR, f"etf_daily_{a_date}.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"[ETF权重] 日报已生成: {path}")
    return path


def generate_weekly_report(week_end_date):
    os.makedirs(REPORTS_DIR, exist_ok=True)

    def _weekly_etf_html(code, market):
        name = ETF_NAMES.get(code, code)
        hist = _db_get_history(code, market, n=7)
        if hist is None or hist.empty:
            return f'<div class="etf-card"><div class="etf-header"><span class="etf-title">{name} ({code})</span></div><div class="no-data">无数据</div></div>'

        dates = sorted(hist["date"].unique())
        # collect all stock codes seen this week
        all_codes = list(dict.fromkeys(
            r["code"] for d in dates for _, r in hist[hist["date"] == d].iterrows()
        ))

        header_cells = "".join(f"<th>{d}</th>" for d in dates) + "<th>周变化(ppt)</th>"
        rows_html = []
        for stock_code in all_codes:
            stock_name = ""
            weights_by_date = {}
            for d in dates:
                day_df = hist[(hist["date"] == d) & (hist["code"] == stock_code)]
                if not day_df.empty:
                    weights_by_date[d] = float(day_df.iloc[0]["weight"])
                    stock_name = stock_name or str(day_df.iloc[0]["name"])

            cells = "".join(
                f'<td>{weights_by_date[d]:.2f}%</td>' if d in weights_by_date else "<td>—</td>"
                for d in dates
            )
            first_w = next((weights_by_date[d] for d in dates if d in weights_by_date), None)
            last_w = next((weights_by_date[d] for d in reversed(dates) if d in weights_by_date), None)
            if first_w is not None and last_w is not None and first_w != last_w:
                delta = last_w - first_w
                dstyle = "color:#22c55e" if delta > 0 else "color:#ef4444"
                delta_cell = f'<td style="{dstyle}">{delta:+.2f}</td>'
            else:
                delta_cell = "<td>—</td>"

            rows_html.append(f"<tr><td>{stock_code}</td><td>{stock_name}</td>{cells}{delta_cell}</tr>")

        return f"""
<div class="etf-card">
  <div class="etf-header"><span class="etf-title">{name} ({code})</span></div>
  <table class="holding-table weekly-table">
    <thead><tr><th>代码</th><th>名称</th>{header_cells}</tr></thead>
    <tbody>{"".join(rows_html)}</tbody>
  </table>
</div>"""

    sections_a = "".join(_weekly_etf_html(c, "A") for c in TRACKED_ETFS["A"])
    sections_us = "".join(_weekly_etf_html(c, "US") for c in TRACKED_ETFS["US"])

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>ETF权重周报 {week_end_date}</title>
{_REPORT_STYLE}
</head>
<body>
<div class="header">
  <h1>ETF权重周报</h1>
  <div class="meta">截至: {week_end_date} &nbsp;|&nbsp; 生成时间: {datetime.datetime.now().strftime("%Y-%m-%d %H:%M")}</div>
</div>
<div class="market-section">
  <div class="market-title">A股 ETF</div>
  {sections_a}
</div>
<div class="market-section">
  <div class="market-title">美股 ETF</div>
  {sections_us}
</div>
</body>
</html>"""

    path = os.path.join(REPORTS_DIR, f"etf_weekly_{week_end_date}.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"[ETF权重] 周报已生成: {path}")
    return path


# ==================== 内部工具 ====================

def _load_date(code, market, date_str):
    """从parquet读取指定日期的持仓列表。"""
    path = _db_path(code, market)
    if not os.path.exists(path):
        return []
    df = pd.read_parquet(path)
    rows = df[df["date"] == date_str].sort_values("rank")
    return rows.to_dict("records")


def _prev_trading_day(date_str):
    """返回date_str前最近的工作日（简单跳过周末，不含节假日）。"""
    d = datetime.date.fromisoformat(date_str)
    d -= datetime.timedelta(days=1)
    while d.weekday() >= 5:  # 5=Saturday, 6=Sunday
        d -= datetime.timedelta(days=1)
    return d.isoformat()


_REPORT_STYLE = """<style>
* { margin: 0; padding: 0; box-sizing: border-box; }
body { background: #000; color: #e2e8f0; font-family: 'Segoe UI','Microsoft YaHei',sans-serif; padding-bottom: 40px; }
.header { padding: 20px 28px; background: #111; border-bottom: 2px solid #3b82f6; margin-bottom: 24px; }
.header h1 { font-size: 22px; font-weight: 700; color: #3b82f6; }
.header .meta { font-size: 13px; color: #94a3b8; margin-top: 4px; }
.market-section { padding: 0 28px 24px; }
.market-title { font-size: 16px; font-weight: 700; color: #fff; margin: 20px 0 12px;
  padding-left: 10px; border-left: 4px solid #3b82f6; }
.etf-card { background: #111; border: 1px solid #333; border-radius: 10px;
  padding: 16px; margin-bottom: 16px; }
.etf-card.etf-alert { border-color: #f59e0b; }
.etf-header { display: flex; justify-content: space-between; align-items: center;
  margin-bottom: 12px; flex-wrap: wrap; gap: 8px; }
.etf-title { font-size: 15px; font-weight: 700; color: #fff; }
.etf-meta { font-size: 12px; color: #64748b; }
.alert-badge { font-size: 12px; background: #78350f; color: #fbbf24;
  padding: 2px 10px; border-radius: 4px; }
.no-data { font-size: 13px; color: #475569; padding: 8px 0; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th { text-align: left; color: #64748b; padding: 6px 8px;
  border-bottom: 1px solid #1e293b; white-space: nowrap; }
td { padding: 6px 8px; border-bottom: 1px solid #1a1a1a; }
tr:last-child td { border-bottom: none; }
.anomaly-table { margin-bottom: 12px; }
.anomaly-table th { color: #f59e0b; }
.holding-table th { color: #475569; }
.weekly-table th, .weekly-table td { font-size: 12px; }
</style>"""


# ==================== 入口 ====================

def run_monitor(force_weekly=False):
    today = datetime.date.today().isoformat()
    us_date = _prev_trading_day(today)

    collect_all(a_date=today, us_date=us_date)
    generate_daily_report(a_date=today, us_date=us_date)

    if force_weekly or datetime.date.today().weekday() == 4:  # 周五
        generate_weekly_report(today)


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="ETF权重监控")
    p.add_argument("--weekly", action="store_true", help="强制生成周报")
    p.add_argument("--report-only", action="store_true", help="仅生成报告，不采集新数据")
    args = p.parse_args()

    if args.report_only:
        today = datetime.date.today().isoformat()
        us_date = _prev_trading_day(today)
        generate_daily_report(a_date=today, us_date=us_date)
        if args.weekly:
            generate_weekly_report(today)
    else:
        run_monitor(force_weekly=args.weekly)
