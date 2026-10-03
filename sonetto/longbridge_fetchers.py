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
from pathlib import Path
import re
from typing import Iterable, Optional

import numpy as np
import pandas as pd


REQUIRED_ENV = (
    "LONGBRIDGE_APP_KEY",
    "LONGBRIDGE_APP_SECRET",
    "LONGBRIDGE_ACCESS_TOKEN",
)
OAUTH_CLIENT_ID_ENV = "LONGBRIDGE_OAUTH_CLIENT_ID"
REGION_ENV = "LONGBRIDGE_REGION"
CN_ENDPOINTS = {
    "http_url": "https://openapi.longbridge.cn",
    "quote_ws_url": "wss://openapi-quote.longbridge.cn/v2",
    "trade_ws_url": "wss://openapi-trade.longbridge.cn/v2",
}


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
    client_id = os.environ.get(OAUTH_CLIENT_ID_ENV, "").strip()
    if client_id:
        return oauth_token_path(client_id).is_file()
    return all(bool(os.environ.get(key, "").strip()) for key in REQUIRED_ENV)


def missing_credentials() -> list[str]:
    return [key for key in REQUIRED_ENV if not os.environ.get(key, "").strip()]


def oauth_token_path(client_id: str) -> Path:
    client_id = str(client_id).strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", client_id):
        raise LongbridgeCredentialsMissing("LONGBRIDGE_OAUTH_CLIENT_ID 格式非法")
    return Path.home() / ".longbridge" / "openapi" / "tokens" / client_id


def oauth_config_kwargs() -> dict[str, str]:
    """返回显式 SDK 端点；大陆 OAuth 必须与 CN 行情网关保持一致。"""
    region = os.environ.get(REGION_ENV, "").strip().lower()
    if region not in ("", "cn", "global"):
        raise LongbridgeCredentialsMissing("LONGBRIDGE_REGION 仅支持 cn 或 global")
    kwargs = dict(CN_ENDPOINTS) if region == "cn" else {}
    for argument, env_name in {
        "http_url": "LONGBRIDGE_HTTP_URL",
        "quote_ws_url": "LONGBRIDGE_QUOTE_WS_URL",
        "trade_ws_url": "LONGBRIDGE_TRADE_WS_URL",
    }.items():
        value = os.environ.get(env_name, "").strip()
        if value:
            kwargs[argument] = value
    return kwargs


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
    try:
        from longbridge.openapi import Config, OAuthBuilder, QuoteContext
    except ImportError as exc:
        raise LongbridgeError("未安装 longbridge SDK，请先安装 requirements") from exc

    client_id = os.environ.get(OAUTH_CLIENT_ID_ENV, "").strip()
    if client_id:
        token_path = oauth_token_path(client_id)
        if not token_path.is_file():
            raise LongbridgeCredentialsMissing(
                "长桥 OAuth 尚未完成首次授权；请运行 "
                "python scripts/datasource/longbridge_oauth_setup.py"
            )

        def _interactive_auth_required(_url):
            raise LongbridgeCredentialsMissing(
                "长桥 OAuth 缓存已失效；请重新运行 "
                "python scripts/datasource/longbridge_oauth_setup.py"
            )

        try:
            oauth = OAuthBuilder(client_id).build(_interactive_auth_required)
            cfg = Config.from_oauth(
                oauth,
                enable_print_quote_packages=False,
                **oauth_config_kwargs(),
            )
        except LongbridgeCredentialsMissing:
            raise
        except Exception as exc:
            raise LongbridgeError(f"长桥 OAuth 初始化失败：{str(exc)[:180]}") from exc
    else:
        missing = missing_credentials()
        if missing:
            raise LongbridgeCredentialsMissing(
                f"缺少长桥 OAuth Client ID 或 Legacy 环境变量：{', '.join(missing)}"
            )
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
        if getattr(exc, "code", None) == 500000:
            trace_id = getattr(exc, "trace_id", None)
            trace_text = f"，trace_id={trace_id}" if trace_id else ""
            raise LongbridgeError(
                "长桥已接受认证，但行情服务返回 500000 internal error；"
                "这通常需要长桥检查账户的 OpenAPI 后端开通状态"
                f"{trace_text}"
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
    # fallback_fetchers（Tushare/baostock）复用本校验，文案不指名来源
    numeric = ["开盘", "收盘", "最高", "最低", "成交量_raw", "成交额_raw"]
    if df["日期"].isna().any() or df["日期"].duplicated().any():
        raise LongbridgeError("日K包含空日期或重复日期")
    if not np.isfinite(df[numeric].to_numpy(dtype=float)).all():
        raise LongbridgeError("日K包含 NaN 或 Inf")
    if (df[["开盘", "收盘", "最高", "最低"]] <= 0).any().any():
        raise LongbridgeError("日K包含非正价格")
    if (df[["成交量_raw", "成交额_raw"]] < 0).any().any():
        raise LongbridgeError("日K包含负成交量或负成交额")
    upper = df[["开盘", "收盘", "最低"]].max(axis=1)
    lower = df[["开盘", "收盘", "最高"]].min(axis=1)
    if (df["最高"] < upper).any() or (df["最低"] > lower).any():
        raise LongbridgeError("日K的 OHLC 关系非法")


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


def calibrate_units(raw: pd.DataFrame, tdx: pd.DataFrame, *, is_index: bool = False) -> UnitCalibration:
    """用同日 TDX 完整行情识别补缺源成交量/成交额倍率。

    成交量候选：个股只允许 ×1(股)/×100(手→股)，绝不允许缩量；指数/ETF 的
    TDX 切片以手计（长桥/Tushare 恰为同口径 ×1），另放开 ×0.01(股→手，
    baostock 指数需要)。
    """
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
        raise UnitCalibrationError("补缺源与 TDX 的重叠交易日不足 2 天，无法校准单位")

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
            f"补缺源前复权与 TDX 收盘价不连续（重叠日中位误差 {price_error:.2%}，"
            f"末个重叠日误差 {last_price_error:.2%}）"
        )

    volume_multiplier, volume_error = _infer_multiplier(
        overlap["成交量_raw"], overlap["成交量"],
        candidates=(0.01, 1.0, 100.0) if is_index else (1.0, 100.0),
        label="成交量", tolerance=0.03,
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
    """将补缺源原始日K转换成与 TDX 切片一致的内存 DataFrame。"""
    calibration = calibrate_units(raw, tdx, is_index=is_index)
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
