"""从 tdx_db 切片重建全部宽表（Phase 3）。只写 tdx_db/，现有库零改动。

复用 a/build.py、us/build.py、a/etf_build.py 的建表逻辑，参数化/monkeypatch
指向 tdx_db 根。用法（前台 PowerShell，主项目目录）：
    python scripts/tdx_build.py
"""
import os
import sys
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import config as _cfg  # 封装态下 DATA_DIR 指向 SONETTO_DATA_DIR；dev 态回落 ROOT，零行为变化
import tdx_fetchers as tf
TDX_DB = os.path.join(_cfg.DATA_DIR, "tdx_db")

# 池/配置文件沿用现有（pool 定义包含哪些标的，两库共用）
A_POOL = os.path.join(_cfg.A_DATA_DIR, "stock_pool.json")              # A 宽表用 stock_pool.json（817列）
US_POOL = os.path.join(_cfg.US_DATA_DIR, "stock_pool_filtered.json")   # US 宽表用 filtered（915列）

os.makedirs(os.path.join(TDX_DB, "a"), exist_ok=True)
os.makedirs(os.path.join(TDX_DB, "us"), exist_ok=True)


def build_a():
    print("\n===== A股日线宽表 =====")
    from a import build as abuild
    save = os.path.join(TDX_DB, "a", "A_Share_Daily_Close_Wide.parquet")
    abuild.build_from_universe(
        pool_path=A_POOL,
        slices_dir=os.path.join(TDX_DB, "quant_data", "slices"),
        index_slices_dir=os.path.join(TDX_DB, "quant_data", "index_slices"),
        save_path=save,
    )
    print("\n===== A股周线宽表（resample W-FRI）=====")
    df = pd.read_parquet(save)
    df.index = pd.to_datetime(df.index)
    weekly = df.resample("W-FRI").last().ffill().fillna(0)
    wsave = os.path.join(TDX_DB, "a", "A_Share_Weekly_Close_Wide.parquet")
    tf.atomic_write_parquet(weekly, wsave)
    print(f"A股周线宽表已保存: {weekly.shape} → {wsave}")


def build_us():
    print("\n===== 美股日线+周线宽表 =====")
    from us import build as usbuild
    save = os.path.join(TDX_DB, "us", "US_Daily_Close_Wide.parquet")
    usbuild.build_from_universe(
        pool_path=US_POOL,
        slices_dir=os.path.join(TDX_DB, "quant_data", "us", "slices"),
        save_path=save,
    )  # 内部会自动 build_weekly_from_daily / build_monthly_from_daily


def build_etf():
    print("\n===== A股 ETF 宽表 =====")
    from a import etf_build
    # monkeypatch 模块常量指向 tdx_db
    etf_build.ETF_SLICES_DIR = os.path.join(TDX_DB, "quant_data", "etf_slices")
    etf_build.CLOSE_WIDE = os.path.join(TDX_DB, "a", "A_Share_ETF_Daily_Close_Wide.parquet")
    etf_build.DETAIL = os.path.join(TDX_DB, "a", "A_Share_ETF_Daily_Close_Wide_Detail.parquet")
    etf_build.NAMES = os.path.join(TDX_DB, "a", "A_Share_ETF_Daily_Close_Wide_Names.json")
    etf_build.build()


if __name__ == "__main__":
    results = {}
    for name, fn in [("A", build_a), ("US", build_us), ("ETF", build_etf)]:
        try:
            fn()
            results[name] = "OK"
        except Exception as e:
            import traceback
            traceback.print_exc()
            results[name] = f"FAIL: {type(e).__name__}: {e}"
    print("\n===== 建表结果 =====")
    for k, v in results.items():
        print(f"  {k}: {v}")
