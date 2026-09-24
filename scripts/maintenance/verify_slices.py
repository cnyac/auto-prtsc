"""全库缺口/新鲜度/manifest 一致性只读体检脚本。

只读扫描 quant_data/ 与 tdx_db/quant_data/ 下的全部 parquet 切片，
绝不修改、写入或删除任何数据文件（parquet / manifest / 宽表一律不碰）。

用法：
    python scripts/maintenance/verify_slices.py
    python scripts/maintenance/verify_slices.py --libs a_stock,us_stock
    python scripts/maintenance/verify_slices.py --out report.txt --json report.json
    python scripts/maintenance/verify_slices.py --gap-window-days 3650
    python scripts/maintenance/verify_slices.py --libs a_stock --check-suspension --suspension-sample-size 200

重要方法论说明（内部缺口 vs 停牌，2026-07-28 补充）：
    "交易日历上是交易日、但切片里没有该日" 这一条件同时覆盖两种完全不同的情况：
      1) 停牌——该股当日本就没有行情，切片没有该日是正确的，不是数据问题；
      2) 真缺失——该股当日有交易，管道漏了，是真 bug。
    默认输出的 gap_total_missing_days / gap_top30 等字段是"未区分停牌的日历缺口"，
    数字会把大量合法停牌计入，不能直接当作"数据质量问题"解读，只能当作需要
    进一步核验的候选池。要区分两者，加 --check-suspension（仅对个股库 a_stock/
    tdx_stock 生效，指数/ETF/美股不存在"停牌"这个机制，不适用该分类），会调用
    Tushare pro.suspend_d 交叉核验，产出 suspension_explained_days（停牌可解释）/
    real_gap_days（真缺口，未被停牌记录覆盖）/ indeterminate_days（无法判定，
    suspend_d 对该代码/时段没有返回记录，可能是真的从未停牌，也可能是覆盖盲区，
    不强行归类）。该开关默认关闭（需要调用 Tushare API，有配额/耗时成本）；
    候选池若超过 --suspension-sample-size，会做分层抽样（而不是全量核验），
    抽样结果只是估算，不是普查，报告里会明确标注样本量。

性能设计说明（内部缺口检测）：
    CLAUDE.md 建议“逐相邻日期对”调用 trade_cal.missing_sessions 判定缺口。
    实测单次 missing_sessions 调用约 150us；若真对每个切片的每一对相邻日期
    都调用一次，7000+ 切片 × 年均约 240 个交易日 × 16 年 ≈ 2000 万次调用，
    实测将耗时数十分钟，远超“3 分钟内跑完”的硬性要求。
    本脚本改为等价的批量算法：对每个市场（XSHG/XNYS）只调用一次
    trade_cal._cal(market).sessions_in_range(...) 取得该市场全历史交易日
    数组（复用 trade_cal 内部同一个日历对象，不重新实现节假日逻辑），
    然后对每个切片用 numpy 做向量化 setdiff，结果与“逐相邻日期对调用
    missing_sessions 再取并集”完全等价，只是把 2000 万次 Python 调用
    压缩成向量化数组运算。
"""
import argparse
import concurrent.futures as cf
import datetime as dt
import io
import json
import os
import random
import sys
import time

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

import config  # noqa: E402
import trade_cal  # noqa: E402

TDX_DB = os.path.join(ROOT, "tdx_db")  # 与 scripts/tdx/tdx_backfill.py 保持一致的路径约定

WORKERS = 12

# ---------------------------------------------------------------------------
# 库定义：8 个核心库（做缺口/尾部落后/manifest 一致性判定）+ 2 个 TDX 周K库（仅统计）
# ---------------------------------------------------------------------------
CORE_LIBS = {
    "a_stock": dict(
        dir=os.path.join(config.QUANT_DATA, "slices"),
        date_col="日期", market="XSHG",
        manifest=os.path.join(config.QUANT_DATA, "slice_manifest.json"),
        label="A股个股",
    ),
    "a_index": dict(
        dir=os.path.join(config.QUANT_DATA, "index_slices"),
        date_col="日期", market="XSHG",
        manifest=os.path.join(config.QUANT_DATA, "index_slice_manifest.json"),
        label="A股指数",
    ),
    "a_etf": dict(
        dir=os.path.join(config.QUANT_DATA, "etf_slices"),
        date_col="日期", market="XSHG",
        manifest=os.path.join(config.QUANT_DATA, "etf_slice_manifest.json"),
        label="A股ETF",
    ),
    "us_stock": dict(
        dir=os.path.join(config.QUANT_DATA, "us", "slices"),
        date_col="date", market="XNYS",
        manifest=os.path.join(config.QUANT_DATA, "us", "slice_manifest.json"),
        label="美股",
    ),
    "tdx_stock": dict(
        dir=os.path.join(TDX_DB, "quant_data", "slices"),
        date_col="日期", market="XSHG",
        manifest=None,
        label="TDX个股",
    ),
    "tdx_index": dict(
        dir=os.path.join(TDX_DB, "quant_data", "index_slices"),
        date_col="日期", market="XSHG",
        manifest=os.path.join(TDX_DB, "quant_data", "index_slice_manifest.json"),
        label="TDX指数",
    ),
    "tdx_etf": dict(
        dir=os.path.join(TDX_DB, "quant_data", "etf_slices"),
        date_col="日期", market="XSHG",
        manifest=None,
        label="TDX ETF",
    ),
    "tdx_us": dict(
        dir=os.path.join(TDX_DB, "quant_data", "us", "slices"),
        date_col="date", market="XNYS",
        manifest=None,
        label="TDX美股镜像",
    ),
}

