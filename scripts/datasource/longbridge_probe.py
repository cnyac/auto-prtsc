"""长桥/TDX 日 K 口径只读探针（不写数据库）。

用法：
  python scripts/datasource/longbridge_probe.py --code 000001 --kind stock
  python scripts/datasource/longbridge_probe.py --code sh000001 --kind index
"""
import argparse
import json
import os
import sys

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

import config as _cfg
from sonetto.longbridge_fetchers import LongbridgeError, calibrate_units, fetch_history_raw


def _slice_path(code, kind):
    dirname = "index_slices" if kind == "index" else "etf_slices" if kind == "etf" else "slices"
    return os.path.join(_cfg.DATA_DIR, "tdx_db", "quant_data", dirname, f"{code}.parquet")


def main():
    ap = argparse.ArgumentParser(description="只读核对补缺源与 TDX 的价格/量/额口径")
    ap.add_argument("--code", required=True)
    ap.add_argument("--kind", choices=["stock", "index", "etf"], default="stock")
    ap.add_argument("--source", choices=["longbridge", "tushare", "baostock", "jumei"],
                    default="longbridge")
    ap.add_argument("--overlap-days", type=int, default=10)
    args = ap.parse_args()

    path = _slice_path(args.code, args.kind)
    if not os.path.exists(path):
        raise SystemExit(f"TDX 样本不存在：{path}")
    tdx = pd.read_parquet(path)
    date_col = "日期" if "日期" in tdx.columns else "date"
    tdx[date_col] = pd.to_datetime(tdx[date_col])
    tail = tdx.sort_values(date_col).tail(max(args.overlap_days, 3))
    start, end = tail[date_col].min().date(), tail[date_col].max().date()
    is_index = args.kind in ("index", "etf")
    try:
        if args.source == "tushare":
            from sonetto.fallback_fetchers import fetch_history_raw_tushare
            raw = fetch_history_raw_tushare(args.code, start, end, is_index=is_index)
        elif args.source == "baostock":
            from sonetto.fallback_fetchers import fetch_history_raw_baostock
            raw = fetch_history_raw_baostock(args.code, start, end, is_index=is_index)
        elif args.source == "jumei":
            from sonetto.jumei_fetchers import fetch_history_raw_jumei
            raw = fetch_history_raw_jumei(args.code, start, end, is_index=is_index)
        else:
            raw = fetch_history_raw(args.code, start, end)
        calibration = calibrate_units(raw, tail, is_index=is_index)
    except LongbridgeError as exc:
        raise SystemExit(f"{args.source} 探针失败：{exc}") from None
    print(json.dumps({
        "code": args.code,
        "kind": args.kind,
        "source": args.source,
        "range": [str(start), str(end)],
        "source_rows": len(raw),
        "overlap_days": calibration.overlap_days,
        "volume_multiplier": calibration.volume_multiplier,
        "volume_median_error": calibration.volume_median_error,
        "amount_multiplier": calibration.amount_multiplier,
        "amount_median_error": calibration.amount_median_error,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
