"""A 股 ETF 池数据更新。

读取 etf_cc 项目下的 `config/pool_a.yaml` → 对每只 ETF 进行"近一年缺口扫描 + 尾部补齐"
→ 写入 `quant_data/etf_slices/<code>.parquet` → 输出汇总 + 失败明细。

与现有股票切片 (`quant_data/slices/`) 和指数切片 (`quant_data/index_slices/`)
**完全隔离**：不同目录、不同 manifest、不重建 universe。

入口：
  python a/etf_update.py                    # 标准日常更新（含尾部+缺口）
  python a/etf_update.py --single SH510050  # 单只更新
  python a/etf_update.py --full-backfill    # 从 2010-01-01 全量回填（首次使用）

输出：
  quant_data/etf_slices/<code>.parquet
  quant_data/etf_slice_manifest.json
  quant_data/etf_dlq.jsonl                 (失败明细，jsonl 追加)
  quant_data/etf_update_summary_<ts>.json  (单次运行汇总)
"""
import os
import sys
import json
import datetime
import argparse
import pandas as pd
import yaml

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE_DIR)
sys.path.insert(0, ROOT)

os.environ.pop("HTTP_PROXY", None)
os.environ.pop("HTTPS_PROXY", None)
os.environ.pop("http_proxy", None)
os.environ.pop("https_proxy", None)

import config as _cfg
from a.etf_fetchers import fetch_range_multi, fetch_snapshot_tencent
from sonetto.update_state import UpdateState
from sonetto.slice_schema import validate_schema
from sonetto.storage_io import atomic_write_json, atomic_write_parquet

ETF_SLICES_DIR = os.path.join(_cfg.QUANT_DATA, "etf_slices")
ETF_MANIFEST = os.path.join(_cfg.QUANT_DATA, "etf_slice_manifest.json")
ETF_DLQ = os.path.join(_cfg.QUANT_DATA, "etf_dlq.jsonl")
SUMMARY_DIR = _cfg.QUANT_DATA

# etf_cc 池配置路径（约定单一来源）
DEFAULT_POOL_PATH = r"D:\git\etf_cc\config\pool_a.yaml"

os.makedirs(ETF_SLICES_DIR, exist_ok=True)


def _target_trading_day():
    """盘中保护：15:30 前返回上一交易日，之后返回今日 (YYYY-MM-DD)。"""
    now = datetime.datetime.now()
    cutoff = now.replace(hour=15, minute=30, second=0, microsecond=0)
    t = now.date() if now >= cutoff else now.date() - datetime.timedelta(days=1)
    while t.weekday() >= 5:
        t -= datetime.timedelta(days=1)
    return t.strftime("%Y-%m-%d")


