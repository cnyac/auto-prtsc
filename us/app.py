"""美股形态复盘引擎 — 启动器 (port 5001)"""
import os, sys, threading, webbrowser
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config as _cfg
from app_base import create_app, AppConfig

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

POPULAR_US_STOCKS = [
    {"code":"AAPL","name":"Apple Inc.","sector":"科技"},
    {"code":"MSFT","name":"Microsoft Corp.","sector":"科技"},
    {"code":"GOOGL","name":"Alphabet Inc.","sector":"科技"},
    {"code":"AMZN","name":"Amazon.com Inc.","sector":"消费"},
    {"code":"NVDA","name":"NVIDIA Corp.","sector":"半导体"},
    {"code":"META","name":"Meta Platforms Inc.","sector":"科技"},
    {"code":"TSLA","name":"Tesla Inc.","sector":"汽车"},
    {"code":"BRK.B","name":"Berkshire Hathaway","sector":"金融"},
    {"code":"JPM","name":"JPMorgan Chase","sector":"金融"},
    {"code":"V","name":"Visa Inc.","sector":"金融"},
    {"code":"UNH","name":"UnitedHealth Group","sector":"医疗"},
    {"code":"XOM","name":"Exxon Mobil","sector":"能源"},
    {"code":"JNJ","name":"Johnson & Johnson","sector":"医疗"},
    {"code":"WMT","name":"Walmart Inc.","sector":"消费"},
    {"code":"MA","name":"Mastercard Inc.","sector":"金融"},
    {"code":"PG","name":"Procter & Gamble","sector":"消费"},
    {"code":"HD","name":"Home Depot","sector":"消费"},
    {"code":"CVX","name":"Chevron Corp.","sector":"能源"},
    {"code":"ABBV","name":"AbbVie Inc.","sector":"医疗"},
    {"code":"MRK","name":"Merck & Co.","sector":"医疗"},
    {"code":"PEP","name":"PepsiCo Inc.","sector":"消费"},
    {"code":"KO","name":"Coca-Cola Co.","sector":"消费"},
    {"code":"AVGO","name":"Broadcom Inc.","sector":"半导体"},
    {"code":"COST","name":"Costco Wholesale","sector":"消费"},
    {"code":"TMO","name":"Thermo Fisher Scientific","sector":"医疗"},
    {"code":"BAC","name":"Bank of America","sector":"金融"},
    {"code":"CSCO","name":"Cisco Systems","sector":"科技"},
    {"code":"ABT","name":"Abbott Laboratories","sector":"医疗"},
    {"code":"DHR","name":"Danaher Corp.","sector":"医疗"},
    {"code":"NFLX","name":"Netflix Inc.","sector":"科技"},
    {"code":"CRM","name":"Salesforce Inc.","sector":"科技"},
    {"code":"DIS","name":"Walt Disney Co.","sector":"媒体"},
    {"code":"ADBE","name":"Adobe Inc.","sector":"科技"},
    {"code":"AMD","name":"Advanced Micro Devices","sector":"半导体"},
    {"code":"CMCSA","name":"Comcast Corp.","sector":"媒体"},
    {"code":"TXN","name":"Texas Instruments","sector":"半导体"},
    {"code":"ACN","name":"Accenture PLC","sector":"科技"},
    {"code":"NKE","name":"Nike Inc.","sector":"消费"},
    {"code":"LLY","name":"Eli Lilly & Co.","sector":"医疗"},
    {"code":"PM","name":"Philip Morris","sector":"消费"},
    {"code":"ORCL","name":"Oracle Corp.","sector":"科技"},
    {"code":"WFC","name":"Wells Fargo","sector":"金融"},
    {"code":"INTC","name":"Intel Corp.","sector":"半导体"},
    {"code":"QCOM","name":"QUALCOMM Inc.","sector":"半导体"},
    {"code":"UPS","name":"United Parcel Service","sector":"物流"},
    {"code":"LOW","name":"Lowes Companies","sector":"消费"},
    {"code":"IBM","name":"International Business Machines","sector":"科技"},
    {"code":"CAT","name":"Caterpillar Inc.","sector":"工业"},
    {"code":"GE","name":"General Electric","sector":"工业"},
    {"code":"BA","name":"Boeing Co.","sector":"工业"},
    {"code":"AMGN","name":"Amgen Inc.","sector":"医疗"},
    {"code":"RTX","name":"RTX Corp.","sector":"工业"},
    {"code":"GS","name":"Goldman Sachs","sector":"金融"},
    {"code":"MS","name":"Morgan Stanley","sector":"金融"},
    {"code":"BLK","name":"BlackRock Inc.","sector":"金融"},
    {"code":"C","name":"Citigroup Inc.","sector":"金融"},
    {"code":"AXP","name":"American Express","sector":"金融"},
    {"code":"SPGI","name":"S&P Global Inc.","sector":"金融"},
    {"code":"PYPL","name":"PayPal Holdings","sector":"金融"},
    {"code":"ADP","name":"Automatic Data Processing","sector":"科技"},
    {"code":"INTU","name":"Intuit Inc.","sector":"科技"},
    {"code":"NOW","name":"ServiceNow Inc.","sector":"科技"},
    {"code":"MU","name":"Micron Technology","sector":"半导体"},
    {"code":"UBER","name":"Uber Technologies","sector":"科技"},
    {"code":"DE","name":"Deere & Co.","sector":"工业"},
    {"code":"LMT","name":"Lockheed Martin","sector":"工业"},
    {"code":"PFE","name":"Pfizer Inc.","sector":"医疗"},
    {"code":"BMY","name":"Bristol-Myers Squibb","sector":"医疗"},
    {"code":"GILD","name":"Gilead Sciences","sector":"医疗"},
    {"code":"VZ","name":"Verizon Communications","sector":"通信"},
    {"code":"T","name":"AT&T Inc.","sector":"通信"},
    {"code":"TMUS","name":"T-Mobile US","sector":"通信"},
    {"code":"SHEL","name":"Shell PLC","sector":"能源"},
    {"code":"COP","name":"ConocoPhillips","sector":"能源"},
    {"code":"NEE","name":"NextEra Energy","sector":"公用事业"},
    {"code":"SO","name":"Southern Co.","sector":"公用事业"},
    {"code":"DUK","name":"Duke Energy","sector":"公用事业"},
    {"code":"SBUX","name":"Starbucks Corp.","sector":"消费"},
    {"code":"MCD","name":"McDonalds Corp.","sector":"消费"},
    {"code":"BKNG","name":"Booking Holdings","sector":"消费"},
    {"code":"F","name":"Ford Motor","sector":"汽车"},
    {"code":"GM","name":"General Motors","sector":"汽车"},
    {"code":"PLTR","name":"Palantir Technologies","sector":"科技"},
    {"code":"SNOW","name":"Snowflake Inc.","sector":"科技"},
    {"code":"CRWD","name":"CrowdStrike Holdings","sector":"安全"},
    {"code":"PANW","name":"Palo Alto Networks","sector":"安全"},
    {"code":"SHOP","name":"Shopify Inc.","sector":"科技"},
    {"code":"COIN","name":"Coinbase Global","sector":"金融"},
    {"code":"HON","name":"Honeywell Intl","sector":"工业"},
    {"code":"MMM","name":"3M Co.","sector":"工业"},
    {"code":"OXY","name":"Occidental Petroleum","sector":"能源"},
    {"code":"FIS","name":"Fidelity National Info Svc","sector":"金融"},
    {"code":"MDT","name":"Medtronic PLC","sector":"医疗"},
    {"code":"ELV","name":"Elevance Health Inc.","sector":"医疗"},
    {"code":"CI","name":"Cigna Group","sector":"医疗"},
    {"code":"CVS","name":"CVS Health Corp.","sector":"医疗"},
    {"code":"MO","name":"Altria Group Inc.","sector":"消费"},
    {"code":"TGT","name":"Target Corp.","sector":"消费"},
    {"code":"FDX","name":"FedEx Corp.","sector":"物流"},
]
POPULAR_MAP = {s["code"]: s for s in POPULAR_US_STOCKS}