WEEKLY_LIBS = {
    "tdx_stock_weekly": dict(
        dir=os.path.join(TDX_DB, "quant_data", "slices_weekly"),
        date_col="日期", label="TDX个股周K",
    ),
    "tdx_index_weekly": dict(
        dir=os.path.join(TDX_DB, "quant_data", "index_slices_weekly"),
        date_col="日期", label="TDX指数周K",
    ),
}

ALL_LIB_NAMES = list(CORE_LIBS.keys()) + list(WEEKLY_LIBS.keys())

# 只有个股才有"停牌"这个机制；指数/ETF/美股的日历缺口不适用停牌解释，
# --check-suspension 只对这两个库生效。
SUSPENSION_APPLICABLE_LIBS = {"a_stock", "tdx_stock"}


# ---------------------------------------------------------------------------
# 目标交易日（本脚本自行计算，不 import a/update.py 或 us/update.py 以免触发副作用）
# ---------------------------------------------------------------------------
def _target_trading_day_a():
    """A股盘中保护：15:30 前用上一交易日，之后用当日（非交易日则回退）。"""
    now = dt.datetime.now()
    cutoff = now.replace(hour=15, minute=30, second=0, microsecond=0)
    t = now.date() if now >= cutoff else now.date() - dt.timedelta(days=1)
    while not trade_cal.is_trading_day(t, "XSHG"):
        t -= dt.timedelta(days=1)
    return pd.Timestamp(t)


def _target_trading_day_us():
    """美股盘中保护：美东 16:00 前用上一交易日，之后用当日（非交易日则回退）。"""
    try:
        import pytz
        et = pytz.timezone("America/New_York")
        now_et = dt.datetime.now(et)
        t = now_et.date() if now_et.hour >= 16 else now_et.date() - dt.timedelta(days=1)
    except Exception:
        # pytz 不可用时的保守退化：用本地时间减一天，仅影响“尾部落后”这个诊断指标本身，
        # 不影响任何数据文件。
        t = dt.datetime.now().date() - dt.timedelta(days=1)
    while not trade_cal.is_trading_day(t, "XNYS"):
        t -= dt.timedelta(days=1)
    return pd.Timestamp(t)


def get_target_dates():
    return {"XSHG": _target_trading_day_a(), "XNYS": _target_trading_day_us()}


def get_full_sessions():
    """每个市场只算一次的全历史交易日数组（sorted, datetime64[ns]）。"""
    out = {}
    for market in ("XSHG", "XNYS"):
        cal = trade_cal._cal(market)
        sessions = cal.sessions_in_range(cal.first_session, cal.last_session)
        out[market] = np.asarray(sessions.values, dtype="datetime64[ns]")
    return out


# ---------------------------------------------------------------------------
# 单个切片读取（只读日期列）
# ---------------------------------------------------------------------------
def _read_dates(fp, date_col):
    df = pd.read_parquet(fp, columns=[date_col])
    raw = pd.to_datetime(df[date_col]).values.astype("datetime64[ns]")
    dirty_count = int(np.isnat(raw).sum())  # 日期列为 NaT 的脏行数（只统计，不写回文件）
    arr = raw[~np.isnat(raw)]
    arr = np.unique(arr)  # 排序 + 去重
    return arr, dirty_count


