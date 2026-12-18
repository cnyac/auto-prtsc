#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
日内数据形态匹配模块

用途：解析同花顺导出的 XLS/XLSX 文件（任意时点数据），调用现有引擎进行形态匹配。
原表模式用于任意级别K线；旧周期转换保留给显式选择频率的CLI和Python调用方。
"""
import os
import sys
import pandas as pd
import numpy as np
from datetime import datetime

# 添加父目录到路径，以便导入 engine 模块
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sonetto.engine import (
    run_pattern_search, generate_html_report, calc_ma_dict,
    resample_ohlcv_weekly, resample_ohlcv_monthly, resample_ohlcv_quarterly,
    resample_ohlcv_ndays, resample_ohlcv_nperiods, trim_partial_last_bar, normalize_match_frequency,
)

# ============================================================
# 配置
# ============================================================
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

import config as _cfg
SEMI_DAILY_DIR = _cfg.UPLOAD_DIR

MARKET_CONFIG = {
    "A": {
        "parquet":        os.path.join(_cfg.A_DATA_DIR, "A_Share_Daily_Close_Wide.parquet"),
        "detail":         os.path.join(_cfg.A_DATA_DIR, "A_Share_Daily_Close_Wide_Detail.parquet"),
        "slices":         os.path.join(_cfg.QUANT_DATA, "slices"),
        "index_slices":   os.path.join(_cfg.QUANT_DATA, "index_slices"),
        "names":          os.path.join(_cfg.A_DATA_DIR, "A_Share_Daily_Close_Wide_Names.json"),
        "report_dir":     _cfg.A_REPORT_DIR,
        # A 股同花顺导出"手"为单位，要 ×100 转股
        "volume_unit_factor": 100,
    },
    "US": {
        "parquet":        os.path.join(_cfg.US_DATA_DIR, "US_Daily_Close_Wide.parquet"),
        "detail":         os.path.join(_cfg.US_DATA_DIR, "US_Daily_Close_Wide_Detail.parquet"),
        "slices":         os.path.join(_cfg.QUANT_DATA, "us", "slices"),
        "index_slices":   None,                # 美股无独立指数切片
        "names":          os.path.join(_cfg.US_DATA_DIR, "US_Daily_Close_Wide_Names.json"),
        "report_dir":     _cfg.US_REPORT_DIR,
        # 美股 XLS 成交量已经是股数，无需换算
        "volume_unit_factor": 1,
    },
}

# 向后兼容：保留旧常量名，指向 A 股配置
A_SHARE_PARQUET      = MARKET_CONFIG["A"]["parquet"]
A_SHARE_DETAIL       = MARKET_CONFIG["A"]["detail"]
A_SHARE_SLICES       = MARKET_CONFIG["A"]["slices"]
A_SHARE_INDEX_SLICES = MARKET_CONFIG["A"]["index_slices"]
A_SHARE_NAMES        = MARKET_CONFIG["A"]["names"]
A_SHARE_REPORT_DIR   = MARKET_CONFIG["A"]["report_dir"]

# ============================================================
# 核心函数
# ============================================================

def parse_tonghuashun_xls(xls_path: str, volume_unit_factor: int = 100) -> tuple:
    """同花顺原表解析，保持既有三元组接口供旧周期转换调用方使用。"""
    from sonetto.table_import import read_table
    close, dates, ohlcv, _, _ = read_table(xls_path, volume_unit_factor)
    # 旧聚合函数接受float/NaN；原表路径保留None用于如实显示缺失。
    for bar in ohlcv.values():
        for key in ("volume", "amount"):
            if bar[key] is None:
                bar[key] = np.nan
    ma = calc_ma_dict(close)
    for i, date in enumerate(dates):
        for n in (5, 10, 20, 30, 60):
            ohlcv[date][f"ma{n}"] = ma[f"ma{n}"][i]
    return close, dates, ohlcv


def detect_xls_frequency(target_dates, market="A"):
    """从 XLS 自带的日期列反推**这份表格本身**是什么周期的 K 线。

    返回 D / 3D / W / 3W / M / Q / 3M / 3Q / None（判不出）。
    年初起算的三月K与自然季K日期相同，会识别为 Q，三月模式下直接使用。

    判据是相邻两行之间隔了几个**交易日**（用交易所日历数，不是自然日），取中位数
    抗噪（年末残根、停牌、长假都只影响个别行）。实测：同花顺 3 日线导出 1110 行里
    1095 行间隔恰为 3；各份日线导出恒为 1。

    存在的意义：用户上传的表格既可能是日线也可能是 3 日线/周线，界面上分不出来，
    盲目再聚合一次会把 3 日线变成 9 日线。有了它就能"表格已经是目标周期就直接用"。
    """
    if not target_dates or len(target_dates) < 5:
        return None
    # 只取尾部若干根来判：一来我们关心的就是"当前"周期，二来老导出可能从 2005 年起，
    # 而 exchange_calendars 的 XSHG 日历只到 2006-08-14，整段传进去会 DateOutOfBounds。
    tail = list(target_dates)[-60:]
    try:
        import exchange_calendars as ec
        cal = ec.get_calendar("XSHG" if market == "A" else "XNYS")
        lo = max(str(tail[0]), cal.first_session.strftime("%Y-%m-%d"))
        hi = min(str(tail[-1]), cal.last_session.strftime("%Y-%m-%d"))
        if lo > hi:
            return None
        sess = [d.strftime("%Y-%m-%d") for d in cal.sessions_in_range(lo, hi)]
    except Exception:
        return None
    target_dates = tail
    pos = {d: i for i, d in enumerate(sess)}
    idx = [pos[d] for d in target_dates if d in pos]
    if len(idx) < 5:
        return None
    gaps = sorted(b - a for a, b in zip(idx, idx[1:]))
    med = gaps[len(gaps) // 2]
    if med == 1:
        return "D"
    if med == 3:
        return "3D"
    if med in (4, 5, 6):
        return "W"
    # 月/季还需满足自然周期相邻且每期只有一根，避免把任意稀疏数据判为聚合K。
    valid_dates = pd.DatetimeIndex([d for d in target_dates if d in pos])
    for period, label, gap_lo, gap_hi in (("M", "M", 15, 24), ("Q-DEC", "Q", 45, 70)):
        periods = valid_dates.to_period(period)
        if gap_lo <= med <= gap_hi and periods.is_unique:
            steps = np.diff(periods.asi8)
            # 三季K的年末余数会形成 1、3、1、3 季的间隔，不能因中位数为1误认季线。
            if np.median(steps) == 1 and (label != "Q" or np.max(steps) < 3):
                return label
    # 三周K：每周一根且跨度约 15 个交易日（长假可能波动），同一年内周序号差中位数为 3，
    # 允许整周休市导致的 4 周跨度，以及年末余数产生的 1~2 周跨度。
    w_periods = valid_dates.to_period("W-FRI")
    if 10 <= med <= 18 and w_periods.is_unique:
        years = sorted(set(valid_dates.year))
        same_year_steps, valid_3w = [], True
        for year in years:
            rows = valid_dates[valid_dates.year == year]
            ords = rows.to_period("W-FRI").asi8
            if len(ords) > 18:  # 一年最多 53 周 → 最多 18 根 3 周K
                valid_3w = False
                break
            for i, (a, b) in enumerate(zip(ords, ords[1:])):
                step = int(b - a)
                last_remainder = i == len(ords) - 2
                if step in (3, 4):
                    same_year_steps.append(step)
                elif last_remainder and 0 < step < 3:
                    same_year_steps.append(step)
                else:
                    valid_3w = False
                    break
            if not valid_3w:
                break
        if valid_3w and same_year_steps and np.median(same_year_steps) == 3:
            return "3W"
    # 三月/三季导出的年末余数也必须保留；不能只按固定天数间隔识别。
    for period, label, per_year in (("M", "3M", 12), ("Q-DEC", "3Q", 4)):
        periods = valid_dates.to_period(period)
        if not periods.is_unique:
            continue
        years = sorted(set(valid_dates.year))
        saw_full_year, valid = False, True
        for year in years:
            rows = valid_dates[valid_dates.year == year]
            units = list(rows.month if period == "M" else rows.quarter)
            if units == list(range(3, per_year + 1, 3)) + ([per_year] if per_year % 3 else []):
                saw_full_year = True
            if len(units) > (per_year + 2) // 3:
                valid = False
            for i, (a, b) in enumerate(zip(units, units[1:])):
                last_remainder = i == len(units) - 2 and (b == per_year or year == years[-1])
                if b - a != 3 and not (last_remainder and 0 < b - a < 3):
                    valid = False
        if valid and saw_full_year:
            return label
    return None


def _last_ndays_bar_size(target_dates, market="A", n=3):
    """表格本身已是 N 日K 时，用日历数出末根实际走完了几个交易日。
    数不出来时返回 n（当作完整，不擅自剔除用户的数据）。"""
    if len(target_dates) < 2:
        return n
    try:
        import exchange_calendars as ec
        cal = ec.get_calendar("XSHG" if market == "A" else "XNYS")
        span = cal.sessions_in_range(target_dates[-2], target_dates[-1])
        return max(1, len(span) - 1)      # 不含上一根的收官日
    except Exception:
        return n


_detail_cache = {}


def _cached_detail(detail_path):
    """只缓存最近用过的一份 Detail（A 股或美股），按文件 mtime 失效，重建宽表后自动重读。"""
    from sonetto.engine import load_ohlcv_detail
    try:
        mtime = os.path.getmtime(detail_path)
    except OSError:
        mtime = None  # 取不到 mtime 就交给下面的加载去报真实错误
    key = (detail_path, mtime)
    if key not in _detail_cache:
        _detail_cache.clear()
        print(f"[{datetime.now()}] 正在加载详情数据...")
        _detail_cache[key] = load_ohlcv_detail(detail_path)
    return _detail_cache[key]


def run_semi_daily_match(xls_path: str,
                         target_code: str = "",
                         target_name: str = "",
                         length_range: tuple = (9, 12),
                         use_volume: bool = False,
                         use_ma: bool = False,
                         market: str = "A",
                         frequency: str = "D",
                         use_recency: bool = False,
                         include_partial_week: bool = False,
                         original_bars: bool = False) -> dict:
    """
    执行日内数据形态匹配。

    original_bars: 原表每行一根K线直接匹配日线；跳过周期识别/聚合，支持量能代理。
    market: "A" / "US" —— 决定走 A 股池子还是美股池子
    frequency: D / W2D / 3D2D / 3W2D / M2D / Q2D / 3M2D / 3Q2D；候选始终为日K。
        旧 W/M/Q 参数归一到对应的 *2D（与 /api/run 同语义）。
    use_recency: 近因加权，越靠近末端的 K 线在距离里权重越大（与主力匹配同一实现）
    include_partial_week: 是否保留尚未走完的最新一根聚合K（含三日/三周/三月/三季）。
        日内 XLS 的末根本身就是当日盘中的未完成 bar，聚合后的末根也可能残缺，
        故默认剔除，与主力匹配语义一致。
    """
    if market not in MARKET_CONFIG:
        return {"status": "error", "message": f"未知 market: {market}"}
    frequency = "D" if original_bars else normalize_match_frequency(frequency)
    # 原表模式比较无量纲量能形状；旧周期转换调用继续保留原有禁用行为。
    use_volume = bool(use_volume and original_bars)
    cfg = MARKET_CONFIG[market]

    print(f"[{datetime.now()}] 开始日内数据匹配 (market={market}, frequency={frequency})...")
    print(f"  XLS 文件：{xls_path}")
    print(f"  目标代码：{target_code}")
    print(f"  形态长度：{length_range[0]}-{length_range[1]}")

    import_info = None
    activity = None
    # 步骤 1：解析 XLS（带单位换算因子）
    try:
        if original_bars:
            from sonetto.table_import import read_table
            target_close, target_dates, target_ohlcv, activity, import_info = read_table(xls_path)
            target_code = target_code or import_info["code"]
            target_name = target_name or import_info["name"]
            import re
            target_code = re.sub(r'[^A-Za-z0-9.^=\-]', '-', target_code)[:80] or import_info["code"]
            target_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '-', target_name)[:100] or "导入原表"
            ma = calc_ma_dict(target_close)
            for i, date in enumerate(target_dates):
                for n in (5, 10, 20, 30, 60):
                    target_ohlcv[date][f"ma{n}"] = ma[f"ma{n}"][i]
        else:
            target_close, target_dates, target_ohlcv = parse_tonghuashun_xls(
                xls_path, volume_unit_factor=cfg["volume_unit_factor"]
            )
        print(f"  XLS 解析成功，共 {len(target_dates)} 个交易日")
    except Exception as e:
        return {"status": "error", "message": f"XLS 解析失败：{str(e)}"}

    # 表格自己是什么周期？界面上分不出来，只能从日期列反推——否则拿一份同花顺
    # 3 日线导出去跑 3D2D，会被再聚合一次变成 9 日线。
    partial_week_note = None
    if not original_bars:
        native_freq = detect_xls_frequency(target_dates, market)
        _FREQ_CN = {"D": "日线", "3D": "3日线", "W": "周线", "3W": "3周线", "M": "月线", "Q": "季线",
                    "3M": "3月线", "3Q": "3季线"}
        print(f"  表格自带周期识别：{_FREQ_CN.get(native_freq, '判不出（按日线处理）')}")
        _WANTED = {"D": "D", "W2D": "W", "3D2D": "3D", "3W2D": "3W", "M2D": "M", "Q2D": "Q",
                   "3M2D": "3M", "3Q2D": "3Q"}[frequency]
        if frequency in ("3W2D", "3M2D", "3Q2D") and native_freq is None:
            return {"status": "error", "message": "无法识别表格原始周期，请上传至少5根可识别的日线、周线、月线或季线，避免重复聚合。"}
        accepted = {_WANTED, "D"}
        if frequency == "3W2D":
            accepted.add("W")
        elif frequency == "3M2D":
            accepted.update(("M", "Q"))  # 自然季K与年初起算的三月K同构，不重复聚合
        elif frequency == "3Q2D":
            accepted.add("Q")
        if native_freq is not None and native_freq not in accepted:
            return {"status": "error",
                    "message": (f"上传的表格是{_FREQ_CN[native_freq]}数据，与所选「"
                                f"{_FREQ_CN[_WANTED]}」不符。请改选对应周期，或换一份日线导出。")}
        already_aggregated = (native_freq == _WANTED and _WANTED != "D") or (frequency == "3M2D" and native_freq == "Q")

        # 周/月/季：只聚合目标；上传表格已是目标周期时直接使用。
        partial_week_note = None
        if frequency in ("3W2D", "3M2D", "3Q2D"):
            unit, period = {"3W2D": ("周", "W-FRI"), "3M2D": ("月", "M"), "3Q2D": ("季", "Q-DEC")}[frequency]
            try:
                if already_aggregated:
                    # 日期不能还原全部组内根数，只恢复末组（与原生三日K导出同样的边界）。
                    sizes = [3] * len(target_dates)
                    last = pd.Timestamp(target_dates[-1])
                    previous = pd.Timestamp(target_dates[-2]) if len(target_dates) > 1 else None
                    if unit == "周":
                        if previous is not None and previous.year == last.year:
                            diff = int(last.to_period("W-FRI").ordinal - previous.to_period("W-FRI").ordinal)
                        else:
                            year_start = pd.Timestamp(year=last.year, month=1, day=1)
                            diff = int(last.to_period("W-FRI").ordinal - year_start.to_period("W-FRI").ordinal) + 1
                        sizes[-1] = min(3, max(1, diff))
                    else:
                        last_unit = last.month if unit == "月" else last.quarter
                        prev_unit = ((previous.month if unit == "月" else previous.quarter)
                                     if previous is not None and previous.year == last.year else 0)
                        sizes[-1] = min(3, max(1, last_unit - prev_unit))
                else:
                    target_close, target_dates, target_ohlcv, sizes = resample_ohlcv_nperiods(
                        target_close, target_dates, target_ohlcv, period=period, n=3)
                target_close, target_dates, target_ohlcv, partial_week_note = trim_partial_last_bar(
                    target_close, target_dates, target_ohlcv, frequency, market, include_partial_week, sizes)
                if len(target_dates) < max(length_range[0], 2):
                    return {"status": "error", "message": f"XLS 数据不足以构成3{unit}线形态（需要 ≥{length_range[0]} 根，实际 {len(target_dates)} 根）"}
            except Exception as e:
                return {"status": "error", "message": f"3{unit}K聚合失败：{str(e)}"}
        elif frequency in ("W2D", "M2D", "Q2D"):
            unit = {"W2D": "周", "M2D": "月", "Q2D": "季"}[frequency]
            aggregate = {"W2D": resample_ohlcv_weekly, "M2D": resample_ohlcv_monthly,
                         "Q2D": resample_ohlcv_quarterly}[frequency]
            try:
                if already_aggregated:
                    print(f"  表格本身已是{unit}线，直接使用，不再降采样")
                else:
                    target_close, target_dates, target_ohlcv = aggregate(
                        target_close, target_dates, target_ohlcv
                    )
                    print(f"  {unit}线聚合后：{len(target_dates)} 根")

                # XLS 末根可能在周期内继续变化，默认剔除；勾选保留时如实提示。
                target_close, target_dates, target_ohlcv, partial_week_note = trim_partial_last_bar(
                    target_close, target_dates, target_ohlcv, frequency, market, include_partial_week)
                if partial_week_note:
                    print(f"  {partial_week_note}，剩余 {len(target_dates)} 根")

                if len(target_dates) < max(length_range[0], 2):
                    return {"status": "error",
                            "message": f"XLS 数据不足以构成{unit}线形态（需要 ≥{length_range[0]} 根，实际 {len(target_dates)} 根）"}
            except Exception as e:
                return {"status": "error", "message": f"{unit}线聚合失败：{str(e)}"}

        elif frequency == "3D2D":
            # 3日K→日K库：目标按同花顺口径聚合成 3 日K，池子仍是日线宽表。
            # 末根按该口径经常是残的（今天多半不是该组收官日），故与周线一样走开关。
            try:
                if already_aggregated:
                    # 表格本身就是同花顺 3 日线导出 —— 直接用它自己的聚合，最忠实。
                    nday_sizes = [3] * len(target_dates)
                    nday_sizes[-1] = _last_ndays_bar_size(target_dates, market, n=3)
                    print(f"  表格本身已是3日线（{len(target_dates)} 根），直接使用，"
                          f"末根走完 {nday_sizes[-1]} 个交易日")
                else:
                    target_close, target_dates, target_ohlcv, nday_sizes = resample_ohlcv_ndays(
                        target_close, target_dates, target_ohlcv, n=3)
                    print(f"  3日K聚合后：{len(target_dates)} 根，末根走完 {nday_sizes[-1]} 个交易日")

                target_close, target_dates, target_ohlcv, partial_week_note = trim_partial_last_bar(
                    target_close, target_dates, target_ohlcv, "3D2D", market,
                    include_partial_week, nday_sizes)
                if partial_week_note:
                    print(f"  {partial_week_note}，剩余 {len(target_dates)} 根")

                if len(target_dates) < max(length_range[0], 2):
                    return {"status": "error",
                            "message": f"XLS 数据不足以构成 3 日K形态（需要 ≥{length_range[0]} 根，实际 {len(target_dates)} 根）"}
            except Exception as e:
                return {"status": "error", "message": f"3日K聚合失败：{str(e)}"}

    if len(target_close) < length_range[1]:
        return {"status": "error", "message": f"原表只有 {len(target_close)} 根有效K线，最大匹配长度为 {length_range[1]}，请缩短长度。"}

    # 步骤 2：所有周期均选日线宽表。
    parquet_path = cfg["parquet"]
    detail_path = cfg["detail"]
    if not os.path.exists(parquet_path):
        return {"status": "error", "message": f"宽表文件不存在：{parquet_path}"}
    if not os.path.exists(detail_path):
        return {"status": "error", "message": f"详情文件不存在：{detail_path}"}

    # 步骤 3：加载详情数据（跑在 launcher 进程里，原先每次调用都全量重读）
    try:
        detail_by_code = _cached_detail(detail_path)
    except Exception as e:
        return {"status": "error", "message": f"加载详情数据失败：{str(e)}"}

    # 步骤 4：加载名称映射
    name_map = {}
    if cfg["names"] and os.path.exists(cfg["names"]):
        import json
        try:
            with open(cfg["names"], 'r', encoding='utf-8') as f:
                name_map = json.load(f)
        except (OSError, json.JSONDecodeError) as exc:
            print(f"  名称映射不可用，回退到代码显示: {str(exc)[:120]}")

    volume_matrix = None
    if use_volume:
        prices = pd.read_parquet(parquet_path)
        amount_path = parquet_path.replace("Close_Wide.parquet", "Amount_Wide.parquet")
        if amount_path != parquet_path and os.path.exists(amount_path):
            amounts = pd.read_parquet(amount_path).reindex(index=prices.index, columns=prices.columns)
            volume_matrix = amounts.to_numpy(dtype=float).T
            candidate_activity = "日线成交额"
        else:
            # 美股没有独立成交额宽表时，从同库详情提取真实成交量。
            volume_matrix = np.full((len(prices.columns), len(prices.index)), np.nan)
            for i, code in enumerate(prices.columns):
                detail = detail_by_code[code] if code in detail_by_code else None
                if detail is not None and "volume" in detail.columns:
                    values = pd.to_numeric(detail["volume"], errors="coerce")
                    volume_matrix[i] = values.reindex(prices.index).to_numpy(float)
            candidate_activity = "日线成交量"
        # 宽表的0可能表示无成交/缺档；量能形状匹配中不把它当真实低谷。
        volume_matrix = np.where(volume_matrix > 0, volume_matrix, np.nan)
        import_info["candidate_activity"] = candidate_activity
        tail_activity = activity[-length_range[1]:]
        valid_activity = tail_activity[np.isfinite(tail_activity) & (tail_activity >= 0)]
        import_info["activity_enabled"] = bool(len(valid_activity) >= 2 and np.ptp(valid_activity) > 0
                                              and np.isfinite(volume_matrix).any())
        if not import_info["activity_enabled"]:
            use_volume = False
            import_info["note"] = "匹配窗口内量能缺失或没有起伏，或候选库量能不足；已按价格与所选均线继续匹配。"
    if import_info is not None:
        import_info.setdefault("activity_enabled", False)

    # 步骤 5：执行匹配
    try:
        print(f"[{datetime.now()}] 正在全市场匹配形态...")
        results, target_info = run_pattern_search(
            parquet_path=parquet_path,
            detail_by_code=detail_by_code,
            target_code=target_code,
            length_range=length_range,
            name_map=name_map,
            target_close=target_close,
            target_dates=target_dates,
            target_ohlcv_display=target_ohlcv,
            slices_dir=cfg["slices"],
            index_slices_dir=cfg["index_slices"],
            volume_matrix=volume_matrix,
            use_volume=use_volume,
            use_ma=use_ma,
            use_recency=use_recency,
            bar_period=None,
            target_volume=activity if use_volume else None,
            volume_shape_only=original_bars,
        )
    except ValueError as e:
        return {"status": "error", "message": f"匹配失败：{str(e)}"}
    except Exception as e:
        return {"status": "error", "message": f"匹配异常：{str(e)}"}

    if target_info is None:
        return {"status": "error", "message": "匹配结果为空，可能目标代码不在数据集中"}

    # 步骤 6：生成报告
    if not results:
        print(f"[{datetime.now()}] 未发现匹配结果")
        return {"status": "ok", "message": "未发现匹配结果", "report_path": None, "match_count": 0, "import_info": import_info}

    # 确定模式标签 —— 日内路径固定 volume_matrix=None，成交额加权实际恒不生效，
    # 标签不得声称"成交额加权"（即使 use_volume=True），如实反映。
    # 频率由独立的 freq badge 承载（generate_html_report(frequency=)），此处只留市场与通道
    market_label = "美股" if market == "US" else "A 股"
    if use_volume and use_ma:
        mode_label = f"{market_label} | 均线偏离率加权（成交额加权日内数据不支持，已忽略）"
    elif use_volume:
        mode_label = f"{market_label} | 纯价格匹配（成交额加权日内数据不支持，已忽略）"
    elif use_ma:
        mode_label = f"{market_label} | 均线偏离率加权"
    else:
        mode_label = f"{market_label} | 纯价格匹配"
    # 近因加权作用于全部启用的通道，是正交修饰而非独立通道
    if use_recency:
        mode_label += " | 近因加权"
    # mode badge 只承载「匹配用了什么方法」；未完成周这类数据处置说明走返回字段 → 前端提示

    if import_info is not None:
        target_info["import_info"] = import_info
        mode_label = f"{market_label} | " + ("量能形状加权" if use_volume else "纯价格匹配")
        if use_ma:
            mode_label += " | 均线偏离率加权"
        if use_recency:
            mode_label += " | 近因加权"
    report_name = target_name if target_name else target_code
    file_path = generate_html_report(
        results, target_info, target_code, report_name,
        output_dir=cfg["report_dir"], mode_label=mode_label, frequency="RAW2D" if original_bars else frequency
    )

    print(f"[{datetime.now()}] 报告生成完毕：{file_path}")
    print(f"  匹配数量：{len(results)}")

    return {
        "status": "ok",
        "report_path": file_path,
        "match_count": len(results),
        "message": f"生成报告：{os.path.basename(file_path)}",
        "partial_week_note": partial_week_note,
        "import_info": import_info,
    }


# ============================================================
# 命令行入口
# ============================================================

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="日内数据形态匹配工具")
    parser.add_argument("--xls", required=True, help="同花顺导出的 XLS/XLSX 文件路径")
    parser.add_argument("--code", default="", help="股票代码（可选，原表无身份时自动生成标识）")
    parser.add_argument("--name", default="", help="股票名称（可选）")
    parser.add_argument("--min-len", type=int, default=9, help="最小形态长度（默认 9）")
    parser.add_argument("--max-len", type=int, default=12, help="最大形态长度（默认 12）")
    parser.add_argument("--volume", action="store_true", help="原表量能形状加权，自动选择最完整列")
    parser.add_argument("--ma", action="store_true", help="启用均线偏离率加权")
    parser.add_argument("--market", choices=["A", "US"], default="A", help="市场（默认 A 股）")
    parser.add_argument("--frequency", choices=["D", "W2D", "3D2D", "3W2D", "M2D", "Q2D", "3M2D", "3Q2D", "W", "M", "Q"],
                        default=None, help="显式指定时使用旧周期转换；不指定则按原表K线匹配日线库")
    parser.add_argument("--recency", action="store_true", help="启用近因加权")
    parser.add_argument("--include-partial-week", action="store_true",
                        help="保留未完成的最新一根聚合K（周/月/季/3日，默认剔除）")

    args = parser.parse_args()

    # 参数验证
    if args.min_len < 2 or args.max_len > 150 or args.min_len > args.max_len:
        print("错误：形态长度必须在 2-150 之间，且 min_len <= max_len")
        sys.exit(1)

    # 确保 semi_daily_data 目录存在
    os.makedirs(SEMI_DAILY_DIR, exist_ok=True)

    # 执行匹配
    result = run_semi_daily_match(
        xls_path=args.xls,
        target_code=args.code,
        target_name=args.name,
        length_range=(args.min_len, args.max_len),
        use_volume=args.volume,
        use_ma=args.ma,
        market=args.market,
        frequency=args.frequency or "D",
        original_bars=args.frequency is None,
        use_recency=args.recency,
        include_partial_week=args.include_partial_week,
    )

    if result["status"] == "ok":
        if result.get("report_path"):
            print(f"\n成功！报告路径：{result['report_path']}")
            print(f"匹配数量：{result['match_count']}")
        else:
            print(f"\n完成：{result['message']}")
    else:
        print(f"\n失败：{result['message']}")
        sys.exit(1)
