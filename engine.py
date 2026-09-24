import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view
import datetime
import json
import os

# ==========================================
# 1. 核心算法逻辑
# ==========================================
def _validate_pattern(target_pattern, min_length=2):
    """验证目标形态的有效性"""
    if len(target_pattern) < min_length:
        raise ValueError(f"形态长度不足：需要至少{min_length}个数据点，实际{len(target_pattern)}个")

    if np.any(np.isnan(target_pattern)) or np.any(np.isinf(target_pattern)):
        raise ValueError("形态数据包含NaN或Inf值")

    t_min, t_max = np.min(target_pattern), np.max(target_pattern)
    if t_max - t_min < 1e-6:
        raise ValueError(f"形态为水平线（价格不变），无法进行匹配。价格范围：{t_min:.4f} ~ {t_max:.4f}")

    return True

def _recency_weights(L, halflife_ratio=0.5):
    """近因权重：越靠近末端（今天）的日子权重越大，按指数衰减。

    halflife_ratio=0.5 表示半衰期为窗口长度的一半——末端与首端权重比约 4:1，
    有效样本数保留约 87%。

    归一化到 Σw = L，使加权距离与等权距离共用同一个上界 √L，
    因此得分映射 (1 - dist/√L) * 100 无需改动，两种模式的分数可直接比较。
    """
    halflife = max(L * halflife_ratio, 1e-6)
    lam = 0.5 ** (1.0 / halflife)
    w = lam ** np.arange(L - 1, -1, -1, dtype=float)   # 末端指数最小 → 权重最大
    return w * (L / w.sum())

def _effective_n(w):
    """有效样本数 (Σw)²/Σw²。压得太狠等于偷偷缩短窗口，需要盯住。"""
    return float(w.sum() ** 2 / np.sum(w ** 2))

# 分块匹配的单块临时数组预算。滑窗展开后每个通道的临时数组是
# (标的数 × 窗口数 × L) float64，全量物化在美股池上就是 1.13 GiB
# （917×4139×40×8），开均线偏离率还要再来 5 轮 —— 2026-08-14 用户实测
# "Unable to allocate 1.13 GiB for an array with shape (917, 4139, 40)"。
# 各标的之间完全独立（归一化与求和都只在 axis=2 上做），按标的分块后
# 结果逐位不变，只是峰值内存被压到这个预算量级。
_MATCH_CHUNK_BYTES = 128 * 1024 ** 2


