"""同花顺原表读取。只整理内存中的输入，不改原件或行情库。"""
import hashlib
import io
import re
from pathlib import Path

import numpy as np
import pandas as pd


ALIASES = {
    "date": ("日期", "时间", "日期时间", "datetime", "date"),
    "open": ("开盘", "开盘价", "open"),
    "high": ("最高", "最高价", "high"),
    "low": ("最低", "最低价", "low"),
    "close": ("收盘", "收盘价", "close"),
}
# 同等完整度时优先真实成交量，其次总手，再成交额；不把换手率、成交次数当量能。
ACTIVITY_ALIASES = ("成交量", "总手", "volume", "vol", "成交额", "金额", "amount", "turnover")


def _column(value):
    return re.sub(r"\s|\([^)]*\)|（[^）]*）", "", str(value)).strip().lower()


def numeric(values):
    text = values.astype(str).str.strip().str.strip("\"'").str.replace(",", "", regex=False)
    # 同花顺有时把显示单位直接写进单元格。
    factor = np.where(text.str.endswith("亿"), 1e8, np.where(text.str.endswith("万"), 1e4, 1.0))
    out = pd.to_numeric(text.str.replace(r"[万亿]$", "", regex=True), errors="coerce") * factor
    return out.where(np.isfinite(out))


def read_frame(path):
    raw = Path(path).read_bytes()
    if raw.startswith(b"PK\x03\x04"):
        frames = pd.read_excel(io.BytesIO(raw), sheet_name=None, header=None, engine="openpyxl")
    elif raw.startswith(bytes.fromhex("d0cf11e0a1b11ae1")):
        frames = pd.read_excel(io.BytesIO(raw), sheet_name=None, header=None, engine="xlrd")
    else:
        frames = {}
        for encoding in ("utf-8-sig", "gb18030", "utf-16"):
            try:
                text = raw.decode(encoding)
            except UnicodeError:
                continue
            for sep in ("\t", ",", ";"):
                try:
                    frame = pd.read_csv(io.StringIO(text), sep=sep, header=None, dtype=str)
                except (pd.errors.ParserError, pd.errors.EmptyDataError):
                    continue
                if frame.shape[1] >= 5:
                    frames[f"{encoding}/{sep}"] = frame
            if frames:
                break
    for frame in frames.values():
        for i in range(min(30, len(frame))):
            headers = [_column(x) for x in frame.iloc[i]]
            if all(any(a in headers for a in aliases) for aliases in ALIASES.values()):
                result = frame.iloc[i + 1:].copy()
                result.columns = [str(x).strip() for x in frame.iloc[i]]
                result = result.dropna(how="all")
                return result, raw
    raise ValueError("找不到时间、开盘、最高、最低、收盘列，请导出包含价格的原表。")


