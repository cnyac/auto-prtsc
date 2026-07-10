"""长桥 OpenAPI 日 K 适配层。

本模块只负责拉取与标准化，不写任何数据库文件。长桥的成交量/成交额单位
不能靠文档猜测：调用方必须传入同标的 TDX 重叠数据，由本模块逐日对账并
识别倍率，校准失败时响亮拒绝补缺。
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Iterable, Optional

import numpy as np
import pandas as pd


REQUIRED_ENV = (
    "LONGBRIDGE_APP_KEY",
    "LONGBRIDGE_APP_SECRET",
    "LONGBRIDGE_ACCESS_TOKEN",
)


class LongbridgeError(RuntimeError):
    """长桥取数或标准化失败。"""


class LongbridgeCredentialsMissing(LongbridgeError):
    """缺少长桥凭证。"""


class UnitCalibrationError(LongbridgeError):
    """成交量/成交额无法与 TDX 口径可靠对齐。"""


@dataclass(frozen=True)
class UnitCalibration:
    volume_multiplier: float
    amount_multiplier: float
    overlap_days: int
    volume_median_error: float
    amount_median_error: float


def credentials_available() -> bool:
    return all(bool(os.environ.get(key, "").strip()) for key in REQUIRED_ENV)


def missing_credentials() -> list[str]:
    return [key for key in REQUIRED_ENV if not os.environ.get(key, "").strip()]


def to_longbridge_symbol(code: str) -> str:
    """项目内 A 股代码 → 长桥代码。

    与 TDX 现有规则一致：6→SH，0/3→SZ，4/8/9→BJ；带 sh/sz 前缀的
    指数或 ETF 保留其明确交易所；已有后缀（如 980016.CNI）原样返回。
    """
    code = str(code).strip()
    if not code:
        raise ValueError("证券代码不能为空")
    if "." in code:
        return code.upper()
    low = code.lower()
    if low.startswith(("sh", "sz", "bj")) and code[2:].isdigit():
        return f"{code[2:]}.{code[:2].upper()}"
    if not code.isdigit():
        raise ValueError(f"无法识别的 A 股代码：{code}")
    suffix = "SH" if code[0] == "6" else "SZ" if code[0] in ("0", "3") else "BJ"
    return f"{code}.{suffix}"


def _quote_context():
    missing = missing_credentials()
    if missing:
        raise LongbridgeCredentialsMissing(f"缺少长桥环境变量：{', '.join(missing)}")
    try:
        from longbridge.openapi import Config, QuoteContext
    except ImportError as exc:
        raise LongbridgeError("未安装 longbridge SDK，请先安装 requirements") from exc
    cfg = Config.from_apikey(
        os.environ["LONGBRIDGE_APP_KEY"],
        os.environ["LONGBRIDGE_APP_SECRET"],
        os.environ["LONGBRIDGE_ACCESS_TOKEN"],
        enable_print_quote_packages=False,
    )
    return QuoteContext(cfg)


def _as_float(value) -> float:
    if isinstance(value, Decimal):
        return float(value)
    return float(value)


def fetch_history_raw(
    code: str,
    start: date,
    end: date,
    *,
    context=None,
) -> pd.DataFrame:
    """拉取前复权日 K，保留长桥原始 volume/turnover 供后续单位校准。"""
    try:
        from longbridge.openapi import AdjustType, Period, TradeSessions
    except ImportError as exc:
        raise LongbridgeError("未安装 longbridge SDK，请先安装 requirements") from exc

    ctx = context or _quote_context()
    symbol = to_longbridge_symbol(code)
    try:
        candles = ctx.history_candlesticks_by_date(
            symbol,
            Period.Day,
            AdjustType.ForwardAdjust,
            start,
            end,
            TradeSessions.Intraday,
        )
    except Exception as exc:
        if getattr(exc, "code", None) == 401004:
            raise LongbridgeError(
                "长桥 Access Token 无法通过服务端验证（401004 token invalid）；"
                "请在开发者后台重新生成 Access Token，若同时重置了 App Secret 也需一并更新"
            ) from exc
        raise LongbridgeError(f"长桥历史日K请求失败（{symbol}）：{str(exc)[:180]}") from exc

    rows = []
    for item in candles or []:
        ts = pd.Timestamp(item.timestamp)
        if ts.tzinfo is not None:
            ts = ts.tz_convert("Asia/Shanghai").tz_localize(None)
        rows.append({
            "日期": ts.normalize(),
            "开盘": _as_float(item.open),
            "收盘": _as_float(item.close),
            "最高": _as_float(item.high),
            "最低": _as_float(item.low),
            "成交量_raw": _as_float(item.volume),
            "成交额_raw": _as_float(item.turnover),
            "symbol": str(code),
        })
    df = pd.DataFrame(rows)
    if df.empty:
        return pd.DataFrame(columns=[
            "日期", "开盘", "收盘", "最高", "最低",
            "成交量_raw", "成交额_raw", "symbol",
        ])
    df = df.drop_duplicates("日期", keep="last").sort_values("日期").reset_index(drop=True)
    _validate_raw(df)
    return df


def _validate_raw(df: pd.DataFrame) -> None:
    numeric = ["开盘", "收盘", "最高", "最低", "成交量_raw", "成交额_raw"]
    if df["日期"].isna().any() or df["日期"].duplicated().any():
        raise LongbridgeError("长桥日K包含空日期或重复日期")
    if not np.isfinite(df[numeric].to_numpy(dtype=float)).all():
        raise LongbridgeError("长桥日K包含 NaN 或 Inf")
    if (df[["开盘", "收盘", "最高", "最低"]] <= 0).any().any():
        raise LongbridgeError("长桥日K包含非正价格")
    if (df[["成交量_raw", "成交额_raw"]] < 0).any().any():
        raise LongbridgeError("长桥日K包含负成交量或负成交额")
    upper = df[["开盘", "收盘", "最低"]].max(axis=1)
    lower = df[["开盘", "收盘", "最高"]].min(axis=1)
    if (df["最高"] < upper).any() or (df["最低"] > lower).any():
        raise LongbridgeError("长桥日K的 OHLC 关系非法")


def _renamed_tdx(tdx: pd.DataFrame) -> pd.DataFrame:
    aliases = {
        "date": "日期", "open": "开盘", "close": "收盘", "high": "最高",
        "low": "最低", "volume": "成交量", "amount": "成交额",
    }
    out = tdx.rename(columns={k: v for k, v in aliases.items() if k in tdx.columns}).copy()
    required = ["日期", "收盘", "成交量", "成交额"]
    absent = [c for c in required if c not in out.columns]
    if absent:
        raise UnitCalibrationError(f"TDX 重叠数据缺少列：{', '.join(absent)}")
    out["日期"] = pd.to_datetime(out["日期"]).dt.normalize()
    return out


def _infer_multiplier(
    raw: pd.Series,
    expected: pd.Series,
    *,
    candidates: Iterable[float],
    label: str,
    tolerance: float,
) -> tuple[float, float]:
    raw_v = pd.to_numeric(raw, errors="coerce").to_numpy(dtype=float)
    exp_v = pd.to_numeric(expected, errors="coerce").to_numpy(dtype=float)
    valid = np.isfinite(raw_v) & np.isfinite(exp_v) & (raw_v > 0) & (exp_v > 0)
    if valid.sum() < 2:
        raise UnitCalibrationError(f"{label}重叠有效交易日不足 2 天，无法确认单位")
    raw_v, exp_v = raw_v[valid], exp_v[valid]
    scores = []
    for multiplier in candidates:
        converted = raw_v * float(multiplier)
        rel = np.abs(converted - exp_v) / np.maximum(np.abs(exp_v), 1.0)
        scores.append((float(np.median(rel)), float(multiplier)))
    score, multiplier = min(scores)
    if score > tolerance:
        detail = ", ".join(f"x{m:g}={s:.2%}" for s, m in scores)
        raise UnitCalibrationError(
            f"{label}无法与 TDX 对齐（最佳中位误差 {score:.2%}；{detail}）"
        )
    return multiplier, score


def calibrate_units(raw: pd.DataFrame, tdx: pd.DataFrame) -> UnitCalibration:
    """用同日 TDX 完整行情识别长桥成交量/成交额倍率。"""
    tdx_n = _renamed_tdx(tdx)
    raw_n = raw.copy()
    raw_n["日期"] = pd.to_datetime(raw_n["日期"]).dt.normalize()
    overlap = raw_n.merge(
        tdx_n[["日期", "收盘", "成交量", "成交额"]],
        on="日期",
        how="inner",
        suffixes=("_lb", "_tdx"),
    )
    if len(overlap) < 2:
        raise UnitCalibrationError("长桥与 TDX 的重叠交易日不足 2 天，无法校准单位")

    overlap = overlap.sort_values("日期")
    price_errors = (
        np.abs(overlap["收盘_lb"] - overlap["收盘_tdx"])
        / np.maximum(np.abs(overlap["收盘_tdx"]), 1e-9)
    )
    price_error = float(np.median(price_errors))
    last_price_error = float(price_errors.iloc[-1])
    if (not np.isfinite(price_error) or not np.isfinite(last_price_error)
            or price_error > 0.005 or last_price_error > 0.005):
        raise UnitCalibrationError(
            f"长桥前复权与 TDX 收盘价不连续（重叠日中位误差 {price_error:.2%}，"
            f"末个重叠日误差 {last_price_error:.2%}）"
        )

    volume_multiplier, volume_error = _infer_multiplier(
        overlap["成交量_raw"], overlap["成交量"],
        candidates=(1.0, 100.0), label="成交量", tolerance=0.03,
    )
    amount_multiplier, amount_error = _infer_multiplier(
        overlap["成交额_raw"], overlap["成交额"],
        candidates=(1.0, 10.0, 100.0, 1000.0, 10000.0),
        label="成交额", tolerance=0.05,
    )
    return UnitCalibration(
        volume_multiplier=volume_multiplier,
        amount_multiplier=amount_multiplier,
        overlap_days=len(overlap),
        volume_median_error=volume_error,
        amount_median_error=amount_error,
    )


def normalize_with_tdx(
    raw: pd.DataFrame,
    tdx: pd.DataFrame,
    *,
    code: str,
    is_index: bool = False,
) -> tuple[pd.DataFrame, UnitCalibration]:
    """将长桥原始日K转换成与 TDX 切片一致的内存 DataFrame。"""
    calibration = calibrate_units(raw, tdx)
    out = pd.DataFrame({
        "日期": pd.to_datetime(raw["日期"]).dt.normalize(),
        "开盘": raw["开盘"].astype(float),
        "收盘": raw["收盘"].astype(float),
        "最高": raw["最高"].astype(float),
        "最低": raw["最低"].astype(float),
        "成交量": raw["成交量_raw"].astype(float) * calibration.volume_multiplier,
        "成交额": raw["成交额_raw"].astype(float) * calibration.amount_multiplier,
        "symbol": str(code),
    })
    if not is_index:
        out.insert(1, "股票代码", str(code))
        for col in ["振幅", "涨跌幅", "涨跌额", "换手率"]:
            out[col] = np.nan
        out = out[[
            "日期", "股票代码", "开盘", "收盘", "最高", "最低",
            "成交量", "成交额", "振幅", "涨跌幅", "涨跌额", "换手率", "symbol",
        ]]
    return out, calibration
