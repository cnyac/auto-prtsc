"""统一更新入口 — 一键更新 A 股 + 美股数据管线"""
import os, sys, argparse

ROOT = os.path.dirname(os.path.abspath(__file__))

SCRIPTS = {
    "A": {
        "build_universe": os.path.join(ROOT, "a", "build_universe.py"),
        "build_wide":     os.path.join(ROOT, "a", "build.py"),
        "update":         os.path.join(ROOT, "a", "update.py"),
        "pool":           os.path.join(ROOT, "a", "stock_pool_filtered.json"),
    },
    "US": {
        "build_universe": os.path.join(ROOT, "us", "build_universe.py"),
        "build_wide":     os.path.join(ROOT, "us", "build.py"),
        "update":         os.path.join(ROOT, "us", "update.py"),
        "pool":           os.path.join(ROOT, "us", "stock_pool_filtered.json"),
    }
}

def run(cmd, label):
    print(f"\n{'='*60}")
    print(f"[{label}] {cmd}")
    print(f"{'='*60}")
    ret = os.system(cmd)
    if ret != 0:
        print(f"[{label}] Failed (exit code {ret})")
    else:
        print(f"[{label}] Done")
    return ret == 0

def update_market(market):
    scripts = SCRIPTS[market]
    ok = True
    ok &= run(f'python "{scripts["update"]}" --pool "{scripts["pool"]}"',
              f"{market} Update")
    return ok

def build_market(market):
    scripts = SCRIPTS[market]
    run(f'python "{scripts["build_universe"]}"', f"{market} Full Crawl")
    run(
        f'python "{scripts["build_wide"]}" --from-universe --pool "{scripts["pool"]}"',
        f"{market} Wide Build"
    )

if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Update A + US data pipeline")
    p.add_argument("--market", choices=["A", "US", "all"], default="all")
    p.add_argument("--build", action="store_true", help="Full build (first run)")
    args = p.parse_args()

    markets = ["A", "US"] if args.market == "all" else [args.market]

    for m in markets:
        if args.build:
            build_market(m)
        else:
            update_market(m)

    print(f"\n{'='*60}")
    print("All done.")
