"""TDX 库每日增量更新——重叠校验增量，自动探测除权触发全量重拉。

设计（见 docs/运行护栏.md §10）：
- 对每只标的：增量拉取 start=库内最后日期前几根 bar，end=今天（前复权必须 end=今天）。
- 与库内重叠日期逐值比对收盘价（相对容差 1e-3）：
  对得上 → 只追加新行；对不上 → 该股发生除权/修正 → 全量重拉（start=20100101）原子覆盖。
- 美股不用 TDX（通达信美股无复权），逻辑=现有源副本同步（mtime 更新则覆盖）。

隔离边界：不 import a/update.py，自行用 trade_cal.py 判定目标交易日。

用法（前台 PowerShell，主项目目录）：
    python scripts/tdx/tdx_update.py                       # 全部 kind（含 A 股周K）
    python scripts/tdx/tdx_update.py --kinds stock index    # 只跑指定 kind
    python scripts/tdx/tdx_update.py --kinds stock_weekly index_weekly  # 只跑 A 股周K
    python scripts/tdx/tdx_update.py --codes 000001 600519  # 调试单只
    python scripts/tdx/tdx_update.py --limit 20 --db-root <sandbox>  # 沙箱验证

输出：tdx_db/dlq.jsonl（追加）、tdx_db/provenance.json（更新）、
      tdx_db/update_summary_<ts>.json
"""
import os
import sys
import json
import time
import shutil
import argparse
import datetime as dt
import glob
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from sonetto import tdx_fetchers as tf
import trade_cal
import config as _cfg  # 封装态下 QUANT_DATA/DATA_DIR 指向 SONETTO_DATA_DIR；dev 态回落 ROOT
from sonetto.update_state import UpdateState
from sonetto.slice_schema import validate_schema

REL_CLOSE_TOL = 1e-3    # 重叠校验收盘价相对容差（日线）
REL_CLOSE_TOL_W = 5e-3  # 周线容差放宽（周K数据量小，全量重拉成本低，宁可多重拉）

SRC_SLICES = {
    ("A", "stock"): os.path.join(_cfg.QUANT_DATA, "slices"),
    ("A", "index"): os.path.join(_cfg.QUANT_DATA, "index_slices"),
    ("A", "etf"):   os.path.join(_cfg.QUANT_DATA, "etf_slices"),
    ("US", "stock"): os.path.join(_cfg.QUANT_DATA, "us", "slices"),
}
OUT_SUBDIR = {
    ("A", "stock"): os.path.join("quant_data", "slices"),
    ("A", "index"): os.path.join("quant_data", "index_slices"),
    ("A", "etf"):   os.path.join("quant_data", "etf_slices"),
    ("US", "stock"): os.path.join("quant_data", "us", "slices"),
}
KIND_KEYS = {
    "stock": ("A", "stock"),
    "index": ("A", "index"),
    "etf":   ("A", "etf"),
    "us":    ("US", "stock"),
    # A 股周K（TDX 原生 period='1w'）——契约路径，供「周K目标→日K库」跨周期匹配
    "stock_weekly": ("A", "stock"),
    "index_weekly": ("A", "index"),
}
WEEKLY_KINDS = {"stock_weekly", "index_weekly"}
WEEKLY_OUT_SUBDIR = {
    "stock_weekly": os.path.join("quant_data", "slices_weekly"),
    "index_weekly": os.path.join("quant_data", "index_slices_weekly"),
}

# update_one/update_one_weekly/sync_us_one 状态字符串 → UpdateState.mark() 的 ok/skip/fail 映射。
# ok_new/append/refetch：确认写入成功 → ok。
# skip_uptodate：确认已是最新（续跑护栏按 target_date 每日重置，同日内跳过安全）→ skip。
# skip_empty：数据源本次返回空，无法判断是节假日无数据还是限频/网络抖动 → fail（下次重试）。
# skip_provenance（run_kind 里单独处理，见下）同理按"已知无 TDX 数据"判为 skip。
_STATUS_TO_MARK = {
    "ok_new": "ok",
    "append": "ok",
    "refetch": "ok",
    "skip_uptodate": "skip",
    "skip_empty": "fail",
    "skip_gap": "fail",   # 客户端缺这只的盘后日线，下次补了数据再取
    "fail": "fail",
}