def _cluster_missing(missing_arr, full_arr):
    """把缺失的交易日（missing_arr，是 full_arr 的子集）按在 full_arr 中的
    连续下标分组，每组即一次“缺口事件”，返回 [(start, end), ...]。"""
    if len(missing_arr) == 0:
        return []
    idx = np.searchsorted(full_arr, missing_arr)
    clusters = []
    start = 0
    for i in range(1, len(idx)):
        if idx[i] - idx[i - 1] != 1:
            clusters.append((missing_arr[start], missing_arr[i - 1]))
            start = i
    clusters.append((missing_arr[start], missing_arr[-1]))
    return clusters


# ---------------------------------------------------------------------------
# 停牌交叉核验（可选，--check-suspension 开启）
# 用 Tushare pro.suspend_d 把"日历缺口"拆成 停牌可解释 / 真缺口 / 无法判定。
# 只读接口调用，不写任何本地数据文件。
# ---------------------------------------------------------------------------
def _to_ts_code(code):
    """裸代码 -> Tushare ts_code。沪市 6 开头 .SH；北交所 4/8/92 开头 .BJ；其余 .SZ。"""
    if code.startswith("6"):
        return code + ".SH"
    if code.startswith(("4", "8", "92")):
        return code + ".BJ"
    return code + ".SZ"


