"""末端门槛 N 的实测：仅用最后 N 日相似度选出的类比样本，对后续收益是否有预测力。

================== 状态：搁置（2026-07-31）。重启前先读完本段 ==================

结论：**没有定出 N，且这次跑的结果不足以支持任何 N 的取值**。用户决定暂不做末端门槛。

跑出来的是：IC 在零附近乱跳（-0.31 ~ +0.04），无峰值、无单调结构，胜率均在 50% 上下。
**但这不是阴性结果，是无结果** —— 样本量 n≈115，只够检出 |IC| ≥ 0.265，而量化里
现实的弱信号在 IC 0.02~0.05 量级。这个样本量下不可能发现任何真实信号，设计上就注定了。

  真实 IC 0.05 → 需 n≈3,139
  真实 IC 0.03 → 需 n≈8,715
  真实 IC 0.02 → 需 n≈19,603     (alpha=0.05, power=0.80)

重启时必须先改两件事，否则白跑：

1. **样本量放大到 3000~9000**。当前每个 (评估日, 目标, N) 组合调一次
   `vectorized_matching`（全池 ~1424×3600 滑窗），约 1 秒。放大到 n=4000 需约 8 小时。
   优化方向：类比池的滑窗归一化 `norm_w` 与目标无关，可在同一 (T, N) 下跨目标复用。

2. **换成对口的实验口径**。本脚本测的是「只用最后 N 日匹配，预测力如何」，
   但真正要决策的是「在全窗口匹配之上**再加**一道末端门槛，有没有增量价值」。
   后者才对口：应比较 [全窗口匹配] vs [全窗口匹配 + 末端 N 日门槛] 的预测力之差。

另注：脚本内的阳性对照（`control`，用「实际收益+噪声」冒充预测，IC 须显著为正）
**尚未跑出结果**。重启时先跑它确认度量管道没坏，再投入长时间运算。

门槛值本身若要定，用**分位数**不要用绝对分，且必须独立于加权总分计算——
否则末端那段会被计两遍权（近因加权已经算过一次）。

===============================================================================

设计要点（口径写死，避免自欺）：
1. 严格无前视——对评估日 T，类比窗口必须整体落在 T-H 之前，
   即类比自身的 H 日前向收益在 T 之前就已经完全实现。
2. 剔除停牌污染——宽表由 ffill().fillna(0) 构建，停牌段收益恒为 0、
   未上市段价格为 0。零收益日占比超阈值的窗口一律不参与（目标与类比都查）。
3. 目标股自身排除出类比池，避免自相关把 IC 顶起来。
4. 每只类比股只取其最佳窗口，防止单只股票刷满 Top-K。

用法：python scripts/dev/experiment_tail_n.py [--quick]
"""
import argparse
import os
import sys
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from sonetto.engine import load_local_market_data, vectorized_matching

PARQUET = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                       "a", "A_Share_Daily_Close_Wide.parquet")
N_GRID = (3, 5, 8, 10, 15, 20, 30)
HORIZONS = (5, 10, 20)
TOP_K = 20
FLAT_MAX = 0.20          # 零收益日占比上限，超过判定停牌污染
BURN_IN = 400            # 评估日前至少要有这么多根K线可供检索


def _rankdata(x):
    """平均秩（并列取均值），等价 scipy.stats.rankdata，避免引入 scipy 依赖。"""
    ranks = np.empty(len(x), dtype=float)
    ranks[np.argsort(x)] = np.arange(1, len(x) + 1, dtype=float)
    _, inv, cnt = np.unique(x, return_inverse=True, return_counts=True)
    sums = np.zeros(len(cnt))
    np.add.at(sums, inv, ranks)
    return sums[inv] / cnt[inv]


def spearman(a, b):
    ra, rb = _rankdata(a), _rankdata(b)
    ra = ra - ra.mean()
    rb = rb - rb.mean()
    denom = np.sqrt((ra ** 2).sum() * (rb ** 2).sum())
    return float((ra * rb).sum() / denom) if denom > 1e-12 else float("nan")


def flat_frac(seg):
    """零收益日占比。停牌被 ffill 成前值 → 差分为 0。"""
    if len(seg) < 2:
        return 1.0
    return float(np.mean(np.diff(seg) == 0))


def clean(seg):
    return seg.min() > 1e-9 and flat_frac(seg) <= FLAT_MAX


