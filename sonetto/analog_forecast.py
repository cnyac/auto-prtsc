"""类比预测 + 显著性/置信校准层（Phase 1）

对形态匹配得到的历史类比窗口，统计其后 H 个交易日的前向收益分布，
并与「全池随机日」零模型对照给出经验 p 值，外加走向一致性（分歧度）。

设计约束（见 docs/运行护栏.md §6 与本功能定稿计划）：
- 纯价格特征：只读收盘价宽表，绝不碰成交量/成交额（历史单位有已知污染）。
- 纯增量：不改动匹配逻辑，只在其输出之后叠加。
- 与匹配同源同频：调用方传入匹配所用的 active_parquet，D/W/W2D、default/tdx 自动一致。
- 严谨性护栏：0 当缺失（防 pre-IPO 假收益）、前视守卫（只用真实已发生的前向）、
  零模型建在同一搜索空间、加 1 平滑的经验 p 值。
"""
import os
import numpy as np
import pandas as pd

# (parquet_path) -> (mtime, M, dates, code2col)；避免重复读 ~200MB 宽表
_close_cache = {}


def load_close_frame(active_parquet):
    """读收盘价宽表 → (M, dates, code2col)。M 形状 (T=交易日, N=标的)。

    0 与伪列 'nan' 视为缺失(NaN)：宽表用 0 表 pre-IPO/缺失段，不屏蔽会算出假的
    -100%/爆炸收益。按 (路径, mtime) 缓存。
    """
    try:
        mtime = os.path.getmtime(active_parquet)
    except OSError:
        mtime = None
    cached = _close_cache.get(active_parquet)
    if cached and cached[0] == mtime:
        return cached[1], cached[2], cached[3]

    df = pd.read_parquet(active_parquet)
    drop = [c for c in df.columns if str(c) == "nan"]  # 建表产生的伪列，非真实标的
    if drop:
        df = df.drop(columns=drop)
    M = df.values.astype(float)
    M[M == 0] = np.nan
    dates = df.index.strftime("%Y-%m-%d").tolist()
    code2col = {c: i for i, c in enumerate(df.columns)}
    _close_cache[active_parquet] = (mtime, M, dates, code2col)
    return M, dates, code2col


def _fwd_return(M, col, end_pos, h):
    """从 end_pos（窗口结束日）向后第 h 个交易日的收益；任一端缺失/无效 → NaN。"""
    if col is None or end_pos < 0:
        return np.nan
    fpos = end_pos + h
    if fpos >= M.shape[0]:
        return np.nan
    base = M[end_pos, col]
    fut = M[fpos, col]
    if not np.isfinite(base) or not np.isfinite(fut) or base <= 0:
        return np.nan
    r = fut / base - 1.0
    # 恰好 0 收益 = ffill 平段（停牌/长期未成交），是伪样本非真实行情 → 剔除。
    # 宽表约 28% 的 h 日收益是这类精确 0；不剔会让零模型退化成 0 方差、
    # 令几乎任何观测都"显著"（自毁护城河）。
    return np.nan if r == 0.0 else r


def _null_pool(M, h):
    """全池所有 (日, 股) 的 h 日前向收益，展平去 NaN 与精确 0（停牌平段）→ 1D。零模型抽样池。"""
    T = M.shape[0]
    if h >= T:
        return np.array([])
    base = M[: T - h, :]
    fut = M[h:, :]
    with np.errstate(invalid="ignore", divide="ignore"):
        R = fut / base - 1.0
    return R[np.isfinite(R) & (R != 0.0)]


def _bootstrap(observed_median, pool, k, n_boot, rng):
    """零模型：从 pool 抽 k 个前向收益取中位数，重复 n_boot 次 → null 分布 + 经验 p 值。

    观测统计量与零模型统计量同为「k 个前向收益的中位数」，故拿 k 个随机窗口当观测时
    p_two 应 ≈ 0.5（自校准判据）。加 1 平滑避免 p=0。
    """
    if pool.size < k or k == 0 or not np.isfinite(observed_median):
        return None
    idx = rng.integers(0, pool.size, size=(n_boot, k))
    null_med = np.median(pool[idx], axis=1)
    ge = int(np.sum(null_med >= observed_median))
    le = int(np.sum(null_med <= observed_median))
    p_up = (1 + ge) / (n_boot + 1)
    p_down = (1 + le) / (n_boot + 1)
    q05, q95 = np.percentile(null_med, [5, 95])
    return {
        "p_up": round(p_up, 4),
        "p_down": round(p_down, 4),
        "p_two": round(min(1.0, 2 * min(p_up, p_down)), 4),
        "nBoot": n_boot,
        "nullMedian_q05": round(float(q05) * 100, 3),
        "nullMedian_q95": round(float(q95) * 100, 3),
    }


def _nanquant_path(hp, pct):
    """逐步（列）nan 感知分位，返回百分比列表；全 NaN 步 → None。"""
    if hp.size == 0:
        return []
    with np.errstate(invalid="ignore"):
        vals = np.nanpercentile(hp, pct, axis=0) if np.isfinite(hp).any() else np.full(hp.shape[1], np.nan)
    return [None if not np.isfinite(v) else round(float(v) * 100, 3) for v in np.atleast_1d(vals)]


_MIN_CONFORMAL_K = 8  # 样本太少给不出有意义的校准区间


