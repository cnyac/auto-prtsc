"""TdxQuant 接入可行性探针（Phase 0）。

只读、不写任何数据库。目的：在正式重铸前，用真实通达信客户端确认 5 件事：
  1. 跨目录能否 import tqcenter 并 initialize（脚本在主项目目录，tqcenter 在客户端目录）
  2. get_market_data 返回的字段 / 单位 / 类型（对账现有 Tushare 切片）
  3. 历史回溯真实深度（拉 20100101 起，看实际返回最早日期）
  4. 复权口径：dividend_type=none 是否返回有效 ForwardFactor
  5. 指数 / ETF / 美股 的 TDX 代码格式

用法（前台 PowerShell，主项目目录）：
    python scripts/tdx_probe.py
    python scripts/tdx_probe.py --tqdir "C:\\new_tdx\\PYPlugins\\user"

产出：终端打印 + scripts/tdx_probe_report.txt（同时写一份留档）
"""
import os
import sys
import glob
import argparse
import datetime as dt

REPORT_LINES = []


def log(msg=""):
    print(msg)
    REPORT_LINES.append(str(msg))


def find_tqcenter(explicit=None):
    """定位 tqcenter.py 所在目录（PYPlugins/user）。"""
    if explicit:
        cand = os.path.abspath(explicit)
        if os.path.isfile(os.path.join(cand, "tqcenter.py")):
            return cand
        log(f"[WARN] 显式路径下没找到 tqcenter.py: {cand}")

    # 扫描常见通达信安装位置
    roots = []
    for drive in ["C:", "D:", "E:", "F:"]:
        roots += [
            f"{drive}\\",
            f"{drive}\\new_tdx",
            f"{drive}\\Program Files",
            f"{drive}\\Program Files (x86)",
            f"{drive}\\tdx",
            f"{drive}\\通达信",
        ]
    seen = set()
    for root in roots:
        if not os.path.isdir(root):
            continue
        # 在 root 下最多两层里找 PYPlugins/user/tqcenter.py
        pattern = os.path.join(root, "*", "PYPlugins", "user", "tqcenter.py")
        for hit in glob.glob(pattern) + glob.glob(os.path.join(root, "PYPlugins", "user", "tqcenter.py")):
            d = os.path.dirname(hit)
            if d not in seen:
                seen.add(d)
                return d
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tqdir", help="客户端 PYPlugins/user 目录（含 tqcenter.py）", default=None)
    args = ap.parse_args()

    log("=" * 70)
    log(f"TdxQuant 探针  {dt.datetime.now():%Y-%m-%d %H:%M:%S}")
    log("=" * 70)

    # ---- 1. 定位并 import tqcenter ----
    tqdir = find_tqcenter(args.tqdir)
    if not tqdir:
        log("[FAIL] 未找到 tqcenter.py。请用 --tqdir 指定客户端 PYPlugins/user 目录。")
        log("       例如：python scripts/tdx_probe.py --tqdir \"D:\\new_tdx\\PYPlugins\\user\"")
        _flush()
        return
    log(f"[OK] 找到 tqcenter 目录: {tqdir}")

    sys.path.insert(0, tqdir)
    try:
        from tqcenter import tq  # noqa
    except Exception as e:
        log(f"[FAIL] 跨目录 import tqcenter 失败: {type(e).__name__}: {e}")
        log("       → 结论：可能必须把脚本放进客户端目录运行，需调整重铸方案。")
        _flush()
        return
    log("[OK] 跨目录 import tqcenter 成功")

    try:
        tq.initialize(__file__)
        log("[OK] tq.initialize() 成功（已连上正在运行的客户端）")
    except Exception as e:
        log(f"[FAIL] tq.initialize() 失败: {type(e).__name__}: {e}")
        log("       → 检查：客户端是否已启动并登录？是否 TQ 策略版本？")
        _flush()
        return

    # ---- 2/3/4. A股个股：字段 / 单位 / 历史深度 / 复权 ----
    log("\n" + "-" * 70)
    log("【A股个股 000001.SZ】")
    _probe_symbol(tq, "000001.SZ", long_history=True, compare_slice="quant_data/slices/000001.parquet")

    # ---- 历史深度专项：多种参数组合，排除传参副作用 ----
    log("\n" + "-" * 70)
    log("【历史深度专项 000001.SZ】（确认是否本地无历史 vs 传参问题）")
    today = dt.date.today().strftime("%Y%m%d")
    variants = [
        dict(start_time="20100101", end_time=today, count=-1),
        dict(start_time="", end_time=today, count=500),
        dict(start_time="20240101", end_time="20241231", count=-1),
        dict(start_time="", end_time="", count=250),
    ]
    for v in variants:
        try:
            d = tq.get_market_data(field_list=["Close"], stock_list=["000001.SZ"],
                                   period="1d", dividend_type="none", fill_data=True, **v)
            if d and "Close" in d:
                idx = list(d["Close"].index)
                log(f"  参数 {v}  → 行数={len(idx)}  最早={idx[0] if idx else '-'}  最新={idx[-1] if idx else '-'}")
            else:
                log(f"  参数 {v}  → 无 Close 数据")
        except Exception as e:
            log(f"  参数 {v}  → 异常 {type(e).__name__}: {e}")

    # ---- 5. 指数 / ETF / 美股 代码格式探测 ----
    log("\n" + "-" * 70)
    log("【指数代码格式探测】（上证指数，逐个试）")
    for code in ["000001.SH", "999999.SH", "1A0001.SH", "999999"]:
        _probe_symbol(tq, code, short=True)

    log("\n【ETF 代码格式探测】（50ETF）")
    for code in ["510050.SH", "510050"]:
        _probe_symbol(tq, code, short=True)

    log("\n【美股代码格式探测】（苹果，逐个试）")
    for code in ["AAPL.O", "AAPL.N", "AAPL", "AAPL.US"]:
        _probe_symbol(tq, code, short=True)

    log("\n" + "=" * 70)
    log("探针结束。请把本报告发我，据此定 Phase 1 适配层的单位/代码/复权/历史策略。")
    _flush()