def read_table(path, volume_unit_factor=1):
    frame, raw = read_frame(path)
    columns = [_column(c) for c in frame.columns]
    data = pd.DataFrame(index=frame.index)
    for field, aliases in ALIASES.items():
        col = next(columns.index(a) for a in aliases if a in columns)
        data[field] = frame.iloc[:, col]
    # 保留分钟/秒，不能把同一天的多根K线折叠成一根。
    date_text = data["date"].astype(str).str.strip().str.strip("\"'")
    date_text = date_text.str.replace(r"[,，][一二三四五六日天].*$", "", regex=True)
    data["date"] = pd.to_datetime(date_text, format="mixed", errors="coerce")
    for field in ("open", "high", "low", "close"):
        data[field] = numeric(data[field])
    bad = data[["date", "open", "high", "low", "close"]].isna().any(axis=1)
    if bad.any():
        rows = ", ".join(str(int(i) + 1) for i in data.index[bad][:8])
        raise ValueError(f"第 {rows} 行缺少有效时间或开高低收价格；量能空值可忽略，价格空值不能自动拼接。")
    if data["date"].duplicated().any():
        raise ValueError("原表有重复时间，请保留完整分时时间或移除重复记录。")
    if (data["close"] <= 0).any():
        raise ValueError("收盘价必须大于零。")
    selected, selected_idx, best_count = None, None, -1
    counts = []
    for alias in ACTIVITY_ALIASES:
        for i, col in enumerate(columns):
            if col != alias:
                continue
            values = numeric(frame.iloc[:, i]).where(lambda x: x >= 0)
            count = int(values.notna().sum())
            counts.append({"column": str(frame.columns[i]), "valid": count})
            if count > best_count:
                selected, selected_idx, best_count = values, i, count
    data["activity"] = selected if selected is not None else np.nan
    data = data.sort_values("date", kind="stable")
    intraday = (data["date"] != data["date"].dt.normalize()).any()
    dates = data["date"].dt.strftime("%Y-%m-%d %H:%M:%S" if intraday else "%Y-%m-%d").tolist()
    chosen = str(frame.columns[selected_idx]) if selected_idx is not None else None
    # 图表的 volume/amount 保留各自含义。代理量能另放 activity，绝不冒充金额/股数。
    def display_values(aliases, factor=1):
        i = next((columns.index(a) for a in aliases if a in columns), None)
        if i is None:
            return pd.Series(np.nan, index=data.index)
        return numeric(frame.iloc[:, i]).reindex(data.index).where(lambda x: x >= 0) * factor
    volumes = display_values(("成交量", "总手", "volume", "vol"), volume_unit_factor)
    amounts = display_values(("成交额", "金额", "amount", "turnover"))
    ohlcv = {}
    for j, (idx, row) in enumerate(data.iterrows()):
        bar = {key: float(row[key]) for key in ("open", "high", "low", "close")}
        bar["volume"] = float(volumes.loc[idx]) if pd.notna(volumes.loc[idx]) else None
        bar["amount"] = float(amounts.loc[idx]) if pd.notna(amounts.loc[idx]) else None
        ohlcv[dates[j]] = bar
    identity = {}
    for key, aliases in (("code", ("代码", "证券代码", "股票代码")), ("name", ("名称", "证券名称", "股票名称"))):
        for alias in aliases:
            if alias in columns:
                vals = frame.iloc[:, columns.index(alias)].dropna().astype(str).str.strip().unique()
                if len(vals) == 1:
                    identity[key] = vals[0]
                elif len(vals) > 1:
                    raise ValueError("原表包含多个品种，请每次上传一个品种的K线。")
                break
    # 内容标识让同名 Table.xlsx 的不同导出不会覆盖彼此的报告。
    identity.setdefault("code", "IMPORT-" + hashlib.sha256(raw).hexdigest()[:12])
    identity.setdefault("name", Path(path).stem)
    meta = dict(identity, rows=len(data), activity_column=chosen,
                activity_valid=max(0, best_count), activity_missing=len(data) - max(0, best_count),
                activity_candidates=counts)
    return data["close"].to_numpy(float), dates, ohlcv, data["activity"].to_numpy(float), meta


def masked_activity_distance(windows, target, recency_w):
    """比较量能形状：成对忽略缺失；单位缩放不改变结果；返回距离和有效权重比例。"""
    length = len(target)
    valid = np.isfinite(windows) & (windows >= 0) & np.isfinite(target) & (target >= 0)
    weights = valid * np.broadcast_to(recency_w, (length,))
    weight_sum = weights.sum(axis=-1)
    count = valid.sum(axis=-1)
    def norm(values):
        values = np.where(valid, values, 0.0)
        mean = values.sum(axis=-1, keepdims=True) / np.maximum(count[..., None], 1)
        logged = np.log1p(values / np.maximum(mean, 1e-300))
        lo = np.min(np.where(valid, logged, np.inf), axis=-1, keepdims=True)
        hi = np.max(np.where(valid, logged, -np.inf), axis=-1, keepdims=True)
        span = np.where(count[..., None] > 0, hi - lo, 0.0)
        normalized = (logged - np.where(np.isfinite(lo), lo, 0.0)) / np.maximum(span, 1e-12)
        return np.where(valid, normalized, 0.0), span[..., 0]
    a, a_span = norm(windows)
    b, b_span = norm(np.broadcast_to(target, windows.shape))
    usable = (count >= 2) & (a_span > 1e-12) & (b_span > 1e-12)
    squared = ((a - b) ** 2 * weights).sum(axis=-1)
    dist = np.sqrt(squared * length / np.maximum(weight_sum, 1e-12))
    coverage = np.where(usable, weight_sum / np.broadcast_to(recency_w, (length,)).sum(), 0.0)
    return np.where(usable, dist, 0.0), coverage