def _select_suspension_sample(gap_records, sample_size, seed):
    """gap_records: [(stem, missing_days), ...]。

    候选池 <= sample_size 时全量核验（不抽样，无需推断）。
    超过时分层抽样：先按 missing_days 分三档（大>=100 / 中10-99 / 小<10），
    大档里最严重的一批（最值得马上确认的候选）确定性纳入，
    其余名额按各档剩余数量比例随机抽取（seed 固定，可复现）。
    返回 (codes_to_check, is_sampled)。
    """
    total = len(gap_records)
    if total <= sample_size:
        return [s for s, _ in gap_records], False

    large = sorted([(s, n) for s, n in gap_records if n >= 100], key=lambda x: -x[1])
    medium = [(s, n) for s, n in gap_records if 10 <= n < 100]
    small = [(s, n) for s, n in gap_records if n < 10]

    worst_k = min(40, len(large), max(1, sample_size // 4))
    deterministic = [s for s, _ in large[:worst_k]]

    rng = random.Random(seed)
    pools = {
        "large": [s for s, _ in large[worst_k:]],
        "medium": [s for s, _ in medium],
        "small": [s for s, _ in small],
    }
    remaining_budget = max(0, sample_size - len(deterministic))
    total_pool = sum(len(v) for v in pools.values()) or 1
    picked = list(deterministic)
    for pool in pools.values():
        if not pool:
            continue
        n_take = min(len(pool), round(remaining_budget * len(pool) / total_pool))
        picked.extend(pool if n_take >= len(pool) else rng.sample(pool, n_take))
    return picked, True


def _fetch_suspend_s_dates(pro, ts_code, start_date, end_date, throttle_s=0.15):
    """返回 (suspend_date_set, resume_date_set, raw_row_count, error_str_or_None)。
    suspend_date_set: suspend_type=='S'（全天停牌）的 trade_date 集合（'YYYYMMDD' 字符串）。
    """
    try:
        df = pro.suspend_d(ts_code=ts_code, start_date=start_date, end_date=end_date)
    except Exception as e:
        return set(), set(), 0, f"{type(e).__name__}: {e}"
    finally:
        time.sleep(throttle_s)
    if df is None or len(df) == 0:
        return set(), set(), 0, None
    s_dates = set(df.loc[df["suspend_type"] == "S", "trade_date"].tolist())
    r_dates = set(df.loc[df["suspend_type"] == "R", "trade_date"].tolist())
    return s_dates, r_dates, len(df), None


def run_suspension_check(missing_by_stem, sample_size, seed):
    """对 missing_by_stem（stem -> 缺失日期 numpy 数组）做停牌交叉核验。

    返回 dict，字段见 scan_core_library 里的使用处。真缺口 TOP30 只在"已核验"的
    代码范围内排名——抽样模式下不代表全体候选池里最严重的 30 只，只是"已确认为
    真缺口"里最严重的 30 只（其余候选池未核验，既不能排除也不能确认）。
    """
    import tushare as ts  # 延迟导入：不开启该功能时不引入 tushare 依赖

    pro = ts.pro_api(config.TUSHARE_TOKEN)

    gap_records = [(s, len(v)) for s, v in missing_by_stem.items()]
    checked_codes, is_sampled = _select_suspension_sample(gap_records, sample_size, seed)

    per_code = {}
    api_errors = {}
    for code in checked_codes:
        missing = missing_by_stem[code]
        md = pd.to_datetime(missing)
        start = (md.min() - pd.Timedelta(days=3)).strftime("%Y%m%d")
        end = (md.max() + pd.Timedelta(days=3)).strftime("%Y%m%d")
        s_dates, r_dates, raw_rows, err = _fetch_suspend_s_dates(pro, _to_ts_code(code), start, end)
        if err is not None:
            api_errors[code] = err
            continue
        missing_fmt = [pd.Timestamp(d).strftime("%Y%m%d") for d in missing]
        explained = sum(1 for d in missing_fmt if d in s_dates)
        real_gap = 0
        indeterminate = 0
        if raw_rows == 0:
            # suspend_d 对该代码/时段完全没有记录：可能是真的从没停牌过（不适用），
            # 也可能是覆盖盲区。不强行归类为真缺口，标记为"无法判定"。
            indeterminate = len(missing_fmt) - explained
        else:
            real_gap = len(missing_fmt) - explained
        per_code[code] = dict(
            missing_days=len(missing_fmt), explained=explained,
            real_gap=real_gap, indeterminate=indeterminate, raw_suspend_rows=raw_rows,
        )

    total_missing_checked = sum(v["missing_days"] for v in per_code.values())
    total_explained = sum(v["explained"] for v in per_code.values())
    total_real_gap = sum(v["real_gap"] for v in per_code.values())
    total_indeterminate = sum(v["indeterminate"] for v in per_code.values())

    real_gap_ranked = sorted(
        ((c, v["real_gap"]) for c, v in per_code.items() if v["real_gap"] > 0),
        key=lambda x: -x[1],
    )

    return dict(
        candidate_pool_size=len(gap_records),
        checked_codes=len(per_code),
        is_sampled=is_sampled,
        api_error_count=len(api_errors),
        api_error_sample={k: api_errors[k] for k in list(api_errors)[:10]},
        total_missing_checked=int(total_missing_checked),
        suspension_explained_days=int(total_explained),
        real_gap_days=int(total_real_gap),
        indeterminate_days=int(total_indeterminate),
        real_gap_top30=[
            {"code": c, "real_gap_days": n, "missing_days": per_code[c]["missing_days"],
             "explained_days": per_code[c]["explained"]}
            for c, n in real_gap_ranked[:30]
        ],
    )


def scan_core_library(name, cfg, target_dates, full_sessions, gap_window_days, suspension_opts=None):
    dir_path = cfg["dir"]
    result = {
        "name": name, "label": cfg["label"], "dir": dir_path,
        "status": "ok", "market": cfg["market"],
    }
    if not os.path.isdir(dir_path):
        result["status"] = "missing_dir"
        return result

    files = sorted(f for f in os.listdir(dir_path) if f.endswith(".parquet"))
    result["slice_count"] = len(files)
    if not files:
        result["status"] = "empty_dir"
        return result

    date_col = cfg["date_col"]
    market = cfg["market"]
    full = full_sessions[market]
    target_date = np.datetime64(target_dates[market], "ns")

    dates_by_stem = {}
    read_errors = []
    empty_slices = []
    dirty_rows = []  # [(stem, dirty_count), ...] 日期列存在 NaT 脏行的切片（值本身不被使用，只统计）

    def _job(fname):
        fp = os.path.join(dir_path, fname)
        stem = fname[:-len(".parquet")]
        try:
            arr, dirty = _read_dates(fp, date_col)
            return stem, arr, dirty, None
        except Exception as e:
            return stem, None, 0, f"{type(e).__name__}: {e}"

    t0 = time.time()
    done = 0
    with cf.ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = [ex.submit(_job, f) for f in files]
        for fut in cf.as_completed(futs):
            stem, arr, dirty, err = fut.result()
            done += 1
            if done % 500 == 0 or done == len(files):
                print(f"  [{name}] 已读取 {done}/{len(files)}"
                      f"（{time.time()-t0:.1f}s）")
            if err is not None:
                read_errors.append({"code": stem, "error": err})
                continue
            if dirty > 0:
                dirty_rows.append((stem, dirty))
            if len(arr) == 0:
                empty_slices.append(stem)
                continue
            dates_by_stem[stem] = arr

    result["read_errors"] = read_errors
    result["empty_slices"] = empty_slices
    dirty_rows.sort(key=lambda x: -x[1])
    result["dirty_row_slice_count"] = len(dirty_rows)
    result["dirty_row_total"] = sum(x[1] for x in dirty_rows)
    result["dirty_row_top20"] = [{"code": s, "dirty_rows": c} for s, c in dirty_rows[:20]]

    total_rows = sum(len(a) for a in dates_by_stem.values())
    all_min = min((a[0] for a in dates_by_stem.values()), default=None)
    all_max = max((a[-1] for a in dates_by_stem.values()), default=None)
    result["total_rows"] = int(total_rows)
    result["date_range"] = [
        pd.Timestamp(all_min).strftime("%Y-%m-%d") if all_min is not None else None,
        pd.Timestamp(all_max).strftime("%Y-%m-%d") if all_max is not None else None,
    ]

    # ---- 尾部落后 ----
    lag_list = []  # (stem, latest_date, lag_trading_days)
    for stem, arr in dates_by_stem.items():
        latest = arr[-1]
        if latest >= target_date:
            continue
        idx_latest = np.searchsorted(full, latest, side="right")
        idx_target = np.searchsorted(full, target_date, side="right")
        lag = int(idx_target - idx_latest)
        if lag > 0:
            lag_list.append((stem, latest, lag))

    lag_days_arr = np.array([x[2] for x in lag_list]) if lag_list else np.array([])
    lag_list.sort(key=lambda x: -x[2])
    result["target_date"] = pd.Timestamp(target_date).strftime("%Y-%m-%d")
    result["stale_count"] = len(lag_list)
    result["stale_lag_median"] = float(np.median(lag_days_arr)) if len(lag_days_arr) else 0.0
    result["stale_lag_max"] = int(lag_days_arr.max()) if len(lag_days_arr) else 0
    result["stale_top20"] = [
        {"code": s, "latest_date": pd.Timestamp(d).strftime("%Y-%m-%d"), "lag_trading_days": l}
        for s, d, l in lag_list[:20]
    ]

    # ---- 内部缺口 ----
    if gap_window_days and gap_window_days > 0:
        window_start = target_date - np.timedelta64(gap_window_days, "D")
    else:
        window_start = None

    gap_list = []  # (stem, gap_days, gap_events, clusters_sample)
    missing_by_stem = {}  # stem -> 完整缺失日期数组（供停牌核验用，不仅仅是 TOP30）
    total_gap_days = 0
    for stem, arr in dates_by_stem.items():
        lo = arr[0]
        if window_start is not None and lo < window_start:
            lo = window_start
        hi = arr[-1]
        if lo >= hi:
            continue
        lo_i = np.searchsorted(full, lo, side="left")
        hi_i = np.searchsorted(full, hi, side="right")
        relevant_full = full[lo_i:hi_i]
        existing_mask = (arr >= lo) & (arr <= hi)
        existing = arr[existing_mask]
        missing = np.setdiff1d(relevant_full, existing, assume_unique=False)
        if len(missing) == 0:
            continue
        clusters = _cluster_missing(missing, full)
        total_gap_days += len(missing)
        gap_list.append((stem, len(missing), len(clusters), clusters))
        missing_by_stem[stem] = missing

    gap_list.sort(key=lambda x: -x[1])
    result["gap_slice_count"] = len(gap_list)
    result["gap_total_missing_days"] = int(total_gap_days)
    result["gap_total_events"] = int(sum(x[2] for x in gap_list))
    # 默认（未开 --check-suspension）字段名故意标注"未区分停牌"，避免被当成"缺口=bug"误读：
    # 这里面混合了合法停牌（该股当日本无行情）和真实管道漏抓两种完全不同的情况。
    result["gap_note"] = (
        "未区分停牌：以上数字把合法停牌（该股当日本无行情，不是数据问题）和真实缺失"
        "（管道漏抓，是 bug）混在一起统计，不能直接当作数据质量问题解读。"
        if name in SUSPENSION_APPLICABLE_LIBS
        else "该库不涉及个股停牌机制（指数/ETF/美股不适用），以上仍是未做任何解释拆分的原始日历缺口。"
    )
    result["gap_top30"] = [
        {
            "code": stem,
            "missing_days": gd,
            "gap_events": ge,
            "sample": [
                {
                    "start": pd.Timestamp(c[0]).strftime("%Y-%m-%d"),
                    "end": pd.Timestamp(c[1]).strftime("%Y-%m-%d"),
                }
                for c in clusters[:3]
            ],
        }
        for stem, gd, ge, clusters in gap_list[:30]
    ]

    # ---- 可选：停牌交叉核验，把上面的"日历缺口"拆成 停牌可解释/真缺口/无法判定 ----
    if suspension_opts and suspension_opts.get("enabled") and name in SUSPENSION_APPLICABLE_LIBS and gap_list:
        print(f"  [{name}] 停牌交叉核验中（候选池 {len(missing_by_stem)} 只）...")
        t_susp = time.time()
        result["suspension_check"] = run_suspension_check(
            missing_by_stem,
            suspension_opts.get("sample_size", 150),
            suspension_opts.get("seed", 42),
        )
        print(f"  [{name}] 停牌核验完成（{time.time()-t_susp:.1f}s，"
              f"核验 {result['suspension_check']['checked_codes']}/"
              f"{result['suspension_check']['candidate_pool_size']} 只）")

    # ---- manifest 一致性 ----
    manifest_path = cfg.get("manifest")
    if manifest_path and os.path.exists(manifest_path):
        try:
            with open(manifest_path, "r", encoding="utf-8") as f:
                manifest = json.load(f)
        except Exception as e:
            result["manifest_error"] = f"{type(e).__name__}: {e}"
        else:
            mismatches = []
            no_slice = 0
            checked = 0
            for key, val in manifest.items():
                if not isinstance(val, dict) or "latest_date" not in val:
                    continue
                checked += 1
                arr = dates_by_stem.get(key)
                if arr is None or len(arr) == 0:
                    no_slice += 1
                    continue
                try:
                    manifest_latest = pd.Timestamp(str(val["latest_date"]))
                except Exception:
                    continue
                actual_latest = pd.Timestamp(arr[-1])
                if manifest_latest.normalize() != actual_latest.normalize():
                    diff_days = int((actual_latest.normalize() - manifest_latest.normalize()).days)
                    mismatches.append((key, manifest_latest, actual_latest, diff_days))
            mismatches.sort(key=lambda x: -abs(x[3]))
            result["manifest_path"] = manifest_path
            result["manifest_entries_checked"] = checked
            result["manifest_no_matching_slice"] = no_slice
            result["manifest_mismatch_count"] = len(mismatches)
            result["manifest_mismatch_top30"] = [
                {
                    "code": k,
                    "manifest_latest_date": ml.strftime("%Y-%m-%d"),
                    "actual_latest_date": al.strftime("%Y-%m-%d"),
                    "diff_days": dd,
                }
                for k, ml, al, dd in mismatches[:30]
            ]
    else:
        result["manifest_path"] = None

    return result


def scan_weekly_library(name, cfg):
    dir_path = cfg["dir"]
    result = {"name": name, "label": cfg["label"], "dir": dir_path, "status": "ok"}
    if not os.path.isdir(dir_path):
        result["status"] = "missing_dir"
        return result

    files = sorted(f for f in os.listdir(dir_path) if f.endswith(".parquet"))
    result["slice_count"] = len(files)
    if not files:
        result["status"] = "empty_dir"
        return result

    date_col = cfg["date_col"]
    read_errors = []
    total_rows = 0
    all_min = None
    all_max = None
    dirty_rows = []

    def _job(fname):
        fp = os.path.join(dir_path, fname)
        stem = fname[:-len(".parquet")]
        try:
            arr, dirty = _read_dates(fp, date_col)
            return stem, arr, dirty, None
        except Exception as e:
            return stem, None, 0, f"{type(e).__name__}: {e}"

    t0 = time.time()
    done = 0
    with cf.ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = [ex.submit(_job, f) for f in files]
        for fut in cf.as_completed(futs):
            stem, arr, dirty, err = fut.result()
            done += 1
            if done % 500 == 0 or done == len(files):
                print(f"  [{name}] 已读取 {done}/{len(files)}"
                      f"（{time.time()-t0:.1f}s）")
            if err is not None:
                read_errors.append({"code": stem, "error": err})
                continue
            if dirty > 0:
                dirty_rows.append((stem, dirty))
            if len(arr) == 0:
                continue
            total_rows += len(arr)
            if all_min is None or arr[0] < all_min:
                all_min = arr[0]
            if all_max is None or arr[-1] > all_max:
                all_max = arr[-1]

    result["read_errors"] = read_errors
    dirty_rows.sort(key=lambda x: -x[1])
    result["dirty_row_slice_count"] = len(dirty_rows)
    result["dirty_row_total"] = sum(x[1] for x in dirty_rows)
    result["dirty_row_top20"] = [{"code": s, "dirty_rows": c} for s, c in dirty_rows[:20]]
    result["total_rows"] = int(total_rows)
    result["date_range"] = [
        pd.Timestamp(all_min).strftime("%Y-%m-%d") if all_min is not None else None,
        pd.Timestamp(all_max).strftime("%Y-%m-%d") if all_max is not None else None,
    ]
    result["note"] = "周K库仅统计切片数与日期区间，不做交易日缺口判定（未完成周合法）"
    return result


# ---------------------------------------------------------------------------
# 报告渲染
# ---------------------------------------------------------------------------
def render_text_report(all_results, elapsed):
    buf = io.StringIO()
    w = buf.write
    w("=" * 78 + "\n")
    w("全库缺口/新鲜度/manifest 一致性体检报告\n")
    w(f"生成时间: {dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
    w(f"总耗时: {elapsed:.1f}s\n")
    w("=" * 78 + "\n\n")

    for r in all_results:
        w(f"---- [{r['name']}] {r['label']} ----\n")
        w(f"路径: {r['dir']}\n")
        if r["status"] == "missing_dir":
            w("状态: 目录不存在，已跳过\n\n")
            continue
        if r["status"] == "empty_dir":
            w("状态: 目录存在但无 parquet 文件\n\n")
            continue

        w(f"切片总数: {r['slice_count']}\n")
        w(f"总行数: {r.get('total_rows', 'N/A')}\n")
        dr = r.get("date_range", [None, None])
        w(f"日期区间: {dr[0]} ~ {dr[1]}\n")

        if r.get("empty_slices"):
            w(f"空切片(0行): {len(r['empty_slices'])} 只 -> {r['empty_slices'][:20]}\n")

        if r.get("dirty_row_slice_count"):
            w(f"日期列存在 NaT 脏行的切片: {r['dirty_row_slice_count']} 只，"
              f"共 {r['dirty_row_total']} 行脏数据（该行整行含 OHLCV 全为 NaN，已在统计中剔除，未改动原文件）\n")
            w(f"  TOP20: {r['dirty_row_top20']}\n")

        if "target_date" in r:
            w(f"目标交易日: {r['target_date']}\n")
            w(f"尾部落后切片数: {r['stale_count']}\n")
            if r["stale_count"]:
                w(f"  落后天数(交易日): 中位 {r['stale_lag_median']:.1f} / 最大 {r['stale_lag_max']}\n")
                w("  落后最多 TOP20:\n")
                for item in r["stale_top20"]:
                    w(f"    {item['code']}: 最新={item['latest_date']} 落后{item['lag_trading_days']}个交易日\n")

        if "gap_slice_count" in r:
            w(f"内部日历缺口切片数: {r['gap_slice_count']}\n")
            w(f"内部日历缺口总交易日数: {r['gap_total_missing_days']}\n")
            w(f"内部日历缺口总事件数: {r['gap_total_events']}\n")
            if r.get("gap_note"):
                w(f"  [!] {r['gap_note']}\n")
            if r["gap_slice_count"]:
                w("  日历缺口最严重 TOP30（未区分停牌，仅供进一步核验参考，不代表都是bug）:\n")
                for item in r["gap_top30"]:
                    samples = "; ".join(f"{s['start']}~{s['end']}" for s in item["sample"])
                    w(f"    {item['code']}: 缺{item['missing_days']}个交易日"
                      f"/{item['gap_events']}处 示例[{samples}]\n")

            sc = r.get("suspension_check")
            if sc:
                mode = "抽样" if sc["is_sampled"] else "全量"
                w(f"  停牌交叉核验（{mode}核验 {sc['checked_codes']}/{sc['candidate_pool_size']} 只"
                  f"{'，结果为样本估算，非普查' if sc['is_sampled'] else ''}）:\n")
                w(f"    已核验缺口天数: {sc['total_missing_checked']}\n")
                w(f"    停牌可解释: {sc['suspension_explained_days']}"
                  f"（{sc['suspension_explained_days']/max(1,sc['total_missing_checked'])*100:.1f}%）\n")
                w(f"    真缺口(未被停牌记录覆盖): {sc['real_gap_days']}"
                  f"（{sc['real_gap_days']/max(1,sc['total_missing_checked'])*100:.1f}%）\n")
                w(f"    无法判定(suspend_d 无记录，可能从未停牌也可能是覆盖盲区，不强行归类): "
                  f"{sc['indeterminate_days']}"
                  f"（{sc['indeterminate_days']/max(1,sc['total_missing_checked'])*100:.1f}%）\n")
                if sc["api_error_count"]:
                    w(f"    API 调用失败: {sc['api_error_count']} 只（已计入无法判定之外，未纳入统计）\n")
                if sc["real_gap_top30"]:
                    w("    真缺口 TOP30（仅限已核验代码范围内，抽样模式下不代表全体候选池最严重的30只）:\n")
                    for item in sc["real_gap_top30"]:
                        w(f"      {item['code']}: 真缺口{item['real_gap_days']}天"
                          f"（原始缺口{item['missing_days']}天，停牌解释{item['explained_days']}天）\n")

        if r.get("manifest_path"):
            w(f"manifest: {r['manifest_path']}\n")
            if "manifest_error" in r:
                w(f"  manifest 读取失败: {r['manifest_error']}\n")
            else:
                w(f"  manifest 条目数: {r['manifest_entries_checked']}"
                  f"（无对应切片: {r['manifest_no_matching_slice']}）\n")
                w(f"  latest_date 不一致条目数: {r['manifest_mismatch_count']}\n")
                if r["manifest_mismatch_count"]:
                    w("  不一致明细 TOP30:\n")
                    for item in r["manifest_mismatch_top30"]:
                        w(f"    {item['code']}: manifest={item['manifest_latest_date']}"
                          f" 实际={item['actual_latest_date']} 差{item['diff_days']}天\n")
        elif r.get("manifest_path") is None and "manifest_error" not in r:
            w("manifest: 无对应 manifest 文件（跳过一致性检查）\n")

        if r.get("read_errors"):
            w(f"读取失败/损坏切片: {len(r['read_errors'])} 只\n")
            for item in r["read_errors"][:30]:
                w(f"    {item['code']}: {item['error']}\n")

        if r.get("note"):
            w(f"备注: {r['note']}\n")

        w("\n")

    return buf.getvalue()


def main():
    ap = argparse.ArgumentParser(description="全库缺口/新鲜度/manifest 一致性只读体检")
    ap.add_argument("--libs", type=str, default=None,
                     help=f"逗号分隔的库名子集，默认全部。可选: {','.join(ALL_LIB_NAMES)}")
    ap.add_argument("--out", type=str, default=None, help="人类可读文本报告输出路径")
    ap.add_argument("--json", type=str, default=None, help="结构化 JSON 报告输出路径")
    ap.add_argument("--gap-window-days", type=int, default=3650,
                     help="内部缺口检测只看目标交易日往前 N 天（默认3650=约10年）；<=0 表示不限制，检查全历史")
    ap.add_argument("--check-suspension", action="store_true", default=False,
                     help="对 a_stock/tdx_stock 的日历缺口做 Tushare suspend_d 停牌交叉核验，"
                          "拆分为 停牌可解释/真缺口/无法判定。默认关闭（需要调用 Tushare API）。")
    ap.add_argument("--suspension-sample-size", type=int, default=150,
                     help="停牌核验的候选池超过此值时改为分层抽样而非全量核验，默认150")
    ap.add_argument("--suspension-seed", type=int, default=42,
                     help="停牌抽样的随机种子，固定后可复现，默认42")
    args = ap.parse_args()

    if args.libs:
        selected = [s.strip() for s in args.libs.split(",") if s.strip()]
        for s in selected:
            if s not in ALL_LIB_NAMES:
                print(f"未知库名: {s}，可选: {','.join(ALL_LIB_NAMES)}")
                sys.exit(1)
    else:
        selected = ALL_LIB_NAMES

    t0 = time.time()
    print("计算目标交易日与全历史交易日历（每个市场各一次）...")
    target_dates = get_target_dates()
    full_sessions = get_full_sessions()
    print(f"  XSHG 目标交易日: {target_dates['XSHG'].strftime('%Y-%m-%d')}")
    print(f"  XNYS 目标交易日: {target_dates['XNYS'].strftime('%Y-%m-%d')}")

    suspension_opts = {
        "enabled": args.check_suspension,
        "sample_size": args.suspension_sample_size,
        "seed": args.suspension_seed,
    }
    if args.check_suspension and not config.TUSHARE_TOKEN:
        print("[WARN] --check-suspension 已开启但 TUSHARE_TOKEN 未配置，停牌核验会逐个调用失败"
              "（归入 indeterminate），建议先在 .env 配好 TUSHARE_TOKEN 再跑。")

    all_results = []
    for name in selected:
        if name in CORE_LIBS:
            print(f"扫描 [{name}] {CORE_LIBS[name]['label']} ...")
            r = scan_core_library(name, CORE_LIBS[name], target_dates, full_sessions,
                                   args.gap_window_days, suspension_opts)
        else:
            print(f"扫描 [{name}] {WEEKLY_LIBS[name]['label']}（仅统计）...")
            r = scan_weekly_library(name, WEEKLY_LIBS[name])
        all_results.append(r)

    elapsed = time.time() - t0
    print(f"\n全部完成，总耗时 {elapsed:.1f}s")

    text_report = render_text_report(all_results, elapsed)
    print("\n" + text_report)

    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(text_report)
        print(f"文本报告已写入: {args.out}")

    if args.json:
        with open(args.json, "w", encoding="utf-8", newline="\n") as f:
            json.dump(all_results, f, ensure_ascii=False, indent=2)
        print(f"JSON 报告已写入: {args.json}")


if __name__ == "__main__":
    main()