def _probe_symbol(tq, code, long_history=False, short=False, compare_slice=None):
    """拉一只标的，打印字段/单位/范围；可选与现有切片对账。"""
    try:
        start = "20100101" if long_history else "20251201"
        d = tq.get_market_data(
            field_list=[], stock_list=[code], period="1d",
            start_time=start, end_time="", count=-1 if long_history else 5,
            dividend_type="none", fill_data=True,
        )
        if not d or "Close" not in d:
            log(f"  [{code}] 无数据（代码格式可能不对，或无此行情权限）")
            return
        close = d["Close"]
        # 实测结构：index=日期、columns=股票代码（与文档文字相反，与文档样本一致）
        n = close.shape[0] if hasattr(close, "shape") else "?"
        cols = list(d.keys())
        log(f"  [{code}] OK  字段={cols}")
        # 时间范围
        try:
            times = list(close.index)
            log(f"           数据点(日期数)={n}  最早={times[0]}  最新={times[-1]}")
        except Exception:
            log(f"           数据点(日期数)={n}")
        if short:
            return
        # 打印最新一行各字段值 + 类型（验证单位/类型）
        last_t = close.index[-1]
        log("           最新一行各字段值（验证单位/类型）：")
        for f in cols:
            try:
                v = d[f][code].iloc[-1]
                log(f"             {f:14s} = {v!r}  (type={type(v).__name__})")
            except Exception as e:
                log(f"             {f:14s} = <读取失败 {e}>")
        # 对账现有切片
        if compare_slice and os.path.exists(compare_slice):
            _compare(d, code, last_t, compare_slice)
    except Exception as e:
        log(f"  [{code}] 异常: {type(e).__name__}: {e}")


def _compare(d, code, last_t, slice_path):
    import pandas as pd
    log(f"           ── 与现有 Tushare 切片对账 ({slice_path}) ──")
    df = pd.read_parquet(slice_path)
    # 现有切片列：日期,股票代码,开盘,收盘,最高,最低,成交量,成交额,...
    df["日期"] = pd.to_datetime(df["日期"])
    # 日期在 DataFrame 的 index 里（实测无 Date 字段）；last_t 即最新日期索引
    tdx_day = pd.to_datetime(str(last_t))
    row = df[df["日期"] == tdx_day]
    if row.empty:
        log(f"           现有切片无 {tdx_day:%Y-%m-%d}，改用切片最后一行做量级参考")
        row = df.tail(1)
    r = row.iloc[0]
    pairs = [("收盘", "Close"), ("开盘", "Open"), ("最高", "High"),
             ("最低", "Low"), ("成交量", "Volume"), ("成交额", "Amount")]
    for zh, en in pairs:
        try:
            tdx_v = float(d[en][code].iloc[-1])
            ts_v = float(r[zh])
            ratio = (tdx_v / ts_v) if ts_v else float("nan")
            log(f"             {zh}/{en:8s}  TDX={tdx_v:<16.4f} Tushare={ts_v:<16.4f} 比值={ratio:.4f}")
        except Exception as e:
            log(f"             {zh}/{en}: 对账失败 {e}")
    log("           （成交量比值≈1→同为股；≈0.01→TDX是手。成交额比值≈1→同为元；"
        "≈0.0001→TDX是万元）")


def _flush():
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tdx_probe_report.txt")
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(REPORT_LINES))
    print(f"\n[报告已留档] {out}")


if __name__ == "__main__":
    main()