def normalize_us_code(code):
    return str(code).strip().upper()

def search_us_stocks():
    results = []
    seen = set()

    # Layer 1: 本地 Names JSON
    names_path = os.path.join(_cfg.US_DATA_DIR, "US_Daily_Close_Wide_Names.json")
    if os.path.exists(names_path):
        import json
        with open(names_path, "r", encoding="utf-8") as f:
            name_map = json.load(f)
        for code, name in name_map.items():
            results.append({"code": code, "name": name})
            seen.add(code.upper())

    # Layer 2: 常用美股列表
    for s in POPULAR_US_STOCKS:
        if s["code"] not in seen:
            results.append({"code": s["code"], "name": s["name"]})
            seen.add(s["code"])

    return results

def us_builder(parquet_path):
    pool_path = os.path.join(_cfg.US_DATA_DIR, "stock_pool_filtered.json")
    from us.build import build_from_universe
    build_from_universe(pool_path=pool_path, save_path=parquet_path)

def us_updater(parquet_path):
    """美股季度全量回填：按区间补齐每只切片 + 重建宽表"""
    pool_path = os.path.join(_cfg.US_DATA_DIR, "stock_pool_filtered.json")
    from us.update import quarterly_backfill_update_us
    quarterly_backfill_update_us(pool_path=pool_path)

