"""TDX 当前目标的长桥临时补缺。

只在请求内存中合并；不写 tdx_db、不改 manifest、不重建宽表。
"""
from __future__ import annotations

from dataclasses import dataclass
import threading
from typing import Callable, Optional

from cachetools import LRUCache
import exchange_calendars as ec
import numpy as np
import pandas as pd

from engine import calc_ma_dict, resample_ohlcv_weekly
from longbridge_fetchers import (
    LongbridgeError,
    UnitCalibration,
    fetch_history_raw,
    normalize_with_tdx,
)


_memory_cache = LRUCache(maxsize=128)
_memory_cache_lock = threading.Lock()


@dataclass
class GapFillResult:
    close: np.ndarray
    dates: list[str]
    ohlcv: dict
    added_dates: list[str]
    last_closed_session: str
    fetch_start: Optional[str] = None
    fetch_end: Optional[str] = None
    calibration: Optional[UnitCalibration] = None

    @property
    def added_count(self) -> int:
        return len(self.added_dates)

    def as_response(self) -> dict:
        result = {
            "source": "longbridge",
            "temporary": True,
            "written_to_tdx": False,
            "added_count": self.added_count,
            "added_dates": self.added_dates,
            "last_closed_session": self.last_closed_session,
        }
        if self.calibration is not None:
            result["unit_calibration"] = {
                "overlap_days": self.calibration.overlap_days,
                "volume_multiplier": self.calibration.volume_multiplier,
                "volume_median_error": self.calibration.volume_median_error,
                "amount_multiplier": self.calibration.amount_multiplier,
                "amount_median_error": self.calibration.amount_median_error,
            }
        return result


def _copy_result(result: GapFillResult) -> GapFillResult:
    return GapFillResult(
        result.close.copy(), list(result.dates),
        {day: dict(entry) for day, entry in result.ohlcv.items()},
        list(result.added_dates), result.last_closed_session,
        result.fetch_start, result.fetch_end, result.calibration,
    )


def clear_memory_cache() -> None:
    with _memory_cache_lock:
        _memory_cache.clear()


def last_closed_session(now=None, market="XSHG") -> pd.Timestamp:
    """按交易所收盘时间返回最近一个已完整结束的交易日。"""
    cal = ec.get_calendar(market)
    now_utc = pd.Timestamp.now(tz="UTC") if now is None else pd.Timestamp(now)
    if now_utc.tzinfo is None:
        now_utc = now_utc.tz_localize("UTC")
    else:
        now_utc = now_utc.tz_convert("UTC")
    local_day = now_utc.tz_convert("Asia/Shanghai").tz_localize(None).normalize()
    if cal.is_session(local_day):
        return local_day if now_utc >= cal.session_close(local_day) else cal.previous_session(local_day)
    return cal.previous_session(local_day + pd.Timedelta(days=1))


def _tdx_frame(target_close, target_dates, target_ohlcv) -> pd.DataFrame:
    rows = []
    for close, day in zip(target_close, target_dates):
        entry = target_ohlcv.get(day, {})
        close = float(close)
        rows.append({
            "日期": pd.Timestamp(day).normalize(),
            "开盘": float(entry.get("open", close)),
            "收盘": close,
            "最高": float(entry.get("high", close)),
            "最低": float(entry.get("low", close)),
            "成交量": float(entry.get("volume", 0)),
            "成交额": float(entry.get("amount", 0)),
        })
    return pd.DataFrame(rows).drop_duplicates("日期", keep="last").sort_values("日期")


def _series_from_frame(df: pd.DataFrame):
    df = df.sort_values("日期").drop_duplicates("日期", keep="first").reset_index(drop=True)
    closes = df["收盘"].to_numpy(dtype=float)
    dates = pd.to_datetime(df["日期"]).dt.strftime("%Y-%m-%d").tolist()
    ma_data = calc_ma_dict(closes)
    ohlcv = {}
    for i, row in df.iterrows():
        entry = {
            "open": float(row["开盘"]), "close": float(row["收盘"]),
            "high": float(row["最高"]), "low": float(row["最低"]),
            "volume": float(row["成交量"]), "amount": float(row["成交额"]),
        }
        for n in (5, 10, 20, 30, 60):
            entry[f"ma{n}"] = ma_data[f"ma{n}"][i]
        ohlcv[dates[i]] = entry
    return closes, dates, ohlcv