def target_trading_day():
    """15:30 前 → 上一交易日；之后 → 今日若为交易日否则上一交易日。"""
    now = dt.datetime.now()
    today = now.date()
    cutoff = now.replace(hour=15, minute=30, second=0, microsecond=0)
    if now < cutoff:
        d = pd.Timestamp(today) - pd.Timedelta(days=1)
    else:
        d = pd.Timestamp(today)
    while not trade_cal.is_trading_day(d, "XSHG"):
        d = d - pd.Timedelta(days=1)
    return d.normalize()


def list_codes(market, kind):
    src = SRC_SLICES[(market, kind)]
    files = glob.glob(os.path.join(src, "*.parquet"))
    return sorted(os.path.splitext(os.path.basename(f))[0] for f in files)


def atomic_write(df, path):
    tf.atomic_write_parquet(df, path, index=False)


def _date_col(market):
    return "date" if market == "US" else "日期"


def _schema_kind(market, kind):
    """market ('A'/'US') + kind ('stock'/'index'/'etf') -> slice_schema.py 里的 kind 名。"""
    if market == "US":
        return "us_stock"
    return "a_stock" if kind == "stock" else "a_index_etf"


def _drop_incomplete_today(df, market, target_day):
    """凡日期 > 目标交易日的行一律丢弃（防盘中半根 bar 落库）。"""
    if df is None or df.empty:
        return df
    dc = _date_col(market)
    return df[pd.to_datetime(df[dc]) <= target_day].reset_index(drop=True)


GAP_LOOKBACK_DAYS = 365  # 日线缺口扫描窗口（与现有库单只补齐一致）

# 中证香港指数的上交所转播代码：发布窗口是两地交易日的交集。
# 身份依据：csindex 930746 / 930792 编制方案，不按代码前缀或名称猜市场。
# https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/indices/detail/files/zh_CN/460_930746_Index_Methodology_cn.pdf
# https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/indices/detail/files/zh_CN/930792_Index_Methodology_cn.pdf
_INDEX_SESSION_CALENDARS = {
    "sh000867": ("XSHG", "XHKG"),
    "sh000869": ("XSHG", "XHKG"),
}


def _sessions(start, end, calendars=("XSHG",)):
    """[start, end] 内各指定日历交易日的交集；缺省仍为 XSHG。"""
    sets = [set(trade_cal.missing_sessions(pd.Timestamp(start) - pd.Timedelta(days=1),
                                         pd.Timestamp(end) + pd.Timedelta(days=1), market))
            for market in calendars]
    return set.intersection(*sets)


def _first_internal_gap(dates, target_day, calendars=("XSHG",)):
    """近一年内库内第一处缺失的交易日（只看首日~末日之间的内部缺口）；无则 None。
    停牌也会命中 —— 代价只是多重取一段，重叠合并后不变。"""
    d = pd.to_datetime(pd.Series(dates)).dt.normalize()
    last = d.max()
    ws = max(d.min(), target_day - pd.Timedelta(days=GAP_LOOKBACK_DAYS))
    if ws >= last:
        return None
    missing = sorted(_sessions(ws, last, calendars) - set(d))
    return missing[0] if missing else None


def _client_missing(fresh, dc, since, target_day, calendars=("XSHG",)):
    """客户端返回的数据是否缺 (since, target_day] 内的交易日。"""
    got = set() if fresh is None or fresh.empty else set(pd.to_datetime(fresh[dc]).dt.normalize())
    return bool(_sessions(since + pd.Timedelta(days=1), target_day, calendars) - got)