def run(quick=False):
    mm, stocks, dates = load_local_market_data(PARQUET)
    n_stock, n_day = mm.shape
    print(f"宽表 {n_stock} 只 x {n_day} 日（{dates[0]} ~ {dates[-1]}）")

    rng = np.random.default_rng(20260731)
    max_h, max_n = max(HORIZONS), max(N_GRID)

    n_dates, n_targets = (10, 12) if quick else (24, 25)
    eval_pool = np.arange(BURN_IN + max_n, n_day - max_h - 1)
    eval_dates = np.sort(rng.choice(eval_pool, size=min(n_dates, len(eval_pool)), replace=False))

    # 结果容器：records[N][H] = [(forecast, actual), ...]
    records = {N: {H: [] for H in HORIZONS} for N in N_GRID}
    # 阳性对照：用"实际收益 + 噪声"冒充预测。IC 必须显著为正，
    # 否则说明是度量管道坏了，而不是信号不存在。
    control = {H: [] for H in HORIZONS}
    skipped = {"target_dirty": 0, "analog_none": 0}

    for di, T in enumerate(eval_dates, 1):
        # 类比池：窗口结束位置必须 <= T - max_h - 1，保证其前向收益在 T 前已实现
        cutoff = T - max_h - 1
        pool = mm[:, :cutoff + 1]
        if pool.shape[1] < max_n + max_h + 10:
            continue

        cands = [i for i in range(n_stock) if clean(mm[i, T - max_n:T + 1])]
        if not cands:
            continue
        picks = rng.choice(cands, size=min(n_targets, len(cands)), replace=False)
        print(f"[{di}/{len(eval_dates)}] 评估日 {dates[T]}  候选目标 {len(picks)} 只  "
              f"类比池截至 {dates[cutoff]}")

        for ti in picks:
            # 目标前向收益（各 horizon），任一不干净就整只跳过
            actuals = {}
            ok = True
            for H in HORIZONS:
                fwd = mm[ti, T:T + H + 1]
                if not clean(fwd):
                    ok = False
                    break
                actuals[H] = float(fwd[-1] / fwd[0] - 1.0)
            if not ok:
                skipped["target_dirty"] += 1
                continue

            for H in HORIZONS:
                noise = rng.normal(0, abs(actuals[H]) + 0.02)
                control[H].append((actuals[H] + noise, actuals[H]))

            for N in N_GRID:
                tgt = mm[ti, T - N + 1:T + 1]
                if not clean(tgt):
                    continue
                try:
                    sim = vectorized_matching(pool, tgt)
                except ValueError:
                    continue          # 水平线等无效形态

                sim[ti, :] = -1.0     # 排除目标股自身
                best_j = np.argmax(sim, axis=1)           # 每只股票的最佳窗口
                best_s = sim[np.arange(n_stock), best_j]
                order = np.argsort(best_s)[::-1][:TOP_K * 3]

                fwds = {H: [] for H in HORIZONS}
                used = 0
                for si in order:
                    if best_s[si] <= 0:
                        continue
                    end = best_j[si] + N - 1                # 类比窗口末日（pool 坐标 == mm 坐标）
                    seg_ok = True
                    tmp = {}
                    for H in HORIZONS:
                        fwd = mm[si, end:end + H + 1]
                        if len(fwd) < H + 1 or not clean(fwd):
                            seg_ok = False
                            break
                        tmp[H] = float(fwd[-1] / fwd[0] - 1.0)
                    if not seg_ok:
                        continue
                    for H in HORIZONS:
                        fwds[H].append(tmp[H])
                    used += 1
                    if used >= TOP_K:
                        break

                if used < TOP_K // 2:
                    skipped["analog_none"] += 1
                    continue
                for H in HORIZONS:
                    records[N][H].append((float(np.mean(fwds[H])), actuals[H]))

    # ---- 汇总 ----
    print("\n" + "=" * 78)
    print("末端窗口 N 的预测力（仅用最后 N 日相似度选类比）")
    print("=" * 78)
    header = f"{'N':>4}{'样本':>7}"
    for H in HORIZONS:
        header += f"{'IC@'+str(H):>10}{'胜率@'+str(H):>10}"
    print(header)
    print("-" * 78)
    for N in N_GRID:
        line = f"{N:>4}{len(records[N][HORIZONS[0]]):>7}"
        for H in HORIZONS:
            pairs = records[N][H]
            if len(pairs) < 20:
                line += f"{'n/a':>10}{'n/a':>10}"
                continue
            f = np.array([p[0] for p in pairs])
            a = np.array([p[1] for p in pairs])
            ic = spearman(f, a)
            hit = float(np.mean(np.sign(f) == np.sign(a)))
            line += f"{ic:>10.4f}{hit*100:>9.1f}%"
        print(line)
    line = f"{'对照':>4}{len(control[HORIZONS[0]]):>7}"
    for H in HORIZONS:
        pairs = control[H]
        if len(pairs) < 20:
            line += f"{'n/a':>10}{'n/a':>10}"
            continue
        f = np.array([p[0] for p in pairs])
        a = np.array([p[1] for p in pairs])
        line += f"{spearman(f, a):>10.4f}{np.mean(np.sign(f) == np.sign(a))*100:>9.1f}%"
    print("-" * 78)
    print(line + "   ← 阳性对照（实际+噪声），须显著为正")
    print("-" * 78)
    n0 = len(records[N_GRID[0]][HORIZONS[0]])
    print(f"样本量 {n0} → IC 标准误约 {1/np.sqrt(max(n0-1,1)):.3f}，"
          f"|IC| 小于其 2 倍者与 0 不可区分")
    print(f"跳过：目标不干净 {skipped['target_dirty']}，类比不足 {skipped['analog_none']}")
    print("IC = 类比均值预测 vs 实际前向收益的 Spearman 秩相关；胜率 = 方向一致比例")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true", help="小样本快跑，用于验证流程")
    run(**vars(ap.parse_args()))
