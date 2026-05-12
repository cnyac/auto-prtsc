"""
跨市场形态匹配引擎（实验性）
- 对 A股宽表和美股宽表分别做滑窗匹配，汇总后取全局 Top N
- use_volume 永远为 False（跨市场量能单位不可比）
- 只依赖 engine.py 中的纯函数，不依赖 run_pattern_search
"""
import os
import sys
import json
import numpy as np
import pandas as pd

_CROSS_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT_DIR = os.path.dirname(_CROSS_DIR)

# 如果从 worktree 运行，数据文件不在 _ROOT_DIR；可用环境变量 QUANT_ROOT 指定主工程目录
# 例：set QUANT_ROOT=D:\git\auto prtsc && python cross_market/app.py
_DATA_ROOT = os.environ.get("QUANT_ROOT", _ROOT_DIR)

sys.path.insert(0, _ROOT_DIR)
# 也把主工程目录加进去，确保能 import engine.py
if _DATA_ROOT != _ROOT_DIR:
    sys.path.insert(0, _DATA_ROOT)

from engine import (
    load_local_market_data,
    vectorized_matching,
    apply_nms_per_stock,
    load_ohlcv_from_slice,
)

# ── 路径常量（数据文件相对于 _DATA_ROOT，代码文件相对于 _ROOT_DIR）────────────
_A_PARQUET  = os.path.join(_DATA_ROOT, "a",  "A_Share_Daily_Close_Wide.parquet")
_US_PARQUET = os.path.join(_DATA_ROOT, "us", "US_Daily_Close_Wide.parquet")
_A_NAMES    = os.path.join(_DATA_ROOT, "a",  "A_Share_Daily_Close_Wide_Names.json")
_US_NAMES   = os.path.join(_DATA_ROOT, "us", "US_Daily_Close_Wide_Names.json")
_A_SLICES   = os.path.join(_DATA_ROOT, "quant_data", "slices")
_US_SLICES  = os.path.join(_DATA_ROOT, "quant_data", "us", "slices")

DISPLAY_LEFT  = 70
DISPLAY_RIGHT = 70
SIM_THRESHOLD = 80          # 初筛阈值，与稳定版一致


def _load_names(path):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return {}


def _load_both_markets():
    """加载两个市场的宽表，返回 (matrix, stocks, dates) 元组对。"""
    if not os.path.exists(_A_PARQUET):
        raise FileNotFoundError(f"A股宽表不存在: {_A_PARQUET}\n请先运行 a/build.py 构建宽表")
    if not os.path.exists(_US_PARQUET):
        raise FileNotFoundError(f"美股宽表不存在: {_US_PARQUET}\n请先运行 us/build.py 构建宽表")
    a  = load_local_market_data(_A_PARQUET)
    us = load_local_market_data(_US_PARQUET)
    return a, us


def _ohlcv_for_window(code, slices_dir, disp_dates):
    """从切片文件中提取显示窗口内的 OHLCV dict。"""
    _, _, slice_ohlcv = load_ohlcv_from_slice(code, slices_dir)
    if not slice_ohlcv:
        return {}
    return {d: slice_ohlcv[d] for d in disp_dates if d in slice_ohlcv}


def _match_one_market(matrix, stock_list, date_list, target_pattern, L, market_label):
    """
    对单个市场矩阵跑 L 长度的滑窗匹配，返回 DataFrame。
    列：market, code, time_idx, similarity, length
    """
    if matrix.shape[1] < L:
        return pd.DataFrame()

    sim = vectorized_matching(matrix, target_pattern)   # use_volume=False (默认)
    si, ti = np.where(sim >= SIM_THRESHOLD)
    if len(si) == 0:
        return pd.DataFrame()

    df = pd.DataFrame({
        "code":       [stock_list[i] for i in si],
        "time_idx":   ti,
        "similarity": sim[si, ti],
        "length":     L,
    })
    # 排除结束边界不足 2 日的窗口
    df = df[df["time_idx"] < (matrix.shape[1] - L - 2)]
    if df.empty:
        return pd.DataFrame()

    # 每只股票内 NMS
    nms_parts = []
    for code_val, grp in df.groupby("code"):
        nms = apply_nms_per_stock(grp[["time_idx", "similarity", "length"]], L)
        nms = nms.copy()
        nms["code"] = code_val
        nms["market"] = market_label
        nms_parts.append(nms)

    return pd.concat(nms_parts, ignore_index=True) if nms_parts else pd.DataFrame()