def _first_weekly_gap(dates, target_day, calendars=("XSHG",)):
    """近一年内周K 缺了哪一周（该周有交易日却没有 bar）；返回该周首个交易日，无则 None。
    周 bar 的日期是周内最后交易日（可能是未走完周的周中某天），故按 W-FRI 周期比对而非按日期。"""
    d = pd.to_datetime(pd.Series(dates)).dt.normalize()
    last = d.max()
    ws = max(d.min(), target_day - pd.Timedelta(days=GAP_LOOKBACK_DAYS))
    if ws >= last:
        return None
    have = set(d.dt.to_period("W-FRI"))
    missing = sorted(x for x in _sessions(ws, last, calendars) if x.to_period("W-FRI") not in have)
    return missing[0] if missing else None


# 客户端本地行情覆盖探针：每类开跑前拿一只极少停牌的基准标的试取「库尾~目标日」，
# 缺交易日说明通达信客户端本地没有这段盘后数据 —— 整类中止，绝不带洞写库。
# 2026-09-24 事故：客户端刚启动、未做盘后数据下载，只返回 08-26 前 + 09-24 一天，
# 增量逻辑照单追加，5504 只个股 / 547 只指数凭空出现 29 个交易日的内部空档。
_PROBE = {"stock": "000001", "index": "sh000001", "stock_weekly": "000001", "index_weekly": "sh000001"}


def client_coverage_missing(kind, db_root, target_day):
    """返回客户端缺的交易日列表（空列表 = 覆盖完整；None = 无法探测，放行）。"""
    probe = _PROBE.get(kind)
    if probe is None:
        return None
    daily_kind = "stock" if kind in ("stock", "stock_weekly") else "index"
    path = os.path.join(db_root, OUT_SUBDIR[("A", daily_kind)], f"{probe}.parquet")
    if not os.path.exists(path):
        return None
    dates = pd.to_datetime(pd.read_parquet(path, columns=["日期"])["日期"]).dt.normalize()
    gap = _first_internal_gap(dates, target_day)  # 基准自己已有空档（如上次带洞写入）时从空档起探
    start = min(dates.max(), target_day, gap or target_day) - pd.Timedelta(days=10)
    got = tf.fetch_daily(probe, start=start.strftime("%Y%m%d"), end=target_day.strftime("%Y%m%d"),
                         market="A", kind=daily_kind)
    got = set() if got is None or got.empty else set(pd.to_datetime(got["日期"]).dt.normalize())
    return sorted(_sessions(start, target_day) - got)


def overlap_check_and_merge(existing, fresh, market):
    """fresh 与 existing 重叠日期逐值比对收盘价。

    返回 (merged_df_or_None, matched_bool)。
    matched=True → merged 为 existing+fresh 去重后结果（增量追加）。
    matched=False → merged=None，调用方应触发全量重拉。
    """
    dc = _date_col(market)
    close_col = "close" if market == "US" else "收盘"
    ex = existing.set_index(pd.to_datetime(existing[dc]))
    fr = fresh.set_index(pd.to_datetime(fresh[dc]))
    common = ex.index.intersection(fr.index)
    if len(common) > 0:
        ex_close = pd.to_numeric(ex.loc[common, close_col], errors="coerce")
        fr_close = pd.to_numeric(fr.loc[common, close_col], errors="coerce")
        rel_diff = (ex_close - fr_close).abs() / ex_close.abs().replace(0, pd.NA)
        if rel_diff.isna().any() or (rel_diff > REL_CLOSE_TOL).any():
            return None, False
    merged = pd.concat([existing, fresh], ignore_index=True)
    merged[dc] = pd.to_datetime(merged[dc])
    merged = merged.drop_duplicates(subset=[dc], keep="last").sort_values(dc).reset_index(drop=True)
    return merged, True


