"""聚美智数（阿里云市场 cmapi00065924）兜底日 K 适配层。

与 fallback_fetchers 相同的原始输出契约：只拉取、不做任何单位换算。
聚美实测口径为成交量=手、成交额=元，但绝不在此硬编码——调用方必须经
normalize_with_tdx 用 TDX 重叠日逐日对账识别倍率（个股 ×100 手→股、
成交额 ×1 元均落在允许候选集合内），校准失败即放弃该源降级下一环。

复权口径：统一取不复权（fuquan=0），与 Tushare/baostock 兜底源一致。
尾部窗口内无除权时不复权 == 前复权，与 TDX 前复权切片逐日一致；窗口内有
除权时 TDX 锚点已漂移，收盘价连续性护栏会整体拒绝并引导用户全库更新。

接口特性：POST application/x-www-form-urlencoded，APPCODE 简单认证。
无起止日期参数，只按 limit 返回最近 N 根日K，故只适合尾部补缺，不做历史建库。
"""
from __future__ import annotations

import os
from datetime import date

import pandas as pd
import requests

from sonetto.fallback_fetchers import RAW_COLUMNS, _finalize, to_tushare_code
from sonetto.longbridge_fetchers import LongbridgeError

API_URL = "https://jmqqgphqcx.market.alicloudapi.com/finance/a-kline-restoration"
APPCODE_ENV = "JUMEI_APPCODE"
# 单次调用即返回最近 N 根日K；库半月/一月更新一次，尾部缺口远小于此。
_MAX_BARS = 100
# 聚美字段 → 项目内字段（成交量/成交额取原值，倍率交由校准闸门识别）。
_FIELD = {
    "开盘": "open", "收盘": "close_px", "最高": "high_px", "最低": "low_px",
    "成交量_raw": "volume", "成交额_raw": "value",
}


def to_jumei_symbol(code: str) -> str:
    """项目内代码 → 聚美 symbol（sh600000 / sz000001，小写前缀 + 6 位）。

    复用 to_tushare_code 统一处理 600000 / sh600000 / 000001.SZ 三种写法。
    北交所（BJ）与国证（CNI）聚美 A 股 K 线不覆盖，响亮拒绝交链尾报错。
    """
    ts_code = to_tushare_code(code)
    num, suffix = ts_code.split(".", 1)
    if suffix == "SH":
        return f"sh{num}"
    if suffix == "SZ":
        return f"sz{num}"
    raise LongbridgeError(f"聚美不支持 {suffix} 市场代码：{code}")


def fetch_history_raw_jumei(
    code: str,
    start: date,
    end: date,
    *,
    is_index: bool = False,  # noqa: ARG001 —— 与兜底源同签名；聚美端点不分股/指
    timeout: float = 15.0,
) -> pd.DataFrame:
    """聚美不复权日 K，原始 volume/value（实测手/元，但不在此换算）。"""
    appcode = os.environ.get(APPCODE_ENV, "").strip()
    if not appcode:
        raise LongbridgeError("未配置 JUMEI_APPCODE")
    symbol = to_jumei_symbol(code)
    try:
        resp = requests.post(
            API_URL,
            headers={
                "Authorization": f"APPCODE {appcode}",
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            },
            data={"symbol": symbol, "type": "101", "fuquan": "0", "limit": str(_MAX_BARS)},
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise LongbridgeError(f"聚美日K请求失败（{symbol}）：{str(exc)[:120]}") from exc

    # 阿里云网关错误（配额耗尽/鉴权失败/限流）走 HTTP 状态码 + X-Ca-Error-Message
    gateway_err = resp.headers.get("X-Ca-Error-Message")
    if resp.status_code != 200:
        raise LongbridgeError(
            f"聚美 HTTP {resp.status_code}（{symbol}）：{gateway_err or resp.text[:120]}"
        )
    try:
        payload = resp.json()
    except ValueError as exc:
        raise LongbridgeError(f"聚美返回非 JSON（{symbol}）：{resp.text[:120]}") from exc
    if payload.get("code") != 200:
        raise LongbridgeError(
            f"聚美业务失败（{symbol}）：code={payload.get('code')} msg={payload.get('msg')}"
        )

    items = ((payload.get("data") or {}).get("list")) or []
    start_ts, end_ts = pd.Timestamp(start), pd.Timestamp(end)
    rows = []
    for it in items:
        day = pd.Timestamp(str(it["day"])).normalize()  # 日K为纯日期；normalize 稳妥兜底
        if day < start_ts or day > end_ts:
            continue  # 接口无日期参数，只能取回近 N 根后按窗口过滤
        row = {"日期": day, "symbol": str(code)}
        for target, source in _FIELD.items():
            row[target] = float(it[source])
        rows.append(row)
    df = _finalize(rows)
    return df[RAW_COLUMNS] if not df.empty else df