def run_cross_market_match(code, market, length_min, length_max, top_n=20):
    """
    在 A股 + 美股合并池中搜索与目标形态最相似的历史片段。

    参数：
        code        目标股票代码（A股: '000001'，美股: 'AAPL'）
        market      目标股票所属市场，'A' 或 'US'
        length_min  形态最小长度
        length_max  形态最大长度（决定目标高亮区）
        top_n       最终返回条数

    返回：
        (matches: list[dict], target_info: dict)
        每条 match 包含 'market' 字段标注 'A' 或 'US'
    """
    if length_min < 2:
        raise ValueError(f"最小形态长度不能小于2（当前：{length_min}）")
    if length_max > 60:
        raise ValueError(f"最大形态长度不能超过60（当前：{length_max}）")
    if length_min > length_max:
        raise ValueError(f"最小长度({length_min}) > 最大长度({length_max})")

    (a_mat, a_stocks, a_dates), (us_mat, us_stocks, us_dates) = _load_both_markets()
    a_names  = _load_names(_A_NAMES)
    us_names = _load_names(_US_NAMES)

    # 获取目标序列
    market = market.upper()
    if market == "A":
        if code not in a_stocks:
            raise ValueError(f"代码 {code} 不在 A股宽表中")
        target_series = a_mat[a_stocks.index(code)]
    else:
        code_up = code.upper()
        if code_up not in us_stocks:
            raise ValueError(f"代码 {code_up} 不在美股宽表中")
        code = code_up
        target_series = us_mat[us_stocks.index(code)]

    # ── 遍历所有长度，两市场分别匹配 ───────────────────────────────────────
    all_parts = []
    for L in range(length_min, length_max + 1):
        target_pattern = target_series[-L:]
        print(f"[跨市场] L={L}: A股({len(a_stocks)}) + 美股({len(us_stocks)}) ...")
        for lbl, mat, stocks, dates in [("A", a_mat, a_stocks, a_dates),
                                         ("US", us_mat, us_stocks, us_dates)]:
            part = _match_one_market(mat, stocks, dates, target_pattern, L, lbl)
            if not part.empty:
                all_parts.append(part)

    if not all_parts:
        target_info = _build_target_info(
            code, market, target_series,
            a_dates if market == "A" else us_dates,
            a_names if market == "A" else us_names,
            length_max)
        return [], target_info

    # ── 全局合并，去重，取 Top N ────────────────────────────────────────────
    combined = pd.concat(all_parts, ignore_index=True).sort_values("similarity", ascending=False)
    seen, final_rows = set(), []
    for _, r in combined.iterrows():
        key = (r["market"], r["code"], int(r["time_idx"]), int(r["length"]))
        if key not in seen:
            seen.add(key)
            final_rows.append(r)
        if len(final_rows) >= top_n:
            break

    # ── 组装结果（含 OHLCV 详情）─────────────────────────────────────────
    date_map   = {"A": a_dates, "US": us_dates}
    slices_map = {"A": _A_SLICES, "US": _US_SLICES}
    names_map  = {"A": a_names,  "US": us_names}

    matches = []
    for r in final_rows:
        mkt    = r["market"]
        c_code = r["code"]
        s_idx  = int(r["time_idx"])
        l_val  = int(r["length"])
        d_list = date_map[mkt]

        disp_s = max(0, s_idx - DISPLAY_LEFT)
        disp_e = min(len(d_list), s_idx + l_val + DISPLAY_RIGHT)
        disp_dates = d_list[disp_s:disp_e]

        matches.append({
            "market":          mkt,
            "code":            c_code,
            "name":            names_map[mkt].get(c_code, c_code),
            "is_self":         (c_code == code and mkt == market),
            "similarity":      float(r["similarity"]),
            "length":          l_val,
            "date_range":      f"{d_list[s_idx]} ~ {d_list[s_idx + l_val - 1]}",
            "start_date":      d_list[s_idx],
            "highlight_start": d_list[s_idx],
            "highlight_end":   d_list[s_idx + l_val - 1],
            "dates":           disp_dates,
            "ohlcv":           _ohlcv_for_window(c_code, slices_map[mkt], disp_dates),
        })

    ref_dates = a_dates if market == "A" else us_dates
    target_info = _build_target_info(
        code, market, target_series, ref_dates,
        a_names if market == "A" else us_names,
        length_max)

    return matches, target_info


def _build_target_info(code, market, target_series, ref_dates, name_map, target_L):
    target_end   = len(target_series)
    target_start = target_end - target_L

    disp_s = max(0, target_start - DISPLAY_LEFT)
    disp_e = min(len(ref_dates), target_end + DISPLAY_RIGHT)
    disp_dates = ref_dates[disp_s:disp_e]

    slices_dir = _A_SLICES if market == "A" else _US_SLICES
    ohlcv = _ohlcv_for_window(code, slices_dir, disp_dates)

    return {
        "market":          market,
        "code":            code,
        "name":            name_map.get(code, code),
        "similarity":      100.0,
        "length":          target_L,
        "date_range":      f"{ref_dates[target_start]} ~ {ref_dates[target_end - 1]}",
        "start_date":      ref_dates[target_start],
        "highlight_start": ref_dates[target_start],
        "highlight_end":   ref_dates[target_end - 1],
        "dates":           disp_dates,
        "ohlcv":           ohlcv,
    }