def us_single_updater(ticker):
    """匹配前置单只更新 hook（yfinance → akshare 兜底 → 返回 bool）"""
    from us.update import update_single_stock_us
    return update_single_stock_us(ticker)

config = AppConfig(
    market="US",
    port=5001,
    parquet_file=os.path.join(_cfg.US_DATA_DIR, "US_Daily_Close_Wide.parquet"),
    detail_file=os.path.join(_cfg.US_DATA_DIR, "US_Daily_Close_Wide_Detail.parquet"),
    names_file=os.path.join(_cfg.US_DATA_DIR, "US_Daily_Close_Wide_Names.json"),
    pool_file=os.path.join(_cfg.US_DATA_DIR, "stock_pool_filtered.json"),
    etf_sources_file=os.path.join(_cfg.US_DATA_DIR, "etf_sources.json"),
    report_dir=os.path.join(BASE_DIR, "报告"),
    slices_dir=os.path.join(_cfg.QUANT_DATA, "us", "slices"),
    normalize_code=normalize_us_code,
    search_all_stocks=search_us_stocks,
    builder_func=us_builder,
    updater_func=us_updater,
    single_updater_func=us_single_updater,
    slice_manifest_file=os.path.join(_cfg.QUANT_DATA, "us", "slice_manifest.json"),
    weekly_parquet_file=os.path.join(_cfg.US_DATA_DIR, "US_Weekly_Close_Wide.parquet"),
    monthly_parquet_file=os.path.join(_cfg.US_DATA_DIR, "US_Monthly_Close_Wide.parquet"),
    # 双库切换：tdx_db 美股=现有源副本（通达信美股无复权不可用，用户决定用现有源）。
    # 故 tdx 源美股数据与默认源等同；切换对美股为 no-op，但保持双库结构一致。
    alt_sources={
        "tdx": {
            "parquet_file": os.path.join(_cfg.DATA_DIR, "tdx_db", "us", "US_Daily_Close_Wide.parquet"),
            "detail_file": os.path.join(_cfg.DATA_DIR, "tdx_db", "us", "US_Daily_Close_Wide_Detail.parquet"),
            "names_file": os.path.join(_cfg.DATA_DIR, "tdx_db", "us", "US_Daily_Close_Wide_Names.json"),
            "slices_dir": os.path.join(_cfg.DATA_DIR, "tdx_db", "quant_data", "us", "slices"),
            "weekly_parquet_file": os.path.join(_cfg.DATA_DIR, "tdx_db", "us", "US_Weekly_Close_Wide.parquet"),
            "monthly_parquet_file": os.path.join(_cfg.DATA_DIR, "tdx_db", "us", "US_Monthly_Close_Wide.parquet"),
        }
    },
)

app = create_app(config)

if __name__ == "__main__":
    os.makedirs(config.report_dir, exist_ok=True)
    # LAUNCHER_MODE: 由 launcher.py 启动，禁用 debug 避免 reloader 重复启动
    is_launcher_mode = os.environ.get("LAUNCHER_MODE") == "1"
    if not is_launcher_mode and os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        threading.Timer(1.5, lambda: webbrowser.open("http://127.0.0.1:5001")).start()
    app.run(host="127.0.0.1", port=5001, debug=not is_launcher_mode, threaded=True)