def _chunk_size(n_windows, L):
    """一块能放多少只标的，至少 1 只（单只再大也只能硬算）。"""
    per_stock = max(n_windows * L * 8, 1)
    return max(1, int(_MATCH_CHUNK_BYTES // per_stock))


def _norm_windows_dist(windows, norm_t, rw):
    """滑窗按行 min-max 归一化后与目标形态的加权欧氏距离。

    全程在同一个临时数组上原地运算：物化 1 份而不是 4 份
    （原写法 `np.sum(rw * (norm_w - norm_t)**2)` 会连开 norm_w、差、平方、乘权重）。
    """
    mn = np.min(windows, axis=2, keepdims=True)
    mx = np.max(windows, axis=2, keepdims=True)
    buf = (windows - mn) / (mx - mn + 1e-9)
    buf -= norm_t
    buf **= 2
    buf *= rw
    return np.sqrt(buf.sum(axis=2))


def vectorized_matching(prices_matrix, target_pattern,
                        volume_matrix=None, target_volume=None,
                        ma_dev_matrix=None, target_ma=None,
                        vol_weight=0.0, ma_weight=0.0,
                        recency_w=None):
    _validate_pattern(target_pattern)

    L = len(target_pattern)
    if prices_matrix.shape[1] < L:
        raise ValueError(f"市场数据长度不足：需要至少{L}个交易日，实际{prices_matrix.shape[1]}个")

    # 近因权重；None → 标量 1.0，逐点乘法为恒等运算，等权路径分数逐位不变
    rw = 1.0 if recency_w is None else np.asarray(recency_w, dtype=float)

    t_min, t_max = np.min(target_pattern), np.max(target_pattern)
    norm_t = (target_pattern - t_min) / (t_max - t_min + 1e-9)

    # 目标侧的归一化只依赖 target，循环外算一次
    norm_vol_t = None
    use_vol = volume_matrix is not None and target_volume is not None
    if use_vol:
        log_vol_t = np.log1p(target_volume)
        norm_vol_t = (log_vol_t - log_vol_t.min()) / (log_vol_t.max() - log_vol_t.min() + 1e-9)

    norm_t_ma = None
    use_ma_ch = ma_dev_matrix is not None and target_ma is not None
    if use_ma_ch:
        norm_t_ma = []
        for k in range(5):
            t_k = target_ma[:, k]
            norm_t_ma.append((t_k - t_k.min()) / (t_k.max() - t_k.min() + 1e-9))

    n_stocks = prices_matrix.shape[0]
    n_windows = prices_matrix.shape[1] - L + 1
    w_p = 1.0 - vol_weight - ma_weight
    out = np.empty((n_stocks, n_windows), dtype=float)

    step = _chunk_size(n_windows, L)
    for s in range(0, n_stocks, step):
        e = min(s + step, n_stocks)

        dist_price = _norm_windows_dist(
            sliding_window_view(prices_matrix[s:e], window_shape=L, axis=1), norm_t, rw)

        dist_vol = 0.0
        if use_vol:
            vol_windows = sliding_window_view(volume_matrix[s:e], window_shape=L, axis=1)
            dist_vol = _norm_windows_dist(np.log1p(vol_windows), norm_vol_t, rw)

        dist_ma = 0.0
        if use_ma_ch:
            acc = None
            for k in range(5):
                d_k = _norm_windows_dist(
                    sliding_window_view(ma_dev_matrix[s:e, :, k], window_shape=L, axis=1),
                    norm_t_ma[k], rw)
                acc = d_k if acc is None else acc + d_k
            dist_ma = acc / 5.0

        dist = np.sqrt(w_p * dist_price ** 2
                       + vol_weight * (dist_vol ** 2 if use_vol else 0.0)
                       + ma_weight * (dist_ma ** 2 if use_ma_ch else 0.0))
        out[s:e] = np.clip((1 - dist / np.sqrt(L)) * 100, 0, 100)

    return out

def apply_nms_per_stock(stock_df, window_len, top_n=5):
    if len(stock_df) == 0: return stock_df
    sorted_df = stock_df.sort_values('similarity', ascending=False)
    keep_indices, forbidden_zones, gap = [], [], window_len // 2
    for idx, row in sorted_df.iterrows():
        pos = row['time_idx']
        if not any(p - gap <= pos <= p + gap for p in forbidden_zones):
            keep_indices.append(idx)
            forbidden_zones.append(pos)
        if len(keep_indices) >= top_n: break
    return sorted_df.loc[keep_indices]

def _rolling_mean_matrix(mat, n):
    if n > mat.shape[1]:
        return np.full(mat.shape, np.nan)
    cumsum = np.cumsum(mat, axis=1)
    result = np.full(mat.shape, np.nan)
    result[:, n-1] = cumsum[:, n-1] / n
    if mat.shape[1] > n:
        result[:, n:] = (cumsum[:, n:] - cumsum[:, :-n]) / n
    return result

def _build_ma_deviation_matrix(prices_matrix, periods=(5, 10, 20, 30, 60)):
    devs = []
    for n in periods:
        ma = _rolling_mean_matrix(prices_matrix, n)
        safe_ma = np.where(ma > 1e-9, ma, 1.0)
        dev = np.where(ma > 1e-9, (prices_matrix - safe_ma) / safe_ma, 0.0)
        devs.append(dev)
    return np.stack(devs, axis=2)   # (N, T, 5)

def calc_ma_dict(closes, periods=[5, 10, 20, 30, 60]):
    """在完整close序列上计算均线，返回 {ma5: [None,...,val,...], ma10: ...}"""
    closes = np.asarray(closes, dtype=float)
    result = {}
    for n in periods:
        arr = np.full(len(closes), np.nan)
        if len(closes) >= n:
            vals = np.convolve(closes, np.ones(n) / n, mode='valid')
            arr[n - 1:] = vals
        result[f'ma{n}'] = [None if np.isnan(x) else round(float(x), 3) for x in arr]
    return result

# ==========================================
# 2. 数据加载
# ==========================================
def load_local_market_data(parquet_path):
    print(f"[{datetime.datetime.now()}] 正在加载本地数据矩阵...")
    df = pd.read_parquet(parquet_path)
    df = df.ffill().fillna(0)

    market_matrix = df.values.T
    stock_list = df.columns.tolist()
    date_list = df.index.strftime('%Y-%m-%d').tolist()

    return market_matrix, stock_list, date_list

class DetailStore:
    """Detail 长表的紧凑只读视图，接口同 {code: DataFrame}（只支持 `in` 与 `[]`）。

    旧实现是 groupby 出几千个 DataFrame 常驻内存（美股 689MB、A 股通达信 448MB），
    而每次匹配只画 15 只。这里只存一块 float64 数组 + 日期数组 + 每只的行区间，
    取数时现造 DataFrame，取值与旧实现逐位相同（契约见 tests/test_detail_store.py）。
    """

    def __init__(self, df):
        cols = [c for c in ['open', 'close', 'high', 'low', 'volume', 'amount'] if c in df.columns]
        df = df.sort_values(['code', 'date'], kind='stable', ignore_index=True)
        codes = df['code'].to_numpy()
        # 旧实现按标的各自 ffill().fillna(0)，这里按组 ffill，不跨标的
        self._values = df[cols].groupby(codes, sort=False).ffill().fillna(0).to_numpy(dtype=float)
        self._dates = pd.to_datetime(df['date']).to_numpy()
        self._cols = cols
        starts = np.flatnonzero(np.r_[True, codes[1:] != codes[:-1]])
        ends = np.r_[starts[1:], len(codes)]
        self._rows = {codes[s]: (s, e) for s, e in zip(starts, ends)}

    def __contains__(self, code):
        return code in self._rows

    def __getitem__(self, code):
        s, e = self._rows[code]
        return pd.DataFrame(self._values[s:e], columns=self._cols,
                            index=pd.DatetimeIndex(self._dates[s:e], name='date'))


def load_ohlcv_detail(detail_path):
    print(f"[{datetime.datetime.now()}] 正在加载K线详情数据...")
    store = DetailStore(pd.read_parquet(detail_path))
    # pyarrow 内存池读完不还给系统：美股实测不释放常驻 +600MB，释放后 +186MB
    try:
        import pyarrow as pa
        pa.default_memory_pool().release_unused()
    except Exception:
        pass
    return store

def get_stock_name(target_code, names_path=None):
    if names_path and os.path.exists(names_path):
        with open(names_path, 'r', encoding='utf-8') as f:
            name_map = json.load(f)
        if target_code in name_map:
            return name_map[target_code]
    return ""


def load_ohlcv_from_slice(code, slices_dir, index_slices_dir=None):
    """从单只股票/指数切片读取完整 OHLCV，返回 (close_array, dates_list, ohlcv_dict)"""
    fp = os.path.join(slices_dir, f"{code}.parquet")
    if not os.path.exists(fp) and index_slices_dir:
        # 指数切片文件名含 sz/sh 前缀（如 sz980017.parquet），尝试匹配
        for candidate in (code, f"sz{code}", f"sh{code}"):
            fp = os.path.join(index_slices_dir, f"{candidate}.parquet")
            if os.path.exists(fp):
                break
        else:
            fp = ""
    if not fp or not os.path.exists(fp):
        return None, None, None
    df = pd.read_parquet(fp)
    col_rename = {}
    for cn, en in [('日期','date'),('开盘','open'),('收盘','close'),('最高','high'),
                    ('最低','low'),('成交量','volume'),('成交额','amount')]:
        if cn in df.columns:
            col_rename[cn] = en
    if 'date' in df.columns:
        col_rename['date'] = 'date'
    df = df.rename(columns=col_rename)
    if 'date' not in df.columns:
        return None, None, None
    df['date'] = pd.to_datetime(df['date'])
    df = df.dropna(subset=['date']).sort_values('date')
    closes = df['close'].ffill().values.astype(float)
    dates = df['date'].dt.strftime('%Y-%m-%d').tolist()
    ma_data = calc_ma_dict(closes)
    ohlcv = {}
    for i, (_, row) in enumerate(df.iterrows()):
        entry = {}
        for c in ['open','close','high','low','volume','amount']:
            entry[c] = float(row.get(c, 0)) if c in df.columns and pd.notna(row[c]) else 0
        for n in [5, 10, 20, 30, 60]:
            entry[f'ma{n}'] = ma_data[f'ma{n}'][i]
        ohlcv[df.iloc[i]['date'].strftime('%Y-%m-%d')] = entry
    return closes, dates, ohlcv


def resample_ohlcv_weekly(target_close, target_dates, target_ohlcv):
    """把日级目标序列（close/dates/ohlcv）正确聚合为周K：
    open=当周首日开盘, high=当周最高, low=当周最低, close=当周末日收盘,
    volume/amount=当周求和，日期标签取当周最后一个交易日（非自然周五）。
    返回 (new_close, new_dates, new_ohlcv)，new_ohlcv 含重算的 MA。
    """
    return _resample_ohlcv_period(target_close, target_dates, target_ohlcv, "W-FRI")


def resample_ohlcv_monthly(target_close, target_dates, target_ohlcv):
    """同 resample_ohlcv_weekly，按自然月聚合为月K，标签取当月最后一个交易日。"""
    return _resample_ohlcv_period(target_close, target_dates, target_ohlcv, "M")


def _resample_ohlcv_period(target_close, target_dates, target_ohlcv, period_freq):
    dates_dt = pd.to_datetime(target_dates)
    df = pd.DataFrame({
        'close': target_close,
        'open': [target_ohlcv.get(d, {}).get('open', 0) for d in target_dates],
        'high': [target_ohlcv.get(d, {}).get('high', 0) for d in target_dates],
        'low': [target_ohlcv.get(d, {}).get('low', 0) for d in target_dates],
        'volume': [target_ohlcv.get(d, {}).get('volume', 0) for d in target_dates],
        'amount': [target_ohlcv.get(d, {}).get('amount', 0) for d in target_dates],
    }, index=dates_dt)

    period = dates_dt.to_period(period_freq)
    grp = df.groupby(period)

    new_dates = []
    new_close, new_open, new_high, new_low, new_volume, new_amount = [], [], [], [], [], []
    for _, week_df in grp:
        last_date = week_df.index.max()
        new_dates.append(last_date.strftime('%Y-%m-%d'))
        new_open.append(float(week_df['open'].iloc[0]))
        new_high.append(float(week_df['high'].max()))
        new_low.append(float(week_df['low'].min()))
        new_close.append(float(week_df['close'].iloc[-1]))
        new_volume.append(float(week_df['volume'].sum()))
        new_amount.append(float(week_df['amount'].sum()))

    new_close_arr = np.array(new_close, dtype=float)
    ma_data = calc_ma_dict(new_close_arr)
    new_ohlcv = {}
    for i, d in enumerate(new_dates):
        entry = {
            'open': new_open[i], 'close': new_close[i],
            'high': new_high[i], 'low': new_low[i],
            'volume': new_volume[i], 'amount': new_amount[i],
        }
        for n in [5, 10, 20, 30, 60]:
            entry[f'ma{n}'] = ma_data[f'ma{n}'][i]
        new_ohlcv[d] = entry

    return new_close_arr, new_dates, new_ohlcv


def resample_ohlcv_ndays(target_close, target_dates, target_ohlcv, n=3):
    """按**同花顺口径**把日级目标序列聚合为「N 个交易日一根」的 K 线。

    规则（2026-08-13 用中际旭创 300308 的同花顺 3 日线导出实测反推，
    1110 根标签逐根命中，聚合值逐列吻合）：

    1. **按自然年重新起算** —— 每年从该标的**自己**在该年的第一个交易日开始数。
       锚点是标的自己的交易日，不是市场日历：300308 于 2012-04-10 上市，是市场当年
       第 62 个交易日；若按市场日历锚定首根应标 04-11，而同花顺标的是 04-12，
       即它自己的第 1~3 根。停牌股因此与别的标的错开，这是符合同花顺口径的。
    2. 年内每 N 个交易日聚成一根，**标签取组内最后一个交易日**。
    3. **每年最后一根吃余数**，可能只含 1~N-1 天；跨年不合并。
       （300308 十五年里有十年的年末根是残的，这是同花顺自己的口径，忠实复刻。）
    4. open=组内首日开盘, high=max, low=min, close=末日收盘, volume/amount=求和。

    返回 (close, dates, ohlcv, sizes)，`sizes[i]` 为第 i 根实际包含的交易日数。
    末根 `sizes[-1] < n` 表示它还没走完（今天不是该组的收官日），
    去留由调用方按「包含未完成K」开关决定 —— 见 drop_incomplete_last_ndays()。
    """
    if n < 2:
        raise ValueError(f"N 日线的 N 不能小于 2，当前值：{n}")
    if not target_dates:
        raise ValueError(f"数据为空，无法构成 {n} 日K")

    # 按年切段 + 段内每 n 个一组；年一换就强制起新组
    groups, cur_year = [], None
    for i, d in enumerate(target_dates):
        y = str(d)[:4]
        if y != cur_year or len(groups[-1]) == n:
            groups.append([])
            cur_year = y
        groups[-1].append(i)

    new_dates, sizes = [], []
    new_close, new_open, new_high, new_low, new_volume, new_amount = [], [], [], [], [], []
    for g in groups:
        grp = [target_dates[i] for i in g]
        bars = [target_ohlcv.get(d, {}) for d in grp]
        new_dates.append(grp[-1])
        sizes.append(len(g))
        new_open.append(float(bars[0].get('open', 0)))
        new_high.append(max(float(b.get('high', 0)) for b in bars))
        new_low.append(min(float(b.get('low', 0)) for b in bars))
        new_close.append(float(target_close[g[-1]]))
        new_volume.append(sum(float(b.get('volume', 0)) for b in bars))
        new_amount.append(sum(float(b.get('amount', 0)) for b in bars))

    new_close_arr = np.array(new_close, dtype=float)
    ma_data = calc_ma_dict(new_close_arr)
    new_ohlcv = {}
    for i, d in enumerate(new_dates):
        entry = {
            'open': new_open[i], 'close': new_close[i],
            'high': new_high[i], 'low': new_low[i],
            'volume': new_volume[i], 'amount': new_amount[i],
        }
        for m in [5, 10, 20, 30, 60]:
            entry[f'ma{m}'] = ma_data[f'ma{m}'][i]
        new_ohlcv[d] = entry

    return new_close_arr, new_dates, new_ohlcv, sizes


def drop_incomplete_last_ndays(target_close, target_dates, target_ohlcv, sizes, n=3):
    """若 N 日K 序列末根不足 n 个交易日（尚未走完），剔除之。
    返回 (close, dates, ohlcv, dropped_days)，dropped_days=0 表示末根本来就是完整的。

    只看末根：历史里每年末那根残根是同花顺的既定口径，照留不动。
    """
    if not sizes or sizes[-1] >= n or len(sizes) < 2:
        return target_close, target_dates, target_ohlcv, 0
    dropped = sizes[-1]
    kept_dates = list(target_dates[:-1])
    kept_ohlcv = {d: target_ohlcv[d] for d in kept_dates if d in target_ohlcv}
    return np.asarray(target_close)[:-1], kept_dates, kept_ohlcv, dropped


def drop_incomplete_last_week(target_close, target_dates, target_ohlcv, market, period_freq="W-FRI"):
    """若目标周K序列最后一根所属周尚未走完（本周最后一个交易时段未收盘），
    剔除最后一根。返回 (close, dates, ohlcv, dropped: bool)。
    market: 'A' -> XSHG 日历；'US' -> XNYS 日历。
    period_freq: "W-FRI"=周K；"M"=月K（判断本月是否走完，逻辑相同）。
    """
    if len(target_dates) == 0:
        return target_close, target_dates, target_ohlcv, False

    import exchange_calendars as ec
    cal_name = "XSHG" if market == "A" else "XNYS"
    cal = ec.get_calendar(cal_name)

    last_date = pd.Timestamp(target_dates[-1]).normalize()
    period = last_date.to_period(period_freq)
    week_end = period.end_time.normalize()  # 该周自然周五（或更早，若跨月/年边界仍是周五）

    # 该周最后一个交易日（可能因假期早于自然周五）
    week_start = period.start_time.normalize()
    week_sessions = cal.sessions_in_range(week_start, week_end)
    if len(week_sessions) == 0:
        # 当周无交易日（理论上不会发生），视为已完成，不剔除
        return target_close, target_dates, target_ohlcv, False
    last_session_of_week = week_sessions[-1]

    now_utc = pd.Timestamp.now(tz="UTC")
    if cal.is_session(last_session_of_week):
        session_close = cal.session_close(last_session_of_week)
        week_completed = now_utc >= session_close
    else:
        week_completed = True

    if week_completed:
        return target_close, target_dates, target_ohlcv, False

    # 未走完：剔除最后一根
    new_close = target_close[:-1]
    new_dates = target_dates[:-1]
    dropped_date = target_dates[-1]
    new_ohlcv = {d: v for d, v in target_ohlcv.items() if d != dropped_date}
    return new_close, new_dates, new_ohlcv, True

def trim_partial_last_bar(target_close, target_dates, target_ohlcv, frequency, market,
                          include_partial, nday_sizes=None):
    """聚合K末根未走完时的统一处理（/api/run 与日内匹配共用）。

    周/月（W、W2D、M、M2D）按交易所日历判断本期是否收盘；3日K（3D2D）看末组天数
    （需传 resample_ohlcv_ndays 返回的 sizes）。include_partial=False 剔除残根，
    True 保留并提示。返回 (close, dates, ohlcv, note)，末根完整或日线时 note=None。
    """
    if frequency in ("W", "W2D", "M", "M2D"):
        period_freq, unit = ("M", "月") if frequency in ("M", "M2D") else ("W-FRI", "周")
        c, d, o, incomplete = drop_incomplete_last_week(
            target_close, target_dates, target_ohlcv, market, period_freq=period_freq)
        if not incomplete:
            return target_close, target_dates, target_ohlcv, None
        if include_partial:
            return (target_close, target_dates, target_ohlcv,
                    f"已保留未完成的最新一根{unit}K（数据可能在本{unit}内继续变化）")
        return c, d, o, f"已剔除未完成的最新一根{unit}K"
    if frequency == "3D2D":
        if include_partial:
            note = None
            if nday_sizes and nday_sizes[-1] < 3:
                note = (f"已保留未完成的最新一根3日K"
                        f"（当前仅走完 {nday_sizes[-1]} 个交易日，之后还会变化）")
            return target_close, target_dates, target_ohlcv, note
        c, d, o, dropped_days = drop_incomplete_last_ndays(
            target_close, target_dates, target_ohlcv, nday_sizes, n=3)
        note = f"已剔除未完成的最新一根3日K（当时仅走完 {dropped_days} 个交易日）" if dropped_days else None
        return c, d, o, note
    return target_close, target_dates, target_ohlcv, None


def _aggregate_detail(cd, dates, period_freq):
    """把日线 detail 聚合成周期K，并以宽表日期作标签（宽表每个日期代表它所在的那一期）。
    返回与 `cd.loc[...]` 同形的 DataFrame（DatetimeIndex），无重叠时返回 None。"""
    labels = pd.to_datetime(dates)
    periods = labels.to_period(period_freq)
    sub = cd.loc[(cd.index >= periods[0].start_time) & (cd.index <= periods[-1].end_time)]
    if sub.empty:
        return None
    how = {'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last',
           'volume': 'sum', 'amount': 'sum'}
    agg = sub.groupby(sub.index.to_period(period_freq)).agg(
        {c: f for c, f in how.items() if c in sub.columns})
    label_of = dict(zip(periods, labels))
    agg = agg[agg.index.isin(periods)]
    agg.index = pd.DatetimeIndex([label_of[p] for p in agg.index])
    return agg if len(agg) else None

# ==========================================
# 3. 主流程引擎
# ==========================================
def run_pattern_search(parquet_path, detail_by_code, target_code, length_range=(9, 12), name_map=None,
                       target_close=None, target_dates=None, target_ohlcv_display=None,
                       slices_dir=None, index_slices_dir=None,
                       volume_matrix=None, use_volume=False, use_ma=False,
                       use_recency=False, recency_halflife_ratio=0.5,
                       forecast_top_n=0, bar_period=None):
    """bar_period: 宽表是按周期聚合的（"W-FRI" 周线 / "M" 月线宽表）时传入，候选的展示K线
    会从日线 detail 聚合成同周期的K；不传则按宽表日期直接取日线 bar（日线宽表的原有行为）。
    周线宽表若不传，展示的是"周五那一天的日K"而非周K（2026-09-24 前的旧行为）。"""
    # 参数验证
    min_len, max_len = length_range
    if min_len < 2:
        raise ValueError(f"最小形态长度不能小于2，当前值：{min_len}")
    if max_len > 150:
        raise ValueError(f"最大形态长度不能超过150（避免过拟合），当前值：{max_len}")
    if min_len > max_len:
        raise ValueError(f"最小长度({min_len})不能大于最大长度({max_len})")

    market_matrix, stock_list, date_list = load_local_market_data(parquet_path)

    # 数据长度验证
    if market_matrix.shape[1] < max_len:
        raise ValueError(f"市场数据不足：需要至少{max_len}个交易日，实际{market_matrix.shape[1]}个")

    if target_close is not None:
        target_series = np.asarray(target_close, dtype=float)
    else:
        if target_code not in stock_list:
            print(f"错误：目标代码 {target_code} 不在本地宽表中。")
            return [], None
        target_idx = stock_list.index(target_code)
        target_series = market_matrix[target_idx]

    # 权重
    use_vol_eff = use_volume and volume_matrix is not None and target_code in stock_list

    # 成交额目标序列 —— 按日期对齐取尾窗，而非按数组位置。
    # target_dates（切片）可能比宽表 date_list 新 N 天（单只前置更新只写切片不重建宽表），
    # 此时按位置切片会与价格序列错位，需要显式按日期在 date_list 中查位置。
    # 任何日期在宽表中缺失 → 响亮降级：本次禁用成交额加权。
    target_vol_series = None
    vol_align_degraded = False
    if use_vol_eff:
        full_vol_row = volume_matrix[stock_list.index(target_code)]
        if target_dates is not None and list(target_dates) != list(date_list[-len(target_dates):] if len(target_dates) <= len(date_list) else []):
            # 切片日期与宽表尾部不完全齐平（长度不同或内容不同）→ 按日期查位置
            date_pos = {d: i for i, d in enumerate(date_list)}
            missing = [d for d in target_dates if d not in date_pos]
            if missing:
                use_vol_eff = False
                vol_align_degraded = True
                print(f"[成交额加权] 目标日期在宽表中缺失 {len(missing)} 个（如 {missing[-1]}），"
                      f"本次禁用成交额加权（响亮降级）。")
            else:
                target_vol_series = np.array([full_vol_row[date_pos[d]] for d in target_dates], dtype=float)
        else:
            # 切片与宽表齐平（正常情况）：保留原有按位置取值行为，分数不变
            target_vol_series = full_vol_row

    vol_weight = 0.3 if use_vol_eff else 0.0
    ma_weight  = 0.2 if use_ma else 0.0
    if use_vol_eff and use_ma:
        vol_weight, ma_weight = 0.25, 0.15

    # MA偏离率矩阵（全量，按需计算）
    ma_dev_matrix = None
    target_ma_full = None
    if use_ma:
        ma_dev_matrix = _build_ma_deviation_matrix(market_matrix)
        t_dev_list = []
        for n in [5, 10, 20, 30, 60]:
            cs = np.cumsum(target_series)
            ma = np.full(len(target_series), np.nan)
            ma[n-1] = cs[n-1] / n
            if len(target_series) > n:
                ma[n:] = (cs[n:] - cs[:-n]) / n
            dev = np.where(ma > 1e-9, (target_series - ma) / ma, 0.0)
            t_dev_list.append(dev)
        target_ma_full = np.stack(t_dev_list, axis=1)   # (T_slice, 5)

    global_candidates = []

    for L in range(length_range[0], length_range[1] + 1):
        target_pattern = target_series[-L:]
        print(f"正在全市场比对形态，K线长度 L={L} ...")

        target_vol = target_vol_series[-L:] if target_vol_series is not None else None
        target_ma  = target_ma_full[-L:]    if target_ma_full is not None else None
        # 权重随 L 变（半衰期是窗口长度的比例），故逐个长度重算
        rec_w = _recency_weights(L, recency_halflife_ratio) if use_recency else None
        if rec_w is not None:
            print(f"  近因加权：半衰期={L * recency_halflife_ratio:.1f}日，"
                  f"末端/首端权重比={rec_w[-1] / rec_w[0]:.2f}，"
                  f"有效样本数={_effective_n(rec_w):.1f}/{L}")
        sim_matrix = vectorized_matching(
            market_matrix, target_pattern,
            volume_matrix=volume_matrix if use_vol_eff else None,
            target_volume=target_vol,
            ma_dev_matrix=ma_dev_matrix,
            target_ma=target_ma,
            vol_weight=vol_weight,
            ma_weight=ma_weight,
            recency_w=rec_w,
        )
        stock_idx, time_idx = np.where(sim_matrix >= 80)

        res_df = pd.DataFrame({
            'code': [stock_list[i] for i in stock_idx],
            'time_idx': time_idx,
            'similarity': sim_matrix[stock_idx, time_idx],
            'length': L
        })

        res_df = res_df[res_df['time_idx'] < (market_matrix.shape[1] - L - 2)]
        top_for_L = (res_df.groupby('code')[['time_idx', 'similarity', 'length']]
                      .apply(lambda x: apply_nms_per_stock(x, L))
                      .reset_index(level=0, drop=False))
        global_candidates.append(top_for_L)

    if not global_candidates:
        return [], None

    all_candidates = pd.concat(global_candidates).sort_values('similarity', ascending=False)
    seen_windows = set()
    dedup_rows = []
    cap = max(15, forecast_top_n)   # 展示仍取前 15；类比预测层需要更全候选集做统计
    for _, r in all_candidates.iterrows():
        key = (int(r['time_idx']), int(r['length']))
        if key not in seen_windows:
            seen_windows.add(key)
            dedup_rows.append(r)
        if len(dedup_rows) >= cap:
            break
    final_df = pd.DataFrame(dedup_rows[:15]) if dedup_rows else pd.DataFrame(columns=all_candidates.columns)
    # 类比预测层：暴露截断前的更全候选集（不影响上面展示的 15 条），供前向分布/显著性统计。
    # time_idx=窗口起始行位；与本宽表 date_list 行序一一对应。
    analog_candidates = [
        {'code': r['code'], 'time_idx': int(r['time_idx']),
         'length': int(r['length']), 'similarity': float(r['similarity'])}
        for r in dedup_rows
    ] if forecast_top_n > 0 else []

    # ----- 窗口参数 -----
    DISPLAY_LEFT = 70
    DISPLAY_RIGHT = 70
    MA_PRE_DAYS = 120

    # ----- 构建目标形态数据 -----
    target_L = length_range[1]
    if target_close is not None:
        target_end = len(target_close)
        ref_dates = target_dates if target_dates else date_list
    else:
        target_end = market_matrix.shape[1]
        ref_dates = date_list
    target_match_start = target_end - target_L

    t_disp_start = max(0, target_match_start - DISPLAY_LEFT)
    t_disp_end = min(len(ref_dates), target_end + DISPLAY_RIGHT)
    t_disp_dates = ref_dates[t_disp_start:t_disp_end]

    if target_ohlcv_display is None:
        t_fetch_start = max(0, t_disp_start - MA_PRE_DAYS)
        t_fetch_dates = date_list[t_fetch_start:t_disp_end]
        target_ohlcv_display = {}
        target_ohlcv_full = None
        if target_code in detail_by_code:
            cd = detail_by_code[target_code]
            rng = pd.to_datetime(t_fetch_dates)
            ov = cd.index.intersection(rng)
            if len(ov) > 0:
                target_ohlcv_full = cd.loc[ov]
        if target_ohlcv_full is not None:
            ma_data = calc_ma_dict(target_ohlcv_full['close'].values)
            trim_s = t_disp_start - t_fetch_start
            trim_e = trim_s + len(t_disp_dates)
            for idx_in_full, (dt, row) in enumerate(target_ohlcv_full.iloc[trim_s:trim_e].iterrows()):
                entry = {c: float(row[c]) for c in ['open', 'close', 'high', 'low', 'volume', 'amount'] if c in row}
                for n in [5, 10, 20, 30, 60]:
                    entry[f'ma{n}'] = ma_data[f'ma{n}'][trim_s + idx_in_full]
                target_ohlcv_display[dt.strftime('%Y-%m-%d')] = entry

    target_info = {
        'code': target_code,
        'similarity': 100.0,
        'length': target_L,
        'date_range': f"{ref_dates[target_match_start]} ~ {ref_dates[target_end - 1]}",
        'start_date': ref_dates[target_match_start],
        'highlight_start': ref_dates[target_match_start],
        'highlight_end': ref_dates[target_end - 1],
        'dates': t_disp_dates,
        'ohlcv': target_ohlcv_display,
        'vol_weight_degraded': vol_align_degraded,
        'analog_candidates': analog_candidates,
    }

    # ----- 构建匹配结果数据 -----
    report_data = []
    for _, row in final_df.iterrows():
        c_code = row['code']
        s_idx, l_val = int(row['time_idx']), int(row['length'])

        m_disp_start = max(0, s_idx - DISPLAY_LEFT)
        m_disp_end = min(len(date_list), s_idx + l_val + DISPLAY_RIGHT)
        m_fetch_start = max(0, m_disp_start - MA_PRE_DAYS)

        m_disp_dates = date_list[m_disp_start:m_disp_end]
        m_fetch_dates = date_list[m_fetch_start:m_disp_end]

        match_ohlcv_full = None
        if c_code in detail_by_code:
            cd = detail_by_code[c_code]
            if bar_period:
                match_ohlcv_full = _aggregate_detail(cd, m_fetch_dates, bar_period)
            else:
                rng = pd.to_datetime(m_fetch_dates)
                ov = cd.index.intersection(rng)
                if len(ov) > 0:
                    match_ohlcv_full = cd.loc[ov]

        # 如果宽表中没有数据，尝试从slice文件加载
        if match_ohlcv_full is None and slices_dir:
            _, _, slice_ohlcv = load_ohlcv_from_slice(c_code, slices_dir, index_slices_dir)
            if slice_ohlcv:
                # 从slice_ohlcv字典中提取需要的日期范围
                match_ohlcv_display = {d: slice_ohlcv[d] for d in m_disp_dates if d in slice_ohlcv}
            else:
                match_ohlcv_display = {}
        else:
            match_ohlcv_display = {}
            if match_ohlcv_full is not None:
                ma_data = calc_ma_dict(match_ohlcv_full['close'].values)
                m_disp_dates_set = set(m_disp_dates)
                for i, (dt, row_data) in enumerate(match_ohlcv_full.iterrows()):
                    date_str = dt.strftime('%Y-%m-%d')
                    if date_str not in m_disp_dates_set:
                        continue
                    entry = {c: float(row_data[c]) for c in ['open', 'close', 'high', 'low', 'volume', 'amount'] if c in row_data}
                    for n in [5, 10, 20, 30, 60]:
                        entry[f'ma{n}'] = ma_data[f'ma{n}'][i]
                    match_ohlcv_display[date_str] = entry

        report_data.append({
            'code': c_code,
            'name': name_map.get(c_code, '') if name_map else '',
            'similarity': float(row['similarity']),
            'length': l_val,
            'date_range': f"{date_list[s_idx]} ~ {date_list[s_idx + l_val - 1]}",
            'start_date': date_list[s_idx],
            'highlight_start': date_list[s_idx],
            'highlight_end': date_list[s_idx + l_val - 1],
            'dates': m_disp_dates,
            'ohlcv': match_ohlcv_display
        })

    return report_data, target_info

# ==========================================
# 4. HTML 报告生成
# ==========================================
class NpEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, (np.integer,)): return int(obj)
        if isinstance(obj, (np.floating,)): return float(obj)
        if isinstance(obj, np.ndarray): return obj.tolist()
        return super().default(obj)

def _mode_badge_html(mode_label):
    if not mode_label:
        return ""
    colors = {
        "纯价格匹配":         ("#475569", "#94a3b8"),
        "成交额加权":          ("#1e3a5f", "#60a5fa"),
        "均线偏离率加权":      ("#3b1f5e", "#c084fc"),
        "成交额 + 均线偏离率加权": ("#14532d", "#4ade80"),
    }
    bg, fg = colors.get(mode_label, ("#333", "#ccc"))
    return f'<span class="mode-badge" style="background:{bg};color:{fg};">{mode_label}</span>'

# 频率 badge 独立于 mode badge：mode badge 的配色是按整串精确查表的，
# 把频率拼进 mode_label 会让所有 badge 掉进灰色兜底。
_FREQ_BADGE_TEXT = {"D": "日线", "W": "周线", "W2D": "周K→日K", "3D2D": "3日K→日K",
                    "M": "月线", "M2D": "月K→日K"}

def _freq_badge_html(frequency):
    text = _FREQ_BADGE_TEXT.get(frequency)
    if not text:
        return ""
    return f'<span class="mode-badge freq-badge">{text}</span>'

# 报告文件名的频率后缀。Sonetto 报告管理器用
# /^(\d{8})_([^_]+)_(.+)\.html$/ 解析文件名，第 3 组 (.+) 贪婪、吃得下下划线，
# 因此追加 "_周线" 不会让管理器认不出报告（只是名称列多一段后缀）。
# 日线刻意不加后缀 —— 保持历史报告的文件名逐字不变。
# W2D（周K→日K）与 W 共用 "周线"：文件名只区分"看的是哪种K线"，
# 池子用日线还是周线属于方法细节，由报告内的 mode badge 承载。
# 3D2D（3日K→日K）同理只标"3日线"。
_FREQ_FILENAME_SUFFIX = {"W": "周线", "W2D": "周线", "3D2D": "3日线", "M": "月线", "M2D": "月线"}


def build_report_filename(today_str, target_code, target_name, frequency=None):
    """报告文件名。必须始终匹配 Sonetto 的 /^(\\d{8})_([^_]+)_(.+)\\.html$/ ——
    即第 2 段（代码）不得含下划线，后缀只能加在第 3 段里。"""
    suffix = _FREQ_FILENAME_SUFFIX.get(frequency)
    if suffix:
        return f"{today_str}_{target_code}_{target_name}_{suffix}.html"
    return f"{today_str}_{target_code}_{target_name}.html"


def generate_html_report(matches, target_info, target_code, target_name, output_dir=None, mode_label=None, forecast=None, frequency=None):
    if output_dir is None:
        output_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "报告")
    os.makedirs(output_dir, exist_ok=True)

    today_str = datetime.date.today().strftime("%Y%m%d")
    file_name = build_report_filename(today_str, target_code, target_name, frequency)
    file_path = os.path.join(output_dir, file_name)

    # K 线值只保留 4 位小数（显示用，价格/均线/量都用不到更多位），JSON 用紧凑分隔符：
    # 报告数据体积约 -22%。预测层的 p 值等统计量不在此列，保持原精度。
    def _round_bars(ohlcv):
        return {d: {k: (None if v is None else round(float(v), 4)) for k, v in bar.items()}
                for d, bar in ohlcv.items()}
    target_out = dict(target_info, ohlcv=_round_bars(target_info.get('ohlcv', {})))
    matches_out = [dict(m, ohlcv=_round_bars(m.get('ohlcv', {}))) for m in matches]
    data_json = json.dumps({
        'target': target_out,
        'matches': matches_out,
        'forecast': forecast
    }, ensure_ascii=False, cls=NpEncoder, separators=(',', ':'))

    # ECharts 离线内嵌：客户机器若无 CDN 网络访问时仍能渲染 K 线。
    # 找 INSTALL_DIR/static/lib/echarts.min.js（dev=项目根；封装=python-backend/）
    _echarts_js = ""
    try:
        import config as _cfg_for_echarts
        _ec_path = os.path.join(_cfg_for_echarts.INSTALL_DIR, "static", "lib", "echarts.min.js")
        if os.path.exists(_ec_path):
            with open(_ec_path, "r", encoding="utf-8") as _f:
                _echarts_js = _f.read()
    except Exception:
        pass
    _echarts_script = (
        f"<script>{_echarts_js}</script>"
        if _echarts_js
        else '<script src="https://cdn.jsdelivr.net/npm/echarts@5.4.3/dist/echarts.min.js"></script>'
    )

    # jszip 离线内嵌：客户机器若无 CDN 网络访问时仍能导出 K 线 .zip。
    # 找 INSTALL_DIR/static/lib/jszip.min.js（dev=项目根；封装=python-backend/）
    _jszip_js = ""
    try:
        import config as _cfg_for_jszip
        _jszip_path = os.path.join(_cfg_for_jszip.INSTALL_DIR, "static", "lib", "jszip.min.js")
        if os.path.exists(_jszip_path):
            with open(_jszip_path, "r", encoding="utf-8") as _f:
                _jszip_js = _f.read()
    except Exception:
        pass
    _jszip_script = (
        f"<script>{_jszip_js}</script>"
        if _jszip_js
        else '<script src="https://cdn.jsdelivr.net/npm/jszip@3.10.1/dist/jszip.min.js" async></script>'
    )

    # ---- 类比预测面板（Phase 1）：纯字符串注入，避免与报告 f-string 的花括号转义冲突。----
    # 涨=红/跌=蓝（CLAUDE.md §9 禁纯绿）。forecast 为 None 时脚本自隐藏，产物零变化。
    forecast_css = """
.fc-wrap { margin: 0 28px 24px; background:#0a0a0a; border:1px solid #333; border-radius:10px; padding:16px 18px; }
.fc-head { font-size:15px; font-weight:700; color:#fff; display:flex; align-items:center; gap:10px; flex-wrap:wrap; }
.fc-head .fc-bar { width:4px; height:18px; border-radius:2px; background:#eab308; }
.fc-sub { font-size:12px; font-weight:400; color:#94a3b8; margin-left:6px; }
.fc-tabs { display:flex; gap:8px; margin:14px 0; }
.fc-tab { padding:5px 14px; background:#111; border:1px solid #333; border-radius:6px; color:#cbd5e1; font-size:13px; cursor:pointer; }
.fc-tab:hover { border-color:#3b82f6; }
.fc-tab.active { border-color:#eab308; color:#fff; background:#1a1a1a; }
.fc-tiles { display:grid; grid-template-columns:repeat(4,1fr); gap:10px; }
.fc-tile { background:#111; border:1px solid #2a2a2a; border-radius:8px; padding:10px 12px; text-align:center; }
.fc-tv { font-size:20px; font-weight:700; color:#e2e8f0; font-family:'Times New Roman',serif; }
.fc-tl { font-size:11px; color:#94a3b8; margin-top:3px; }
.fc-warn { margin-top:12px; padding:8px 12px; border:1px solid #FF3232; border-radius:6px; color:#FF3232; font-size:12px; }
.fc-sec { font-size:12px; color:#94a3b8; margin:16px 0 8px; font-weight:600; }
.fc-fan { width:100%; height:140px; display:block; background:#080808; border-radius:6px; }
.fc-siglabel { font-size:13px; color:#cbd5e1; margin-bottom:8px; }
.fc-badge { display:inline-block; margin-left:8px; padding:2px 8px; border:1px solid; border-radius:4px; font-size:12px; font-weight:600; }
.fc-badge.fc-ns { color:#94a3b8; border-color:#444; }
.fc-track { position:relative; height:14px; background:#111; border:1px solid #2a2a2a; border-radius:7px; }
.fc-band { position:absolute; top:0; bottom:0; background:rgba(148,163,184,0.30); }
.fc-mk { position:absolute; top:-3px; width:3px; height:20px; border-radius:1px; }
.fc-zero { position:absolute; top:-2px; bottom:-2px; width:1px; background:#666; }
.fc-tk-cap { display:flex; justify-content:space-between; font-size:11px; color:#94a3b8; margin-top:6px; }
.fc-bandline { font-size:13px; color:#e2e8f0; margin-top:10px; font-weight:600; }
.fc-caveat { font-size:11px; color:#64748b; margin-top:4px; line-height:1.5; }
.fc-era { font-size:11px; color:#64748b; margin-top:14px; }
.fc-notes { font-size:11px; color:#64748b; margin-top:6px; line-height:1.6; }
.fc-note { font-size:12px; color:#94a3b8; }
"""

    forecast_block = """
<div class="fc-wrap" id="forecast-container"></div>
<script>
(function(){
  var F = (typeof DATA !== 'undefined') ? DATA.forecast : null;
  var box = document.getElementById('forecast-container');
  if(!F || !box || !F.horizons || !F.horizons.length){ if(box) box.style.display='none'; return; }
  var UP='#FF3232', DOWN='#54FCFC';
  function pct(v){ if(v===null||v===undefined||isNaN(v)) return '—'; return (v>=0?'+':'')+Number(v).toFixed(2)+'%'; }
  function col(v){ return v>=0?UP:DOWN; }

  var tabs = F.horizons.map(function(h,i){
    return '<button class="fc-tab'+(i===0?' active':'')+'" data-h="'+h+'">'+h+(F.unit||'日')+'</button>';
  }).join('');
  box.innerHTML =
    '<div class="fc-head"><span class="fc-bar"></span>前向预测 · 显著性校准'
    + '<span class="fc-sub">基于 '+F.analogCount+' 个类比窗口</span></div>'
    + '<div class="fc-tabs">'+tabs+'</div><div class="fc-body" id="fc-body"></div>';

  function conePoly(lo, hi, n, X, Y, fill){
    if(!(lo.length===n && hi.length===n)) return '';
    var top=[], bot=[];
    for(var i=0;i<n;i++){ if(hi[i]!==null) top.push(X(i)+','+Y(hi[i])); }
    for(var j=n-1;j>=0;j--){ if(lo[j]!==null) bot.push(X(j)+','+Y(lo[j])); }
    if(!(top.length&&bot.length)) return '';
    return '<polygon points="'+top.concat(bot).join(' ')+'" fill="'+fill+'"/>';
  }
  function fan(fwd){
    var mean=fwd.meanPath||[], lo=fwd.q25Path||[], hi=fwd.q75Path||[];
    var blo=fwd.bandLoPath||[], bhi=fwd.bandHiPath||[];
    var n=mean.length; if(!n) return '';
    var all=[].concat(mean,lo,hi,blo,bhi,[0]).filter(function(v){return v!==null && !isNaN(v);});
    var mn=Math.min.apply(null,all), mx=Math.max.apply(null,all); if(mn===mx){mn-=1;mx+=1;}
    var pad=(mx-mn)*0.12; mn-=pad; mx+=pad;
    var W=560,H=140,PADL=6,PADR=6,PADT=10,PADB=10;
    function X(i){ return PADL + (W-PADL-PADR)*(n<=1?0:i/(n-1)); }
    function Y(v){ return PADT + (H-PADT-PADB)*(1-(v-mn)/(mx-mn)); }
    var cone=conePoly(blo, bhi, n, X, Y, 'rgba(148,163,184,0.10)');   // conformal 校准锥（宽、浅）
    var band=conePoly(lo, hi, n, X, Y, 'rgba(148,163,184,0.24)');     // q25-q75（窄、深）
    var pts=[];
    for(var k=0;k<n;k++){ if(mean[k]!==null) pts.push(X(k)+','+Y(mean[k])); }
    var endv = (mean[n-1]===null)?0:mean[n-1];
    var line='<polyline points="'+pts.join(' ')+'" fill="none" stroke="'+col(endv)+'" stroke-width="1.6"/>';
    var zero=(mn<=0&&mx>=0)?'<line x1="'+PADL+'" y1="'+Y(0)+'" x2="'+(W-PADR)+'" y2="'+Y(0)+'" stroke="#333" stroke-dasharray="3,3"/>':'';
    return '<svg class="fc-fan" viewBox="0 0 '+W+' '+H+'" preserveAspectRatio="none">'+zero+cone+band+line+'</svg>';
  }

  function sig(base, medianv){
    if(!base) return '<div class="fc-note">样本不足，未做零模型检验。</div>';
    var lo=base.nullMedian_q05, hi=base.nullMedian_q95, p=base.p_two, strong=p<0.05;
    var mn=Math.min(lo,hi,medianv,0), mx=Math.max(lo,hi,medianv,0); if(mn===mx){mn-=1;mx+=1;}
    var pad=(mx-mn)*0.15; mn-=pad; mx+=pad;
    function X(v){ return (v-mn)/(mx-mn)*100; }
    var zero=(mn<=0&&mx>=0)?'<div class="fc-zero" style="left:'+X(0)+'%"></div>':'';
    var bandel='<div class="fc-band" style="left:'+X(lo)+'%;width:'+(X(hi)-X(lo))+'%"></div>';
    var mk='<div class="fc-mk" style="left:'+X(medianv)+'%;background:'+col(medianv)+'"></div>';
    var badge = strong
      ? '<span class="fc-badge" style="color:'+col(medianv)+';border-color:'+col(medianv)+'">显著 p='+p.toFixed(3)+'</span>'
      : '<span class="fc-badge fc-ns">不显著 p='+p.toFixed(3)+'</span>';
    return '<div class="fc-siglabel">对照全池随机日'+badge+'</div>'
      + '<div class="fc-track">'+zero+bandel+mk+'</div>'
      + '<div class="fc-tk-cap"><span>随机中位区间 ['+pct(lo)+', '+pct(hi)+']</span><span>本形态中位 '+pct(medianv)+'</span></div>';
  }

  function render(h){
    var fwd=F.forward[h], base=F.baseline[h], dv=F.divergence[h], used=(F.usableCount||{})[h];
    var el=document.getElementById('fc-body');
    if(!fwd){ el.innerHTML='<div class="fc-note">该视野无足够前向数据。</div>'; return; }
    var tiles='<div class="fc-tiles">'
      + '<div class="fc-tile"><div class="fc-tv" style="color:'+col(fwd.median)+'">'+pct(fwd.median)+'</div><div class="fc-tl">中位收益</div></div>'
      + '<div class="fc-tile"><div class="fc-tv">'+(fwd.winRate*100).toFixed(0)+'%</div><div class="fc-tl">胜率</div></div>'
      + '<div class="fc-tile"><div class="fc-tv">'+used+'</div><div class="fc-tl">有效样本</div></div>'
      + '<div class="fc-tile"><div class="fc-tv">'+(dv?(dv.agreement*100).toFixed(0)+'%':'—')+'</div><div class="fc-tl">走向一致性</div></div>'
      + '</div>';
    var warn = (dv && dv.weak) ? '<div class="fc-warn">⚠ 类比样本后续走向矛盾，预测力弱，勿据单一路径下注。</div>' : '';
    var era = F.analogEraSpread ? '<div class="fc-era">类比区间来自 '+F.analogEraSpread.earliest+' ~ '+F.analogEraSpread.latest+'</div>' : '';
    var notes = (F.notes&&F.notes.length) ? '<div class="fc-notes">'+F.notes.map(function(x){return '· '+x;}).join('<br>')+'</div>' : '';
    var cov = Math.round((F.coverage||0.8)*100);
    var bandTxt = fwd.band
      ? cov+'% 校准区间（'+h+(F.unit||'日')+'）：<b style="color:'+col(fwd.band.lo)+'">'+pct(fwd.band.lo)+'</b> ~ <b style="color:'+col(fwd.band.hi)+'">'+pct(fwd.band.hi)+'</b>'
      : '样本不足，无校准区间';
    var caveat = '<div class="fc-caveat">※ 区间由历史类比算出，市场风格切换时会失效，仅供参考。</div>';
    el.innerHTML = tiles + warn
      + '<div class="fc-sec">前向路径 · '+cov+'% 校准锥（浅）+ 中间 50%（深）+ 中位线</div>' + fan(fwd)
      + '<div class="fc-bandline">'+bandTxt+'</div>' + caveat
      + '<div class="fc-sec">显著性</div>' + sig(base, fwd.median)
      + era + notes;
  }

  box.querySelectorAll('.fc-tab').forEach(function(b){
    b.addEventListener('click', function(){
      box.querySelectorAll('.fc-tab').forEach(function(x){ x.classList.remove('active'); });
      b.classList.add('active'); render(b.getAttribute('data-h'));
    });
  });
  render(String(F.horizons[0]));
})();
</script>
"""

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>形态匹配报告 - {target_code} {target_name}</title>
    {_echarts_script}
    <!-- jszip 用于导出 K 线 .zip（可选功能） -->
    {_jszip_script}