def update_one(code, market, kind, out_path, target_day, args):
    """返回状态字符串: ok_new / append / refetch / skip_uptodate / skip_empty / fail"""
    if os.path.exists(out_path):
        try:
            existing = pd.read_parquet(out_path)
        except Exception as e:
            # 切片损坏（如写入被中断）→ 视同新标的走全量重拉，自愈
            print(f"  [警告] {code} 切片损坏({type(e).__name__})，全量重拉")
            existing = None
    else:
        existing = None

    dc = _date_col(market)

    schema_kind = _schema_kind(market, kind)
    calendars = _INDEX_SESSION_CALENDARS.get(code, ("XSHG",)) if kind == "index" else ("XSHG",)

    if existing is None or existing.empty:
        # 新标的（tdx_db 无该切片）→ 全量拉取
        df = tf.fetch_daily(code, start="20100101", end=target_day.strftime("%Y%m%d"),
                             market=market, kind=kind)
        df = _drop_incomplete_today(df, market, target_day)
        df = validate_schema(df, schema_kind, symbol=code, source="tdx_full")
        if df is None or df.empty:
            return "skip_empty", None
        atomic_write(df, out_path)
        return "ok_new", "tdx"

    last_date = pd.to_datetime(existing[dc]).max().normalize()
    gap = _first_internal_gap(existing[dc], target_day, calendars) if market == "A" else None
    if last_date >= target_day and gap is None:
        return "skip_uptodate", None

    # 重叠校验增量：start 设在库内最后日期前几根 bar；有内部缺口则从缺口前起取，一并补上
    start_ts = last_date if gap is None else min(last_date, gap)
    start = (start_ts - pd.Timedelta(days=10)).strftime("%Y%m%d")
    end = target_day.strftime("%Y%m%d")
    fresh = tf.fetch_daily(code, start=start, end=end, market=market, kind=kind)
    fresh = _drop_incomplete_today(fresh, market, target_day)
    if market == "A" and _client_missing(fresh, dc, start_ts, target_day, calendars):
        # 客户端本地缺这段（常见于细分指数），让它从服务器补拉后再取一次；个股停牌也会走到这里，只是白刷一次
        tf.refresh_daily_cache(code, market)
        fresh = _drop_incomplete_today(
            tf.fetch_daily(code, start=start, end=end, market=market, kind=kind), market, target_day)
    fresh = validate_schema(fresh, schema_kind, symbol=code, source="tdx_incremental")
    if fresh is None or fresh.empty:
        return "skip_empty", None

    # 指数/ETF 不停牌：新数据与库尾之间缺交易日 = 客户端没下载这只的盘后日线（2026-09-24 实测
    # 389 只细分指数只返回「当天一根」）。宁可停在库尾（匹配时由补缺降级链临时补尾），也不接一根孤 bar 造空档。
    # 个股有停牌、单只分不清，靠 run_kind 开跑前的客户端覆盖探针兜底。
    if market == "A" and kind != "stock":
        got = set(pd.to_datetime(fresh[dc]).dt.normalize())
        if _sessions(last_date + pd.Timedelta(days=1), max(got), calendars) - got:
            return "skip_gap", None

    merged, matched = overlap_check_and_merge(existing, fresh, market)
    if matched:
        atomic_write(merged, out_path)
        return "append", "tdx"

    # 重叠校验不通过 → 全量重拉整体原子覆盖（除权/数据修正）
    full = tf.fetch_daily(code, start="20100101", end=end, market=market, kind=kind)
    full = _drop_incomplete_today(full, market, target_day)
    full = validate_schema(full, schema_kind, symbol=code, source="tdx_refetch")
    if full is None or full.empty:
        return "fail", None
    atomic_write(full, out_path)
    return "refetch", "tdx"