def _conformal_interval(vals, coverage):
    """分布无关预测区间（split-conformal，identity 分数）：k 个可交换样本的次序统计量。

    取第 floor(α/2·(k+1)) 与 ceil((1-α/2)·(k+1)) 个次序统计量（α=1-coverage）。
    在「目标未来与类比未来可交换」假设下，边际覆盖率 ≥ coverage —— 这是数学保证，
    不靠回测；而该假设正是市场换性格时会破的地方（UI 需如实标注）。
    返回 (lo, hi) 小数收益；样本不足返回 None。
    """
    v = np.sort(vals[np.isfinite(vals)])
    k = v.size
    if k < _MIN_CONFORMAL_K:
        return None
    alpha = 1.0 - coverage
    lo_i = int(np.floor(alpha / 2 * (k + 1))) - 1
    hi_i = int(np.ceil((1 - alpha / 2) * (k + 1))) - 1
    lo_i = max(0, min(lo_i, k - 1))
    hi_i = max(0, min(hi_i, k - 1))
    return float(v[lo_i]), float(v[hi_i])


def _conformal_path(hp, coverage):
    """逐步 conformal 区间（预测锥）：每步一对 (lo, hi)（百分比）；不足样本步 → None。"""
    lo, hi = [], []
    for j in range(hp.shape[1]):
        iv = _conformal_interval(hp[:, j], coverage)
        if iv is None:
            lo.append(None); hi.append(None)
        else:
            lo.append(round(iv[0] * 100, 3)); hi.append(round(iv[1] * 100, 3))
    return lo, hi


def compute(candidates, active_parquet, horizons=(5, 20, 60), n_boot=2000, rng_seed=0, coverage=0.8):
    """主入口。

    candidates: [{code, time_idx, length, similarity}]，time_idx=窗口起始位置（宽表行位）。
    返回 forecast dict（结构见定稿计划 §3.7）。空候选返回 None。
    """
    if not candidates:
        return None
    M, dates, code2col = load_close_frame(active_parquet)
    rng = np.random.default_rng(rng_seed)
    horizons = [int(h) for h in horizons]
    max_h = max(horizons) if horizons else 0

    ends = [(code2col.get(c["code"]), int(c["time_idx"]) + int(c["length"]) - 1) for c in candidates]

    # 逐步路径（扇形图用）：每个窗口一条 [r1..r_maxh]
    step_arr = np.array(
        [[_fwd_return(M, col, e, s) for s in range(1, max_h + 1)] for col, e in ends],
        dtype=float,
    ) if max_h else np.empty((len(ends), 0))

    forward, baseline, divergence, usable = {}, {}, {}, {}
    for h in horizons:
        key = str(h)
        rets = np.array([_fwd_return(M, col, e, h) for col, e in ends], dtype=float)
        valid = rets[np.isfinite(rets)]
        usable[key] = int(valid.size)
        if valid.size == 0:
            forward[key] = baseline[key] = divergence[key] = None
            continue
        med = float(np.median(valid))
        q10, q25, q75, q90 = np.percentile(valid, [10, 25, 75, 90])
        up_share = float(np.mean(valid > 0))
        hp = step_arr[:, :h] if step_arr.size else np.empty((len(ends), 0))
        forward[key] = {
            "median": round(med * 100, 3),
            "mean": round(float(np.mean(valid)) * 100, 3),
            "winRate": round(up_share, 4),
            "q10": round(float(q10) * 100, 3),
            "q25": round(float(q25) * 100, 3),
            "q75": round(float(q75) * 100, 3),
            "q90": round(float(q90) * 100, 3),
            "samples": [round(float(x) * 100, 3) for x in valid],
            "meanPath": _nanquant_path(hp, 50),
            "q25Path": _nanquant_path(hp, 25),
            "q75Path": _nanquant_path(hp, 75),
        }
        # Phase 2①：conformal 校准预测区间（覆盖率保证依赖可交换假设，见函数注释）
        ci = _conformal_interval(valid, coverage)
        lo_path, hi_path = _conformal_path(hp, coverage)
        forward[key]["band"] = None if ci is None else {
            "lo": round(ci[0] * 100, 3), "hi": round(ci[1] * 100, 3)}
        forward[key]["bandLoPath"] = lo_path
        forward[key]["bandHiPath"] = hi_path
        baseline[key] = _bootstrap(med, _null_pool(M, h), valid.size, n_boot, rng)
        agreement = max(up_share, 1 - up_share)
        divergence[key] = {
            "upShare": round(up_share, 4),
            "agreement": round(agreement, 4),
            "dispersion": round(float(q75 - q25) * 100, 3),
            "weak": bool(agreement < 0.6),
        }

    end_dates = [dates[e] for _, e in ends if 0 <= e < len(dates)]
    era = {"earliest": min(end_dates), "latest": max(end_dates)} if end_dates else None

    notes = []
    for h in horizons:
        dropped = len(candidates) - usable.get(str(h), 0)
        if dropped > 0:
            notes.append(f"{dropped} 个类比窗口因前向不足 {h} 日或落在停牌平段，在该视野被剔除")

    return {
        "horizons": horizons,
        "analogCount": len(candidates),
        "coverage": coverage,
        "usableCount": usable,
        "forward": forward,
        "baseline": baseline,
        "divergence": divergence,
        "analogEraSpread": era,
        "notes": notes,
    }