<style>
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
body {{ background: #000; color: #e2e8f0; font-family: 'Segoe UI','Microsoft YaHei',sans-serif; }}
::-webkit-scrollbar {{ width: 8px; height: 8px; }}
::-webkit-scrollbar-track {{ background: #111; }}
::-webkit-scrollbar-thumb {{ background: #333; border-radius: 4px; }}
.header {{ display: flex; justify-content: space-between; align-items: center; padding: 20px 28px; background: #111; border-bottom: 2px solid #3b82f6; }}
.header h1 {{ font-size: 22px; font-weight: 700; color: #3b82f6; }}
.header .meta {{ font-size: 13px; color: #94a3b8; }}
.mode-badge {{ display: inline-block; margin-top: 6px; padding: 3px 10px; border-radius: 4px; font-size: 12px; font-weight: 600; letter-spacing: 0.5px; }}
.freq-badge {{ background: #1c1917; color: #fafafa; border: 1px solid #44403c; margin-right: 6px; }}
.header .actions {{ display: flex; gap: 10px; }}
.btn {{ display: flex; align-items: center; gap: 6px; padding: 8px 16px; background: #1a1a1a; border: 1px solid #333; border-radius: 6px; color: #cbd5e1; font-size: 13px; cursor: pointer; transition: all 0.2s; }}
.btn:hover {{ border-color: #3b82f6; color: #fff; }}
.btn-green:hover {{ border-color: #22c55e; color: #22c55e; }}
.btn-yellow:hover {{ border-color: #eab308; color: #eab308; }}
.section-title {{ font-size: 16px; font-weight: 700; color: #fff; margin-bottom: 12px; display: flex; align-items: center; gap: 10px; }}
.section-title .bar {{ width: 4px; height: 20px; border-radius: 2px; }}
.main-container {{ display: flex; gap: 16px; padding: 20px 28px; height: calc(100vh - 260px); min-height: 600px; }}
.target-panel {{ flex: 0 0 33.33%; display: flex; flex-direction: column; }}
.match-panel {{ flex: 0 0 66.67%; display: flex; flex-direction: column; }}
.chart-wrapper {{ flex: 1; min-height: 0; }}
.card {{ background: #111; border: 1px solid #333; border-radius: 10px; padding: 12px; transition: border-color 0.3s; display: flex; flex-direction: column; height: 100%; }}
.card:hover {{ border-color: #555; }}
.card-header {{ display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 8px; padding: 0 4px; }}
.card-code {{ font-size: 16px; font-weight: 600; color: #fff; }}
.card-meta {{ font-size: 13px; color: #94a3b8; margin-top: 2px; }}
.card-score {{ font-size: 20px; font-weight: 700; color: #00ffcc; font-family: 'Times New Roman',serif; }}
.chart-container {{ width: 100%; height: 100%; }}
.tags-container {{ padding: 16px 28px; background: #0a0a0a; border-top: 1px solid #333; max-height: 200px; overflow-y: auto; }}
.tags-title {{ font-size: 14px; color: #94a3b8; margin-bottom: 12px; font-weight: 600; }}
.tags-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 8px; }}
.match-tag {{ background: #111; border: 1px solid #333; border-radius: 6px; padding: 8px 12px; cursor: pointer; transition: all 0.2s; display: flex; justify-content: space-between; align-items: center; }}
.match-tag:hover {{ border-color: #3b82f6; background: #1a1a1a; }}
.match-tag.active {{ border-color: #22c55e; background: #1a2e1a; }}
.match-tag-info {{ flex: 1; }}
.match-tag-code {{ font-size: 13px; font-weight: 600; color: #fff; margin-bottom: 2px; }}
.match-tag-meta {{ font-size: 11px; color: #94a3b8; }}
.match-tag-score {{ font-size: 16px; font-weight: 700; color: #00ffcc; font-family: 'Times New Roman',serif; margin-left: 8px; }}
.empty {{ text-align: center; padding: 80px 20px; color: #475569; border: 2px dashed #222; border-radius: 12px; margin: 20px 28px; }}
@media (max-width: 1024px) {{ .main-container {{ flex-direction: column; height: auto; }} .target-panel, .match-panel {{ flex: 1 1 auto; min-height: 400px; }} }}
@media (max-width: 540px) {{ .header {{ flex-direction: column; gap: 12px; align-items: stretch; }} }}
{forecast_css}
</style>
</head>
<body>

<div class="header">
    <div>
        <h1>形态复盘引擎</h1>
        <div class="meta">Target: {target_code} {target_name} | Generated: {datetime.date.today()}</div>
        {_freq_badge_html(frequency)}{_mode_badge_html(mode_label)}
    </div>
    <div class="actions">
        <button class="btn btn-green" onclick="exportAllImagesAsZip()" id="zipBtn">📷 存图(ZIP)</button>
        <button class="btn btn-yellow" onclick="saveAsSelfContainedHtml()">💾 存档网页</button>
    </div>
</div>

<div class="main-container">
    <div class="target-panel">
        <div class="section-title">
            <span class="bar" style="background:#3b82f6;"></span>
            目标形态
        </div>
        <div class="card" style="border-color:#3b82f6;">
            <div class="card-header">
                <div>
                    <div class="card-code">{target_code} {target_name}</div>
                    <div class="card-meta">Period: {target_info.get('date_range', '')}</div>
                </div>
                <div class="card-score">100.00%</div>
            </div>
            <div class="chart-wrapper">
                <div class="chart-container" id="chart-target"></div>
            </div>
        </div>
    </div>

    <div class="match-panel">
        <div class="section-title">
            <span class="bar" style="background:#22c55e;"></span>
            匹配结果 <span id="current-match-indicator" style="color:#94a3b8;font-size:13px;margin-left:8px;">(1/{len(matches)})</span>
        </div>
        <div class="card" id="current-match-card">
            <div class="card-header" id="current-match-header">
            </div>
            <div class="chart-wrapper">
                <div class="chart-container" id="chart-current-match"></div>
            </div>
        </div>
    </div>
</div>

<div class="tags-container">
    <div class="tags-title">匹配结果列表</div>
    <div class="tags-grid" id="tags-grid"></div>
</div>

<div id="empty-state" class="empty" style="display:none;">
    <p style="font-size:18px;">暂无匹配结果</p>
    <p style="font-size:13px;margin-top:6px;">尝试调整参数或扩大数据库</p>
</div>

<script>
const DATA = {data_json};
const chartInstances = {{}};

// ---- 构建 K 线图配置 ----
function buildKLineOption(dataPoints, highlightStart, highlightEnd, title, score, startDate, zoomStart) {{
    if (zoomStart === undefined) zoomStart = 0;
    const dates = dataPoints.map(d => d.date);
    const kData = dataPoints.map(d => [d.open, d.close, d.low, d.high]);

    // 检测成交量是否有效：非零天数 < 10% 时切换为成交额（指数数据质量问题）
    const nonZeroVolCount = dataPoints.filter(d => (d.volume || 0) > 0).length;
    const useAmount = nonZeroVolCount < dataPoints.length * 0.1;
    const volumeLabel = useAmount ? '成交额' : '成交量';

    const rawVolValues = dataPoints.map(d => useAmount ? (d.amount || 0) : (d.volume || 0));
    const nonZeroVols = rawVolValues.filter(v => v > 0).sort((a, b) => a - b);
    const volCap = nonZeroVols.length > 0 ? nonZeroVols[Math.floor(nonZeroVols.length / 2)] * 50 : Infinity;

    const volData = dataPoints.map((d, i) => ({{
        value: Math.min(rawVolValues[i], volCap),
        itemStyle: {{ color: d.open > d.close ? '#54FCFC' : '#FF3232' }}
    }}));

    const ma5 = dataPoints.map(d => d.ma5);
    const ma10 = dataPoints.map(d => d.ma10);
    const ma20 = dataPoints.map(d => d.ma20);
    const ma30 = dataPoints.map(d => d.ma30);
    const ma60 = dataPoints.map(d => d.ma60);

    // 高亮区域
    let markAreaData = [];
    if (highlightStart && highlightEnd) {{
        markAreaData = [[
            {{ xAxis: highlightStart, itemStyle: {{ color: 'rgba(250, 204, 21, 0.12)' }} }},
            {{ xAxis: highlightEnd }}
        ]];
    }}

    const commonAxis = {{
        type: 'category', data: dates, scale: true, boundaryGap: true,
        axisLine: {{ lineStyle: {{ color: '#333' }} }}
    }};

    return {{
        backgroundColor: '#080808',
        animation: false,
        axisPointer: {{ link: {{ xAxisIndex: 'all' }}, label: {{ backgroundColor: '#777' }} }},
        grid: [
            {{ left: '10%', right: '8%', top: '18%', height: '55%' }},
            {{ left: '10%', right: '8%', top: '74%', height: '14%' }},
            {{ left: '10%', right: '8%', top: '18%', height: '70%', show: false }}
        ],
        title: {{
            show: true,
            text: title,
            subtext: startDate ? `Start: ${{startDate}}` : '',
            left: 'center', top: 4,
            textStyle: {{ color: '#e2e8f0', fontSize: 13, fontWeight: 'bold' }},
            subtextStyle: {{ color: '#94a3b8', fontSize: 11 }}
        }},
        tooltip: {{
            trigger: 'axis', axisPointer: {{ type: 'cross' }},
            backgroundColor: 'rgba(20,20,20,0.85)', borderColor: '#333',
            textStyle: {{ color: '#eee', fontSize: 11 }},
            position: function(pos, params, dom, rect, size) {{
                return {{ top: 35, right: pos[0] < size.viewSize[0] / 2 ? 10 : undefined, left: pos[0] >= size.viewSize[0] / 2 ? 10 : undefined }};
            }},
            formatter: function(params) {{
                const k = params.find(p => p.seriesName === 'K线');
                if (!k) return '';
                const d = k.name;
                const o = k.data[1], c = k.data[2], l = k.data[3], h = k.data[4];
                const clr = c > o ? '#FF3232' : '#54FCFC';
                const m5 = params.find(p => p.seriesName === 'MA5');
                const m10 = params.find(p => p.seriesName === 'MA10');
                const m20 = params.find(p => p.seriesName === 'MA20');
                const m30 = params.find(p => p.seriesName === 'MA30');
                const m60 = params.find(p => p.seriesName === 'MA60');
                let ma = '';
                if (m5 && m5.value) ma += `<span style="color:#fff">MA5: ${{m5.value.toFixed(2)}}</span> `;
                if (m10 && m10.value) ma += `<span style="color:#D4D40B">MA10: ${{m10.value.toFixed(2)}}</span><br>`;
                if (m20 && m20.value) ma += `<span style="color:#FF80FF">MA20: ${{m20.value.toFixed(2)}}</span> `;
                if (m30 && m30.value) ma += `<span style="color:#00E600">MA30: ${{m30.value.toFixed(2)}}</span><br>`;
                if (m60 && m60.value) ma += `<span style="color:#54FCFC">MA60: ${{m60.value.toFixed(2)}}</span>`;
                return `<div style="font-weight:700;color:#aaa;font-size:11px">${{d}}</div>
                    <div style="font-size:11px;margin:4px 0">O:<span style="color:${{clr}}">${{o.toFixed(2)}}</span> C:<span style="color:${{clr}}">${{c.toFixed(2)}}</span><br>L:<span style="color:#ddd">${{l.toFixed(2)}}</span> H:<span style="color:#ddd">${{h.toFixed(2)}}</span></div>
                    <div style="font-size:10px;line-height:1.3">${{ma}}</div>`;
            }}
        }},
        xAxis: [
            {{ ...commonAxis, gridIndex: 0, axisLabel: {{ show: false }} }},
            {{ ...commonAxis, gridIndex: 1, axisLine: {{ show: false }}, axisTick: {{ show: false }}, axisLabel: {{ show: false }} }},
            {{ ...commonAxis, gridIndex: 2, show: false }}
        ],
        yAxis: [
            {{ scale: true, gridIndex: 0, splitLine: {{ lineStyle: {{ color: '#333', type: 'dashed', opacity: 0.5 }} }}, axisLabel: {{ color: '#FF3232', fontSize: 10 }} }},
            {{ scale: true, gridIndex: 1, splitNumber: 2, axisLabel: {{ show: true, color: '#888', fontSize: 9, formatter: function(val) {{
                if (val >= 100000000) return (val/100000000).toFixed(1) + '亿';
                if (val >= 10000) return (val/10000).toFixed(1) + '万';
                return val.toFixed(0);
            }} }}, splitLine: {{ show: false }} }},
            {{ scale: true, gridIndex: 2, show: false }}
        ],
        series: [
            {{
                name: 'K线', type: 'candlestick', xAxisIndex: 0, yAxisIndex: 0, data: kData,
                itemStyle: {{ color: '#000000', color0: '#54FCFC', borderColor: '#FF3232', borderColor0: '#54FCFC' }}
            }},
            {{ name: 'MA5', type: 'line', xAxisIndex: 0, yAxisIndex: 0, data: ma5, smooth: true, showSymbol: false, lineStyle: {{ width: 1, color: '#FFFFFF', opacity: 0.8 }} }},
            {{ name: 'MA10', type: 'line', xAxisIndex: 0, yAxisIndex: 0, data: ma10, smooth: true, showSymbol: false, lineStyle: {{ width: 1, color: '#D4D40B', opacity: 0.8 }} }},
            {{ name: 'MA20', type: 'line', xAxisIndex: 0, yAxisIndex: 0, data: ma20, smooth: true, showSymbol: false, lineStyle: {{ width: 1, color: '#FF80FF', opacity: 0.8 }} }},
            {{ name: 'MA30', type: 'line', xAxisIndex: 0, yAxisIndex: 0, data: ma30, smooth: true, showSymbol: false, lineStyle: {{ width: 1, color: '#00E600', opacity: 0.8 }} }},
            {{ name: 'MA60', type: 'line', xAxisIndex: 0, yAxisIndex: 0, data: ma60, smooth: true, showSymbol: false, lineStyle: {{ width: 1, color: '#54FCFC', opacity: 0.8 }} }},
            {{
                name: volumeLabel, type: 'bar', xAxisIndex: 1, yAxisIndex: 1, data: volData,
                itemStyle: {{ color: function(p) {{ return p.data.itemStyle.color; }} }}
            }},
            {{
                name: 'HL', type: 'line', xAxisIndex: 2, yAxisIndex: 2,
                data: dataPoints.map(() => 0), showSymbol: false, lineStyle: {{ opacity: 0 }},
                markArea: {{ silent: true, data: markAreaData }}
            }}
        ],
        dataZoom: [
            {{ type: 'inside', xAxisIndex: [0, 1, 2], start: zoomStart, end: 100 }}
        ]
    }};
}}

// ---- 渲染单个 K 线图 ----
function renderChart(containerId, dataPoints, highlightStart, highlightEnd, title, score, startDate, zoomStart) {{
    const container = document.getElementById(containerId);
    if (!container || !dataPoints || dataPoints.length === 0) return;

    const chart = echarts.init(container, null, {{ renderer: 'canvas' }});
    chartInstances[containerId] = chart;

    const option = buildKLineOption(dataPoints, highlightStart, highlightEnd, title, score, startDate, zoomStart);
    chart.setOption(option, true);
}}

// ---- 解析 ohlcv dict 为有序数组 ----
function ohlcvToArray(ohlcv) {{
    return Object.keys(ohlcv).sort().map(k => ({{
        date: k,
        open: ohlcv[k].open || 0,
        close: ohlcv[k].close || 0,
        high: ohlcv[k].high || 0,
        low: ohlcv[k].low || 0,
        volume: ohlcv[k].volume || 0,
        amount: ohlcv[k].amount || 0,
        ma5: ohlcv[k].ma5,
        ma10: ohlcv[k].ma10,
        ma20: ohlcv[k].ma20,
        ma30: ohlcv[k].ma30,
        ma60: ohlcv[k].ma60
    }}));
}}

// ---- 全局变量 ----
let currentMatchIndex = 0;

// ---- 初始化 ----
function init() {{
    // 渲染目标形态
    if (DATA.target && DATA.target.ohlcv) {{
        const pts = ohlcvToArray(DATA.target.ohlcv);
        const hlIdx = pts.findIndex(p => p.date === DATA.target.highlight_start);
        const zoomStartIdx = Math.max(0, hlIdx - 60);
        const zoomStart = pts.length > 0 ? zoomStartIdx / pts.length * 100 : 0;
        renderChart('chart-target', pts, DATA.target.highlight_start, DATA.target.highlight_end,
            '{target_code} {target_name}', 100, pts.length > 0 ? pts[0].date : '', zoomStart);
    }}

    // 检查匹配结果
    const tagsGrid = document.getElementById('tags-grid');
    const emptyState = document.getElementById('empty-state');

    if (!DATA.matches || DATA.matches.length === 0) {{
        emptyState.style.display = 'block';
        document.querySelector('.match-panel').style.display = 'none';
        document.querySelector('.tags-container').style.display = 'none';
        return;
    }}

    emptyState.style.display = 'none';

    // 生成标签
    DATA.matches.forEach((m, idx) => {{
        const tag = document.createElement('div');
        tag.className = 'match-tag' + (idx === 0 ? ' active' : '');
        tag.dataset.index = idx;
        tag.innerHTML = `
            <div class="match-tag-info">
                <div class="match-tag-code">${{m.code}} ${{m.name || ''}}</div>
                <div class="match-tag-meta">Len: ${{m.length}}K | ${{m.date_range}}</div>
            </div>
            <div class="match-tag-score">${{m.similarity.toFixed(2)}}%</div>
        `;
        tag.addEventListener('click', () => switchMatch(idx));
        tagsGrid.appendChild(tag);
    }});

    // 渲染第一个匹配结果
    switchMatch(0);
}}

// ---- 切换匹配结果 ----
function switchMatch(index) {{
    if (index < 0 || index >= DATA.matches.length) return;

    currentMatchIndex = index;
    const match = DATA.matches[index];

    // 更新标签激活状态
    document.querySelectorAll('.match-tag').forEach((tag, idx) => {{
        tag.classList.toggle('active', idx === index);
    }});

    // 更新指示器
    document.getElementById('current-match-indicator').textContent =
        `(${{index + 1}}/${{DATA.matches.length}})`;

    // 更新卡片头部
    document.getElementById('current-match-header').innerHTML = `
        <div>
            <div class="card-code">${{match.code}} ${{match.name || ''}}</div>
            <div class="card-meta">Len: ${{match.length}}K | Period: ${{match.date_range}}</div>
        </div>
        <div class="card-score">${{match.similarity.toFixed(2)}}%</div>
    `;

    // 销毁旧图表
    if (chartInstances['chart-current-match']) {{
        chartInstances['chart-current-match'].dispose();
        delete chartInstances['chart-current-match'];
    }}

    // 渲染新图表
    const pts = ohlcvToArray(match.ohlcv);
    const matchHlIdx = pts.findIndex(p => p.date === match.highlight_start);
    const matchZoomStart = matchHlIdx > 0 ? Math.max(0, matchHlIdx - 40) / pts.length * 100 : 0;
    renderChart('chart-current-match', pts, match.highlight_start, match.highlight_end,
        match.code, match.similarity, match.start_date, matchZoomStart);
}}

init();

// ---- 下载功能 ----
async function exportAllImagesAsZip() {{
    if (!DATA.matches || DATA.matches.length === 0 || typeof JSZip === 'undefined') return;
    const btn = document.getElementById('zipBtn');
    btn.textContent = '⏳ 打包中...';
    btn.disabled = true;

    const zip = new JSZip();
    const folder = zip.folder('K线形态_' + new Date().toISOString().split('T')[0]);

    // 导出目标形态
    if (chartInstances['chart-target']) {{
        const url = chartInstances['chart-target'].getDataURL({{ pixelRatio: 2, backgroundColor: '#080808' }});
        folder.file('target.png', dataURLToBlob(url));
    }}

    // 临时渲染所有匹配结果
    const tempContainer = document.createElement('div');
    tempContainer.style.cssText = 'position:absolute;left:-9999px;width:800px;height:400px;';
    document.body.appendChild(tempContainer);

    const tempCharts = [];
    for (let i = 0; i < DATA.matches.length; i++) {{
        const match = DATA.matches[i];
        const chartDiv = document.createElement('div');
        chartDiv.id = 'temp-chart-' + i;
        chartDiv.style.cssText = 'width:100%;height:100%;';
        tempContainer.appendChild(chartDiv);

        const pts = ohlcvToArray(match.ohlcv);
        const chart = echarts.init(chartDiv);
        const option = buildKLineOption(pts, match.highlight_start, match.highlight_end,
            match.code, match.similarity, match.start_date);
        chart.setOption(option);
        tempCharts.push({{ chart, filename: `match-${{i + 1}}_${{match.code}}.png` }});
    }}

    // 等待渲染完成后导出
    await new Promise(resolve => setTimeout(resolve, 500));

    tempCharts.forEach(item => {{
        const url = item.chart.getDataURL({{ pixelRatio: 2, backgroundColor: '#080808' }});
        folder.file(item.filename, dataURLToBlob(url));
        item.chart.dispose();
    }});

    document.body.removeChild(tempContainer);

    const content = await zip.generateAsync({{ type: 'blob' }});
    const a = document.createElement('a');
    a.href = URL.createObjectURL(content);
    a.download = 'K线形态_' + new Date().toISOString().split('T')[0] + '.zip';
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    btn.textContent = '📷 存图(ZIP)';
    btn.disabled = false;
}}

function dataURLToBlob(dataURL) {{
    const arr = dataURL.split(',');
    const mime = arr[0].match(/:(.*?);/)[1];
    const bstr = atob(arr[1]);
    let n = bstr.length;
    const u8arr = new Uint8Array(n);
    while (n--) u8arr[n] = bstr.charCodeAt(n);
    return new Blob([u8arr], {{ type: mime }});
}}

function saveAsSelfContainedHtml() {{
    const clone = document.documentElement.cloneNode(true);
    const blob = new Blob(['<!DOCTYPE html>\\n' + clone.outerHTML], {{ type: 'text/html' }});
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = '形态匹配报告_{target_code}_{target_name}_{today_str}.html';
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
}}
</script>
{forecast_block}
</body>
</html>"""

    with open(file_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"[{datetime.datetime.now()}] 报告生成完毕: {file_path}")

    return file_path