def weekly_overlap_merge(existing, fresh):
    """周K版重叠校验 + 合并（A 股 8 列 schema，日期列=「日期」）。

    与日线的差异：
    - 库内最后一根不参与比对——上次落盘时可能是未完成周，收盘价合法变动；
    - 合并时 fresh 窗口内的旧行整段替换（未完成周补全后 bar 日期可能后移，
      按日期 drop_duplicates 去不掉旧的半根 bar，必须整段换）。
    返回 (merged_df_or_None, matched_bool)；matched=False → 调用方全量重拉。
    """
    dc = "日期"
    ex_dates = pd.to_datetime(existing[dc])
    last_ex = ex_dates.max()
    ex = existing.set_index(ex_dates)
    fr = fresh.set_index(pd.to_datetime(fresh[dc]))
    common = ex.index.intersection(fr.index)
    common = common[common < last_ex]  # 排除库内最后一根（可能是未完成周）
    if len(common) > 0:
        ex_close = pd.to_numeric(ex.loc[common, "收盘"], errors="coerce")
        fr_close = pd.to_numeric(fr.loc[common, "收盘"], errors="coerce")
        rel_diff = (ex_close - fr_close).abs() / ex_close.abs().replace(0, pd.NA)
        if rel_diff.isna().any() or (rel_diff > REL_CLOSE_TOL_W).any():
            return None, False
    kept = existing[ex_dates < fr.index.min()]  # fresh 窗口内旧行整段替换
    merged = pd.concat([kept, fresh], ignore_index=True)
    merged[dc] = pd.to_datetime(merged[dc])
    merged = merged.drop_duplicates(subset=[dc], keep="last").sort_values(dc).reset_index(drop=True)
    return merged, True


def update_one_weekly(code, kind, out_path, target_day, args):
    """周K增量（仅 A 股 stock/index）。返回状态同 update_one。

    要点：最后一根周K可能是未完成周 → 只要目标交易日比库内最后 bar 新，
    就带 ~8 周重叠窗口重取，fresh 整段覆盖尾部（含重取最后一根）。
    未完成周照常落盘，排除由匹配层负责（契约）。
    """
    tf_kind = "stock" if kind == "stock_weekly" else "index"
    schema_kind = _schema_kind("A", tf_kind)
    if os.path.exists(out_path):
        try:
            existing = pd.read_parquet(out_path)
        except Exception as e:
            print(f"  [警告] {code} 周K切片损坏({type(e).__name__})，全量重拉")
            existing = None
    else:
        existing = None

    end = target_day.strftime("%Y%m%d")
    if existing is None or existing.empty:
        df = tf.fetch_weekly(code, start="20100101", end=end, market="A", kind=tf_kind)
        df = validate_schema(df, schema_kind, symbol=code, source="tdx_weekly_full")
        if df is None or df.empty:
            return "skip_empty", None
        atomic_write(df, out_path)
        return "ok_new", "tdx"

    last_date = pd.to_datetime(existing["日期"]).max().normalize()
    today = pd.Timestamp.today().normalize()
    calendars = _INDEX_SESSION_CALENDARS.get(code, ("XSHG",)) if tf_kind == "index" else ("XSHG",)
    gap = _first_weekly_gap(existing["日期"], target_day, calendars)
    # last_date<=today 防御 TDX 把未完成周 bar 标为未来的周末日：
    # 若 bar 日期在未来，说明标签不含「数据截至日」信息，保守起见照常重取。
    if last_date >= target_day and last_date <= today and gap is None:
        return "skip_uptodate", None

    # 有缺周时从缺口前 8 周起取：fresh 窗口整段替换旧行，顺带清掉残留的半截周 bar
    start_ts = last_date if gap is None else min(last_date, gap)
    start = (start_ts - pd.Timedelta(weeks=8)).strftime("%Y%m%d")
    fresh = tf.fetch_weekly(code, start=start, end=end, market="A", kind=tf_kind)
    fresh = validate_schema(fresh, schema_kind, symbol=code, source="tdx_weekly_incremental")
    if fresh is None or fresh.empty:
        return "skip_empty", None

    merged, matched = weekly_overlap_merge(existing, fresh)
    if matched:
        atomic_write(merged, out_path)
        return "append", "tdx"

    # 重叠校验不通过 → 除权/数据修正 → 全量重拉整体原子覆盖
    full = tf.fetch_weekly(code, start="20100101", end=end, market="A", kind=tf_kind)
    full = validate_schema(full, schema_kind, symbol=code, source="tdx_weekly_refetch")
    if full is None or full.empty:
        return "fail", None
    atomic_write(full, out_path)
    return "refetch", "tdx"


