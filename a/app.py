"""A股形态复盘引擎 — 启动器 (port 5000)"""
import os, sys, re, threading, webbrowser
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config as _cfg
from app_base import create_app, AppConfig

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

def normalize_a_code(code):
    code = str(code).strip()
    if re.match(r'^(sh|sz)\d{6}$', code):
        return code
    if re.match(r'^\d{6}\.CNI$', code, re.IGNORECASE):   # 保留 CNI 格式原样
        return code
    return re.sub(r'\D', '', code).zfill(6)

_tdx_names_cache = None

def _search_a_stocks_tdx():
    """端用户版（TDX_ONLY）：不依赖 akshare，从本地 TDX 名称表搜索。"""
    global _tdx_names_cache
    import json as _json
    if _tdx_names_cache is None:
        names_path = config.alt_sources["tdx"]["names_file"]
        with open(names_path, "r", encoding="utf-8") as f:
            name_map = _json.load(f)
        _tdx_names_cache = [{"code": code, "name": name} for code, name in name_map.items()]
    return _tdx_names_cache

def search_a_stocks():
    if _cfg.TDX_ONLY:
        return _search_a_stocks_tdx()
    import akshare as ak
    import json as _json
    spot = ak.stock_zh_a_spot_em()
    results = [{"code": str(r["代码"]).zfill(6), "name": str(r.get("名称", ""))}
               for _, r in spot.iterrows()]
    manifest_path = os.path.join(_cfg.QUANT_DATA, "index_slice_manifest.json")
    if os.path.exists(manifest_path):
        with open(manifest_path, "r", encoding="utf-8") as f:
            manifest = _json.load(f)
        for sym, info in manifest.items():
            results.append({"code": sym, "name": info.get("name", sym)})
    return results

def a_builder(parquet_path):
    pool_path = os.path.join(_cfg.A_DATA_DIR, "stock_pool_filtered.json")
    from a.build import build_from_universe
    build_from_universe(pool_path=pool_path, save_path=parquet_path)

def a_updater(parquet_path):
    """季度全量回填：按区间补齐每只切片 + 重建宽表"""
    pool_path = os.path.join(_cfg.A_DATA_DIR, "stock_pool_filtered.json")
    from a.update import quarterly_backfill_update
    quarterly_backfill_update(pool_path=pool_path, parquet_path=parquet_path)

def a_single_updater(code):
    """匹配前置单只更新 hook（多源兜底 → 返回 bool）"""
    from a.update import update_single_stock
    return update_single_stock(code)

config = AppConfig(
    market="A",
    port=5000,
    parquet_file=os.path.join(_cfg.A_DATA_DIR, "A_Share_Daily_Close_Wide.parquet"),
    detail_file=os.path.join(_cfg.A_DATA_DIR, "A_Share_Daily_Close_Wide_Detail.parquet"),
    names_file=os.path.join(_cfg.A_DATA_DIR, "A_Share_Daily_Close_Wide_Names.json"),
    pool_file=os.path.join(_cfg.A_DATA_DIR, "stock_pool_filtered.json"),
    etf_sources_file=os.path.join(_cfg.A_DATA_DIR, "etf_sources.json"),
    report_dir=os.path.join(BASE_DIR, "报告"),
    slices_dir=os.path.join(_cfg.QUANT_DATA, "slices"),
    normalize_code=normalize_a_code,
    search_all_stocks=search_a_stocks,
    builder_func=a_builder,
    updater_func=a_updater,
    single_updater_func=a_single_updater,
    slice_manifest_file=os.path.join(_cfg.QUANT_DATA, "slice_manifest.json"),
    volume_file=os.path.join(_cfg.A_DATA_DIR, "A_Share_Daily_Amount_Wide.parquet"),
    # 双库切换：通达信库（隔离于 tdx_db/，前复权 A股 5768 + 指数/ETF）
    alt_sources={
        "tdx": {
            "parquet_file": os.path.join(_cfg.DATA_DIR, "tdx_db", "a", "A_Share_Daily_Close_Wide.parquet"),
            "detail_file": os.path.join(_cfg.DATA_DIR, "tdx_db", "a", "A_Share_Daily_Close_Wide_Detail.parquet"),
            "names_file": os.path.join(_cfg.DATA_DIR, "tdx_db", "a", "A_Share_Daily_Close_Wide_Names.json"),
            "slices_dir": os.path.join(_cfg.DATA_DIR, "tdx_db", "quant_data", "slices"),
            "weekly_parquet_file": os.path.join(_cfg.DATA_DIR, "tdx_db", "a", "A_Share_Weekly_Close_Wide.parquet"),
            "volume_file": os.path.join(_cfg.DATA_DIR, "tdx_db", "a", "A_Share_Daily_Amount_Wide.parquet"),
        }
    },
)

app = create_app(config)

if __name__ == "__main__":
    os.makedirs(config.report_dir, exist_ok=True)
    # LAUNCHER_MODE: 由 launcher.py 启动，禁用 debug 避免 reloader 重复启动
    is_launcher_mode = os.environ.get("LAUNCHER_MODE") == "1"
    if not is_launcher_mode and os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        threading.Timer(1.5, lambda: webbrowser.open("http://127.0.0.1:5000")).start()
    app.run(host="127.0.0.1", port=5000, debug=not is_launcher_mode, threaded=True)