def complete_tdx_target(
    code,
    target_close,
    target_dates,
    target_ohlcv,
    *,
    is_index=False,
    now=None,
    overlap_days=5,
    fetcher: Optional[Callable] = None,
) -> GapFillResult:
    """补齐 TDX 目标尾部至最近完整交易日，返回仅内存的新序列。"""
    if target_close is None or not target_dates:
        raise LongbridgeError(f"{code} 没有可用于补缺的 TDX 目标序列")
    tdx = _tdx_frame(target_close, target_dates, target_ohlcv)
    last_local = pd.Timestamp(tdx["日期"].max()).normalize()
    last_closed = last_closed_session(now)
    last_closed_str = last_closed.strftime("%Y-%m-%d")
    if last_local >= last_closed:
        return GapFillResult(
            np.asarray(target_close, dtype=float), list(target_dates), dict(target_ohlcv),
            [], last_closed_str,
        )

    use_cache = fetcher is None and now is None
    actual_fetcher = fetcher or fetch_history_raw
    cache_key = (
        str(code), bool(is_index), last_local.strftime("%Y-%m-%d"),
        round(float(tdx.iloc[-1]["收盘"]), 8), last_closed_str,
    )
    if use_cache:
        with _memory_cache_lock:
            cached = _memory_cache.get(cache_key)
        if cached is not None:
            return _copy_result(cached)

    cal = ec.get_calendar("XSHG")
    prior = cal.sessions_in_range(last_local - pd.Timedelta(days=45), last_local)
    if len(prior) < 2:
        raise LongbridgeError("TDX 尾部之前不足 2 个重叠交易日，无法安全校准长桥单位")
    fetch_start_ts = prior[-min(max(overlap_days, 2), len(prior))]
    raw = actual_fetcher(code, fetch_start_ts.date(), last_closed.date())
    if raw is None or raw.empty:
        raise LongbridgeError(
            f"长桥未返回 {code} 在 {fetch_start_ts:%Y-%m-%d} 至 {last_closed_str} 的日K"
        )
    normalized, calibration = normalize_with_tdx(raw, tdx, code=code, is_index=is_index)
    normalized["日期"] = pd.to_datetime(normalized["日期"]).dt.normalize()
    additions = normalized[
        (normalized["日期"] > last_local) & (normalized["日期"] <= last_closed)
    ].copy()
    if additions.empty:
        raise LongbridgeError(
            f"长桥返回了重叠数据，但没有 {last_local:%Y-%m-%d} 之后可补的完整日K"
        )
    if additions["日期"].max() < last_closed:
        raise LongbridgeError(
            f"长桥日K尚未更新到最近完整收盘日 {last_closed_str}，本次不使用部分补缺"
        )

    basic = ["日期", "开盘", "收盘", "最高", "最低", "成交量", "成交额"]
    # TDX 行放前且 keep=first：即使长桥意外返回同日数据，也绝不覆盖 TDX。
    merged = pd.concat([tdx[basic], additions[basic]], ignore_index=True)
    merged = merged.drop_duplicates("日期", keep="first").sort_values("日期")
    closes, dates, ohlcv = _series_from_frame(merged)
    added_dates = additions["日期"].dt.strftime("%Y-%m-%d").tolist()
    result = GapFillResult(
        closes, dates, ohlcv, added_dates, last_closed_str,
        fetch_start=fetch_start_ts.strftime("%Y-%m-%d"),
        fetch_end=last_closed_str,
        calibration=calibration,
    )
    if use_cache:
        with _memory_cache_lock:
            _memory_cache[cache_key] = _copy_result(result)
    return result


def patch_native_weekly_tail(
    native_close,
    native_dates,
    native_ohlcv,
    daily_close,
    daily_dates,
    daily_ohlcv,
    first_affected_date,
):
    """保留 TDX 原生周线历史，仅用已补齐日线重建受影响周及其后尾部。"""
    daily_w_close, daily_w_dates, daily_w_ohlcv = resample_ohlcv_weekly(
        daily_close, daily_dates, daily_ohlcv)
    affected = pd.Timestamp(first_affected_date).to_period("W-FRI")
    rows = []
    for close, day in zip(native_close, native_dates):
        if pd.Timestamp(day).to_period("W-FRI") < affected:
            e = native_ohlcv[day]
            rows.append({
                "日期": pd.Timestamp(day), "开盘": e.get("open", close), "收盘": close,
                "最高": e.get("high", close), "最低": e.get("low", close),
                "成交量": e.get("volume", 0), "成交额": e.get("amount", 0),
            })
    for close, day in zip(daily_w_close, daily_w_dates):
        if pd.Timestamp(day).to_period("W-FRI") >= affected:
            e = daily_w_ohlcv[day]
            rows.append({
                "日期": pd.Timestamp(day), "开盘": e.get("open", close), "收盘": close,
                "最高": e.get("high", close), "最低": e.get("low", close),
                "成交量": e.get("volume", 0), "成交额": e.get("amount", 0),
            })
    if not rows:
        return native_close, native_dates, native_ohlcv
    return _series_from_frame(pd.DataFrame(rows))
