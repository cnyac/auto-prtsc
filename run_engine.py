"""形态复盘引擎 CLI — 支持 A股 和 美股"""
import argparse
from engine import *

if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Pattern matching engine CLI")
    p.add_argument("code", nargs="?", default=None, help="Target stock code")
    p.add_argument("--market", choices=["A","US"], default="A")
    p.add_argument("--min-len", type=int, default=9)
    p.add_argument("--max-len", type=int, default=12)
    a = p.parse_args()
    if a.code is None:
        if a.market == "A": a.code = "688041"
        else: print("请提供美股代码"); exit(1)
    sd = "a" if a.market == "A" else "us"
    fn = "A_Share_Daily_Close_Wide" if a.market == "A" else "US_Daily_Close_Wide"
    S = os.path.join(os.path.dirname(os.path.abspath(__file__)), sd)
    PF = os.path.join(S, f"{fn}.parquet")
    DF = PF.replace(".parquet", "_Detail.parquet")
    NF = PF.replace(".parquet", "_Names.json")
    RD = os.path.join(S, "报告")
    if not os.path.exists(PF): print(f"未找到 {PF}"); exit(1)
    if not os.path.exists(DF): print(f"未找到 {DF}"); exit(1)
    tn = get_stock_name(a.code, NF) or a.code
    d = load_ohlcv_detail(DF)
    nm = {}
    if os.path.exists(NF):
        with open(NF, "r", encoding="utf-8") as f: nm = json.load(f)
    r, ti = run_pattern_search(PF, d, a.code, length_range=(a.min_len, a.max_len), name_map=nm)
    if ti is None: print("运行失败"); exit(1)
    if not r: print("未发现匹配信号"); exit(0)
    os.makedirs(RD, exist_ok=True)
    generate_html_report(r, ti, a.code, tn, output_dir=RD)
    print(f"报告已生成至 {RD}/")