def _load_pool(pool_path):
    with open(pool_path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    return [e["code"] for e in cfg.get("etfs", [])]


def _read_slice(code):
    fp = os.path.join(ETF_SLICES_DIR, f"{code}.parquet")
    if not os.path.exists(fp):
        return None
    try:
        return pd.read_parquet(fp)
    except Exception:
        return None


def _atomic_write_slice(code, df):
    fp = os.path.join(ETF_SLICES_DIR, f"{code}.parquet")
    df = df.copy()
    df["日期"] = pd.to_datetime(df["日期"])
    df = df.drop_duplicates(subset=["日期"]).sort_values("日期").reset_index(drop=True)
    atomic_write_parquet(fp, df, engine="pyarrow")
    return df


def _write_dlq(code, reason):
    entry = {"code": code, "reason": reason,
             "ts": datetime.datetime.now().isoformat()}
    try:
        with open(ETF_DLQ, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _update_manifest(updates):
    """updates: {code: latest_date_ymd}"""
    try:
        with open(ETF_MANIFEST, "r", encoding="utf-8") as f:
            manifest = json.load(f)
    except Exception:
        manifest = {}
    for code, latest in updates.items():
        entry = manifest.get(code, {"earliest_date": latest})
        if entry.get("latest_date", "") < latest:
            entry["latest_date"] = latest
        manifest[code] = entry
    atomic_write_json(ETF_MANIFEST, manifest, indent=2, ensure_ascii=False)


def _find_fetch_start(existing, target_ts, full_backfill):
    """决定本次拉取的起始日。
    - full_backfill: 从 2010-01-01
    - 切片不存在: 从 2010-01-01
    - 切片存在: latest + 1（不做 365 天缺口扫描；ETF 不像个股有停牌补齐压力，
      首次全量后日增即可。如需补缺口请显式 --full-backfill）
    """
    if full_backfill or existing is None or existing.empty:
        return pd.Timestamp("2010-01-01")
    latest = pd.to_datetime(existing["日期"]).max()
    if latest.normalize() >= target_ts.normalize():
        return None  # 已是最新
    return latest.normalize() + pd.Timedelta(days=1)


def update_one(code, target_date, full_backfill=False):
    """更新单只 ETF。返回 dict: {code, status, source, rows_added, latest_date, error}"""
    target_ts = pd.Timestamp(target_date)
    existing = _read_slice(code)
    fetch_start = _find_fetch_start(existing, target_ts, full_backfill)

    if fetch_start is None:
        return {"code": code, "status": "skip_latest", "source": None,
                "rows_added": 0, "latest_date": target_date, "error": None}

    start_str = fetch_start.strftime("%Y-%m-%d")
    new_df, source = fetch_range_multi(code, start_str, target_date)

    # 区间源全失败 → 尝试腾讯当日快照（仅尾部一日时有意义）
    if (new_df is None or new_df.empty):
        if fetch_start.normalize() == target_ts.normalize():
            snap = fetch_snapshot_tencent(code)
            if snap and pd.Timestamp(snap["日期"]).normalize() == target_ts.normalize():
                new_df = pd.DataFrame([snap])
                source = "Tencent"
        if new_df is None or new_df.empty:
            _write_dlq(code, f"all_sources_failed {start_str}~{target_date}")
            return {"code": code, "status": "fail", "source": None,
                    "rows_added": 0, "latest_date": None,
                    "error": f"all_sources_failed {start_str}~{target_date}"}

    new_df = validate_schema(new_df, "a_index_etf", symbol=code, source=source)
    if new_df is None or new_df.empty:
        reason = "schema_rejected（缺必需列）"
        _write_dlq(code, reason)
        return {"code": code, "status": "fail", "source": source,
                "rows_added": 0, "latest_date": None, "error": reason}

    combined = pd.concat([existing, new_df], ignore_index=True) if existing is not None else new_df
    combined = _atomic_write_slice(code, combined)
    latest_ymd = pd.to_datetime(combined["日期"]).max().strftime("%Y%m%d")
    rows_added = len(combined) - (len(existing) if existing is not None else 0)
    return {"code": code, "status": "ok", "source": source,
            "rows_added": rows_added, "latest_date": latest_ymd, "error": None}


def update_pool(pool_path=None, full_backfill=False, resume=True):
    """全池更新。返回汇总 dict。

    resumed / resumed_skipped：本次因续传 checkpoint 判定"已确认完成"而跳过的
    标的数量及是否发生续跑。加入这两个字段是为了不改变 ok/skip_latest/fail/total
    的既有语义（etf_cc 对外契约不动）——对账关系变为：
        ok + skip_latest + fail + resumed_skipped == total
    续跑场景下 ok/skip_latest/fail 只统计本次实际处理的标的，不再等于 total，
    读者需要加上 resumed_skipped 才能对上全池账。
    """
    if pool_path is None:
        pool_path = DEFAULT_POOL_PATH
    codes = _load_pool(pool_path)
    target_date = _target_trading_day()
    print(f"\n=== A 股 ETF 池更新 ===")
    print(f"  池: {pool_path}  共 {len(codes)} 只")
    print(f"  目标日: {target_date}  模式: {'全量回填' if full_backfill else '增量'}\n")

    state = UpdateState(job="a_etf", target_date=target_date, total=len(codes), resume=resume)
    if state.resumed:
        print(f"  从上次中断处续跑，已完成 {state.done_count}/{len(codes)}，跳过已完成部分")

    results = []
    manifest_updates = {}
    resumed_skipped = 0
    try:
        for i, code in enumerate(codes, 1):
            if state.is_done(code):
                resumed_skipped += 1
                continue
            print(f"  [{i}/{len(codes)}] {code} ...", end=" ", flush=True)
            r = update_one(code, target_date, full_backfill=full_backfill)
            results.append(r)
            if r["status"] == "ok":
                manifest_updates[code] = r["latest_date"]
                print(f"OK ({r['source']}, +{r['rows_added']})")
                state.mark(code, "ok")
            elif r["status"] == "skip_latest":
                print("已最新")
                state.mark(code, "skip")
            else:
                print(f"FAIL ({r['error']})")
                state.mark(code, "fail", reason=r["error"] or "")

        if manifest_updates:
            _update_manifest(manifest_updates)
    except KeyboardInterrupt:
        state.finish(status="stopped", message="用户中断")
        raise
    except Exception as e:
        state.finish(status="failed", message=str(e)[:200])
        raise

    summary = {
        "ts": datetime.datetime.now().isoformat(),
        "target_date": target_date,
        "pool_path": pool_path,
        "full_backfill": full_backfill,
        "total": len(codes),
        "ok": sum(1 for r in results if r["status"] == "ok"),
        "skip_latest": sum(1 for r in results if r["status"] == "skip_latest"),
        "fail": sum(1 for r in results if r["status"] == "fail"),
        "resumed": state.resumed,
        "resumed_skipped": resumed_skipped,
        "results": results,
    }
    summary_path = os.path.join(SUMMARY_DIR, f"etf_update_summary_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.json")
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)
    print(f"\n  汇总: ok={summary['ok']} skip={summary['skip_latest']} fail={summary['fail']}")
    print(f"  详情: {summary_path}")
    if summary["fail"] > 0:
        print(f"  失败明细: {ETF_DLQ}")
    state.finish(status="done", message="")
    return summary


def main():
    p = argparse.ArgumentParser(description="A 股 ETF 池更新")
    p.add_argument("--pool", default=DEFAULT_POOL_PATH, help="pool_a.yaml 路径")
    p.add_argument("--single", metavar="CODE", help="只更新单只 ETF")
    p.add_argument("--full-backfill", action="store_true", help="从 2010-01-01 全量回填")
    p.add_argument("--no-resume", action="store_true", help="忽略断点续传 checkpoint，强制全量重跑")
    args = p.parse_args()

    if args.single:
        target = _target_trading_day()
        r = update_one(args.single, target, full_backfill=args.full_backfill)
        print(json.dumps(r, indent=2, ensure_ascii=False))
        sys.exit(0 if r["status"] in ("ok", "skip_latest") else 1)
    else:
        s = update_pool(pool_path=args.pool, full_backfill=args.full_backfill, resume=not args.no_resume)
        sys.exit(0 if s["fail"] == 0 else 1)


if __name__ == "__main__":
    main()
