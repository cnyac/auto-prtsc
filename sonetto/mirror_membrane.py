"""
mirror_membrane.py — 「鉴往 / The Mirror」瘦膜

把匹配引擎(run_pattern_search)的全量结果,裁成报告层所需的**最小结果包**。
这是护城河的唯一出口:

- 只出 top-2(默认),不出全部 15 条
- 只出 Fit Score + 日期窗 + 形态/后续收盘序列 + 后续走势统计
- **不暴露匹配方法**(无距离/权重/算法痕迹)
- **不暴露历史标的身份**(无被匹配股票的代码/名字)

纯函数,可脱离 Flask 单独测试。
"""

FWD_HORIZON = 20  # 后续走势回溯的交易日数


def _sorted_closes(ohlcv):
    """{date: {close,...}} → [(date, close)],按日期升序(日期字符串字典序即时间序)。"""
    return [(d, float(v["close"])) for d, v in sorted(ohlcv.items()) if "close" in v]


def _fwd_return(case_ohlcv, highlight_end, horizon=FWD_HORIZON):
    """从匹配窗结束日之后的真实收盘价,算后续 horizon 日走势统计。"""
    closes = _sorted_closes(case_ohlcv)
    dates = [d for d, _ in closes]
    if not highlight_end or highlight_end not in dates:
        return None, []
    i = dates.index(highlight_end)
    base = closes[i][1]
    fwd = [c for _, c in closes[i + 1:i + 1 + horizon]]
    if base <= 0 or not fwd:
        return None, []
    stats = {
        "horizon": f"{len(fwd)} 个交易日",
        "endReturnPct": round((fwd[-1] - base) / base * 100, 1),
        "maxReturnPct": round((max(fwd) - base) / base * 100, 1),
        "maxDrawdownPct": round((min(fwd) - base) / base * 100, 1),
    }
    return stats, fwd


def _closes_in_window(case_ohlcv, start, end):
    """匹配窗内(含端点)的收盘序列。"""
    return [round(c, 4) for d, c in _sorted_closes(case_ohlcv)
            if start and end and start <= d <= end]


def build_mirror_payload(results, target_info, target_name, market,
                         target_ohlcv_full=None, target_dates=None,
                         top_n=2, recent_days=250):
    """裁出报告层内容包。results 已按 similarity 降序。"""
    # ---- 目标:最近 recent_days 个交易日的 OHLCV,供报告层算支撑压力/指标 ----
    full = target_ohlcv_full or target_info.get("ohlcv", {})
    recent = sorted(full.items())[-recent_days:]
    target_ohlcv_list = []
    for d, v in recent:
        row = {"date": d}
        for c in ("open", "high", "low", "close", "volume", "amount"):
            if c in v:
                row[c] = float(v[c])
        target_ohlcv_list.append(row)
    last_close = float(recent[-1][1]["close"]) if recent else None
    as_of = recent[-1][0] if recent else None

    # ---- top-N 案例:只给分值/窗口/序列/后续走势,不给历史标的身份 ----
    cases = []
    for rank, m in enumerate(results[:top_n], start=1):
        fwd_stats, fwd_closes = _fwd_return(m.get("ohlcv", {}), m.get("highlight_end"))
        cases.append({
            "rank": rank,
            "fitScore": round(float(m["similarity"]), 1),
            "window": m.get("date_range", ""),
            "patternClose": _closes_in_window(m.get("ohlcv", {}),
                                              m.get("highlight_start"), m.get("highlight_end")),
            "forwardClose": [round(c, 4) for c in fwd_closes],
            "fwdReturn": fwd_stats,
        })

    return {
        "target": {
            "code": target_info.get("code"),
            "name": target_name,
            "market": market,
            "asOfDate": as_of,
            "lastClose": last_close,
            "ohlcv": target_ohlcv_list,
        },
        "cases": cases,
        "meta": {"engine": "mirror", "caseCount": len(cases)},
    }