def sync_index_manifest(db_root):
    """同步指数中文名 manifest 到 tdx_db（仅供名称映射用，日期字段不准确，忽略即可）。

    开发机：quant_data/index_slice_manifest.json 存在 → 复制覆盖 tdx_db 内的副本。
    端用户机：源不存在（数据包未含此文件）→ 保留 tdx_db 内已有副本，不报错。
    """
    src = os.path.join(_cfg.QUANT_DATA, "index_slice_manifest.json")
    if not os.path.exists(src):
        return
    dst_dir = os.path.join(db_root, "quant_data")
    os.makedirs(dst_dir, exist_ok=True)
    shutil.copy2(src, os.path.join(dst_dir, "index_slice_manifest.json"))


def sync_us_one(code, src_dir, out_dir):
    """美股：不调 TDX，现有源副本比 tdx_db 副本新则覆盖。"""
    src_path = os.path.join(src_dir, f"{code}.parquet")
    out_path = os.path.join(out_dir, f"{code}.parquet")
    if not os.path.exists(src_path):
        return "skip_empty"
    if os.path.exists(out_path) and os.path.getmtime(out_path) >= os.path.getmtime(src_path):
        return "skip_uptodate"
    shutil.copyfile(src_path, out_path)
    return "append"


def run_kind(kind, args, db_root, target_day, provenance, dlq_path, state):
    market, k = KIND_KEYS[kind]
    src_dir = SRC_SLICES[(market, k)]
    weekly = kind in WEEKLY_KINDS
    sub = WEEKLY_OUT_SUBDIR[kind] if weekly else OUT_SUBDIR[(market, k)]
    out_dir = os.path.join(db_root, sub)
    os.makedirs(out_dir, exist_ok=True)

    codes = args.codes or list_codes(market, k)
    if args.limit > 0:
        codes = codes[:args.limit]

    # done 集合的 key 带 kind 前缀（f"{kind}:{code}"）——同一代码在 stock/stock_weekly
    # 等多个 kind 下都会出现，不带前缀会导致周K误判为日线已完成而被跳过。
    state.set_phase(kind, total=len(codes))
    resumed_skip = sum(1 for c in codes if state.is_done(f"{kind}:{c}"))
    if state.resumed and resumed_skip:
        print(f"  [{kind}] 从上次中断处续跑，已完成 {resumed_skip}/{len(codes)}，跳过已完成部分")

    counts = {"ok_new": 0, "append": 0, "refetch": 0, "skip_uptodate": 0,
              "skip_empty": 0, "skip_gap": 0, "skip_provenance": 0, "fail": 0}
    failed = []
    t0 = time.time()
    print(f"[TDX增量] kind={kind} 标的={len(codes)} 输出={out_dir}")

    missing = client_coverage_missing(kind, db_root, target_day)
    if missing:
        rng = f"{missing[0]:%Y-%m-%d}~{missing[-1]:%Y-%m-%d}"
        print(f"[错误] 通达信客户端本地缺 {len(missing)} 个交易日的日线（{rng}），本类({kind})中止、未写任何数据。\n"
              f"       请在通达信客户端「系统 → 盘后数据下载」补齐沪深日线后重跑。")
        return {"kind": kind, "total": len(codes), "elapsed_sec": 0, **counts,
                "aborted": f"客户端缺盘后数据 {rng}", "failed_sample": []}

    for i, code in enumerate(codes, 1):
        key = f"{kind}:{code}"
        if state.is_done(key):
            continue

        prov = provenance.get(code)
        if not args.codes and kind != "us" and prov not in (None, "tdx"):
            # legacy_fallback/existing_source 默认跳过（退市股，TDX 无数据）；
            # us 除外——US 副本 provenance 即为 existing_source，同步靠 mtime 判断
            counts["skip_provenance"] += 1
            state.mark(key, "skip", reason="provenance")
            continue

        out_path = os.path.join(out_dir, f"{code}.parquet")

        if kind == "us":
            reason = ""
            try:
                status = sync_us_one(code, src_dir, out_dir)
            except Exception as e:
                status = "fail"
                reason = f"{type(e).__name__}: {e}"
                failed.append({"code": code, "kind": kind, "reason": reason})
            counts[status] = counts.get(status, 0) + 1
            state.mark(key, _STATUS_TO_MARK.get(status, "fail"), reason=reason or status)
            continue

        reason = ""
        try:
            if weekly:
                status, new_prov = update_one_weekly(code, kind, out_path, target_day, args)
            else:
                status, new_prov = update_one(code, market, k, out_path, target_day, args)
            if new_prov:
                # 周K provenance 用独立键（code@w），不污染日线键（tdx_update 的
                # skip_provenance 与回退判定都依赖日线键语义）
                provenance[f"{code}@w" if weekly else code] = new_prov
        except Exception as e:
            status = "fail"
            reason = f"{type(e).__name__}: {e}"
            failed.append({"code": code, "kind": kind, "reason": reason})
        counts[status] = counts.get(status, 0) + 1
        state.mark(key, _STATUS_TO_MARK.get(status, "fail"), reason=reason or status)

        if i % 50 == 0 or i == len(codes):
            el = time.time() - t0
            rate = i / el if el else 0
            eta = (len(codes) - i) / rate / 60 if rate else 0
            print(f"  {i}/{len(codes)}  {counts}  {rate:.1f}/s  eta={eta:.1f}min")

    for rec in failed:
        rec["ts"] = dt.datetime.now().isoformat(timespec="seconds")
        with open(dlq_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    elapsed = round(time.time() - t0, 1)
    print(f"[{kind}] 完成 {counts}  耗时={elapsed}s")
    return {"kind": kind, "total": len(codes), "elapsed_sec": elapsed, **counts,
            "failed_sample": failed[:20]}


def main():
    ap = argparse.ArgumentParser()
    # 周K（stock_weekly/index_weekly）跟日线一起默认执行，TDX_ONLY 端用户同样需要
    ap.add_argument("--kinds", nargs="*",
                     default=["stock", "index", "etf", "us", "stock_weekly", "index_weekly"],
                     choices=["stock", "index", "etf", "us", "stock_weekly", "index_weekly"])
    ap.add_argument("--codes", nargs="*", help="指定裸代码（调试用）；缺省=按 kind 全量")
    ap.add_argument("--limit", type=int, default=0, help=">0 时每个 kind 只处理前 N 只（验证用）")
    ap.add_argument("--db-root", default=None, help="默认 DATA_DIR 下 tdx_db（dev 态=项目根）；测试时指向沙箱目录")
    ap.add_argument("--no-build", action="store_true", help="跳过宽表重建")
    ap.add_argument("--no-resume", action="store_true", help="忽略断点续传 checkpoint，强制全量重跑")
    args = ap.parse_args()

    # 端用户版（TDX_ONLY）：美股走 default 源，tdx_db 不维护美股镜像副本
    # （客户数据包已排除 tdx_db/us 与 tdx_db/quant_data/us，同步只会白白复制 ~440MB）
    if _cfg.TDX_ONLY and "us" in args.kinds:
        args.kinds = [k for k in args.kinds if k != "us"]
        print("[TDX增量] TDX_ONLY 模式：跳过美股镜像同步（美股走默认源）")

    default_db_root = os.path.join(_cfg.DATA_DIR, "tdx_db")
    db_root = args.db_root or default_db_root
    is_default_root = (os.path.abspath(db_root) == default_db_root)
    if not is_default_root and not args.no_build:
        print(f"[提示] --db-root 非默认({db_root})，强制 --no-build（tdx_build.py 硬编码写生产 tdx_db，不安全）")
        args.no_build = True

    # 客户端在线探测（早失败，明确报错）
    try:
        tf._ensure_tq()
    except Exception as e:
        print(f"[错误] 无法连接通达信客户端，可能原因：\n"
              f"  1) 通达信客户端未启动或未登录，请先启动并登录客户端；\n"
              f"  2) 通达信安装路径非默认 D:\\tdx，请设置环境变量 TDX_PYPLUGINS_USER "
              f"指向通达信安装目录下的 PYPlugins\\user 子目录后重试。\n"
              f"({type(e).__name__}: {e})",
              file=sys.stderr)
        sys.exit(1)

    os.makedirs(db_root, exist_ok=True)
    dlq_path = os.path.join(db_root, "dlq.jsonl")
    prov_path = os.path.join(db_root, "provenance.json")
    provenance = {}
    if os.path.exists(prov_path):
        try:
            provenance = json.load(open(prov_path, encoding="utf-8"))
        except Exception:
            provenance = {}

    sync_index_manifest(db_root)

    target_day = target_trading_day()
    print(f"[TDX增量] 目标交易日={target_day.strftime('%Y-%m-%d')} db_root={db_root}")

    state = UpdateState(job="tdx_update", target_date=target_day.strftime("%Y-%m-%d"),
                         total=0, resume=not args.no_resume)
    if state.resumed:
        print(f"[TDX增量] 从上次中断处续跑，已完成 {state.done_count} 项（跨 kind 累计），跳过已完成部分")

    t0 = time.time()
    results = []
    try:
        for kind in args.kinds:
            results.append(run_kind(kind, args, db_root, target_day, provenance, dlq_path, state))
            # 每个 kind 结束后立即落盘 provenance（而非全部跑完才一次性写），
            # 避免中途崩溃丢失本次已完成 kind 的 provenance 记录（已知缺陷修复）。
            tf.atomic_write_json(provenance, prov_path, ensure_ascii=False, indent=0)

        if not args.no_build:
            print("\n===== 重建宽表 =====")
            import tdx_build
            # 只重建本次更新过的宽表：A 股宽表读个股+指数切片，美股宽表读 us 切片
            # （周线切片由 app 直接读，不进宽表；ETF 宽表 2026-09-24 已删，无人使用）
            build_targets = []
            if {"stock", "index"} & set(args.kinds):
                build_targets.append(("A", tdx_build.build_a))
            if "us" in args.kinds and not _cfg.TDX_ONLY:  # 客户无 tdx_db 美股镜像
                build_targets.append(("US", tdx_build.build_us))
            for name, fn in build_targets:
                try:
                    fn()
                except Exception as e:
                    print(f"[宽表重建失败] {name}: {type(e).__name__}: {e}")

        total_elapsed = round(time.time() - t0, 1)
        summary = {
            "ts": dt.datetime.now().isoformat(timespec="seconds"),
            "target_trading_day": target_day.strftime("%Y-%m-%d"),
            "db_root": db_root,
            "results": results,
            "total_elapsed_sec": total_elapsed,
        }
        sp = os.path.join(db_root, f"update_summary_{dt.datetime.now():%Y%m%d_%H%M%S}.json")
        tf.atomic_write_json(summary, sp, ensure_ascii=False, indent=2)
        print(f"\n[全部完成] 耗时={total_elapsed}s  汇总={sp}")
    except KeyboardInterrupt:
        state.finish(status="stopped", message="用户中断")
        raise
    except Exception as e:
        state.finish(status="failed", message=str(e)[:200])
        raise
    else:
        state.finish(status="done", message="")


if __name__ == "__main__":
    main()
