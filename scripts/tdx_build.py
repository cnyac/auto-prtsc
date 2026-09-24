"""从 tdx_db 切片重建全部宽表（Phase 3）。只写 tdx_db/，现有库零改动。

复用 a/build.py、us/build.py 的建表逻辑，参数化指向 tdx_db 根。用法（前台 PowerShell，主项目目录）：
    python scripts/tdx_build.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import config as _cfg  # 封装态下 DATA_DIR 指向 SONETTO_DATA_DIR；dev 态回落 ROOT，零行为变化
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
    )  # 内部会自动 build_weekly_from_daily（同目录 A_Share_Weekly_Close_Wide.parquet）


def build_us():
    print("\n===== 美股日线+周线宽表 =====")
    from us import build as usbuild
    save = os.path.join(TDX_DB, "us", "US_Daily_Close_Wide.parquet")
    usbuild.build_from_universe(
        pool_path=US_POOL,
        slices_dir=os.path.join(TDX_DB, "quant_data", "us", "slices"),
        save_path=save,
    )  # 内部会自动 build_weekly_from_daily / build_monthly_from_daily


if __name__ == "__main__":
    results = {}
    for name, fn in [("A", build_a), ("US", build_us)]:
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
