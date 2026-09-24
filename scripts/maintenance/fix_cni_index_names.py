"""
维护脚本：修正 index_slice_manifest.json 里 16 只 `*.CNI` 国证指数的中文名。

背景（详见 docs/数据待办.md 第 6 条）：这 16 只切片的 manifest `name` 全部张冠李戴，
被标成了「国证能源/国证材料/国证工业/…」这套国证一级行业名，而实际代码对应的是
完全不同的主题指数。其中 5 个错名恰好撞上库里真实存在的同名国证行业指数
（sz399394 国证医药、sz980017 国证芯片、sz399389 国证通信、sz399431 国证银行、
sz399396 国证食品），于是在搜索里表现为「重复的指数」。

**行情数据本身没坏**——每只切片都逐值对得上自己 ts_code 的官方行情，坏的只是名称映射。
故本脚本**只改 manifest 的 name 字段，一个 parquet 都不碰**。

权威名来源（两个独立源，实测逐条一致）：
  1. 国证指数官网 http://www.cnindex.com.cn/index/indexList （指数发布方本身）
  2. Tushare index_basic(market='CNI') + index_basic(market='SZSE')
默认从官网实时拉取核对；`--offline` 用文件内钉死的快照表（2026-08-06 抓取）。

用法：
    python scripts/maintenance/fix_cni_index_names.py              # 默认 dry-run，只打印将要改什么
    python scripts/maintenance/fix_cni_index_names.py --apply      # 备份 -> 改名 -> 校验
    python scripts/maintenance/fix_cni_index_names.py --offline    # 不联网，用内置快照表核对

安全设计：
- 默认 dry-run，不加 --apply 绝不写文件。
- --apply 前把两份 manifest 备份到 quant_data/.backup_cni_names_<ts>/。
- 写入后逐项校验：条目数不变、除这 16 条的 name 外**所有键值逐值相同**、
  16 条的 name 恰好等于权威名。任一条不过即从备份恢复并中止。
- 只改 name，不动 code / earliest_date / latest_date，不动任何切片文件。
"""

import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent

MANIFESTS = [
    ROOT / "quant_data" / "index_slice_manifest.json",
    ROOT / "tdx_db" / "quant_data" / "index_slice_manifest.json",
]

# 2026-08-06 从国证官网抓取的快照，与 Tushare 逐条一致。
# 左=切片 symbol，右=(权威简称, 官网全称)——全称只用于打印核对，不写入 manifest。
AUTHORITATIVE = {
    "980016.CNI": ("医疗健康", "国证公共卫生与医疗健康指数"),
    "980017.CNI": ("国证芯片", "国证半导体芯片指数"),
    "980018.CNI": ("卫星通信", "国证商用卫星通信产业指数"),
    "980022.CNI": ("机器人产业", "国证机器人产业指数"),
    "980026.CNI": ("风光装备", "国证风电光伏装备指数"),
    "980027.CNI": ("新能源电池", "国证新能源电池指数"),
    "980029.CNI": ("新基建", "国证新基建指数"),
    "980030.CNI": ("消费电子", "国证消费电子主题指数"),
    "980031.CNI": ("国证白酒", "国证白酒指数"),
    "980033.CNI": ("自主科技", "国证自主科技创新指数"),
    "980043.CNI": ("工业金属", "国证工业金属指数"),
    "980059.CNI": ("航空出行", "国证航空出行主题指数"),
    "980071.CNI": ("机器人龙头", "国证机器人龙头指数"),
    "980086.CNI": ("创新药", "国证创新药指数"),
    "980111.CNI": ("国证生物", "国证生物产业指数"),
    "980112.CNI": ("AI应用", "国证AI应用指数"),
}

CNI_LIST_URL = "http://www.cnindex.com.cn/index/indexList"


def fetch_live_names():
    """从国证官网拉当前全量指数列表 → {6位代码: 简称}。失败抛异常，由调用方决定。"""
    import requests

    r = requests.get(CNI_LIST_URL,
                     params={"channelCode": "-1", "rows": "3000", "pageNum": "1"},
                     timeout=30)
    r.raise_for_status()
    rows = r.json()["data"]["rows"]
    return {str(x["indexcode"]): str(x["indexname"]).strip() for x in rows}


def verify_against_live():
    """用官网实时数据核对内置快照。返回 (ok, 报告行列表)。"""
    live = fetch_live_names()
    lines, ok = [], True
    for sym, (name, _full) in AUTHORITATIVE.items():
        code = sym.split(".")[0]
        got = live.get(code)
        if got is None:
            ok = False
            lines.append(f"  ✗ {sym}: 官网列表里查无此代码")
        elif got != name:
            ok = False
            lines.append(f"  ✗ {sym}: 官网现为「{got}」，脚本内置「{name}」——快照已过期，先更新脚本再跑")
        else:
            lines.append(f"  ✓ {sym}: {name}")
    return ok, lines


def load(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def plan_for(manifest, path):
    """返回 [(symbol, 旧名, 新名)]，只列出确实需要改的。"""
    changes = []
    for sym, (name, _full) in AUTHORITATIVE.items():
        entry = manifest.get(sym)
        if entry is None:
            print(f"  [跳过] {path.name} 无条目 {sym}")
            continue
        old = entry.get("name", "")
        if old != name:
            changes.append((sym, old, name))
    return changes


def apply_to(path, backup_dir):
    """备份 → 改 name → 校验。返回改动条数；校验失败抛异常（已回滚）。"""
    before = load(path)
    backup = backup_dir / f"{path.parent.parent.name}__{path.name}"
    shutil.copy2(path, backup)
    # 备份可读性校验
    with open(backup, "r", encoding="utf-8") as f:
        assert json.load(f) == before, f"备份内容与源文件不一致：{backup}"

    after = json.loads(json.dumps(before))     # 深拷贝，避免改到 before
    changed = 0
    for sym, (name, _full) in AUTHORITATIVE.items():
        if sym in after and after[sym].get("name", "") != name:
            after[sym]["name"] = name
            changed += 1

    tmp = path.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(after, f, ensure_ascii=False, indent=2)
    tmp.replace(path)

    # ---- 写后校验 ----
    try:
        got = load(path)
        assert set(got) == set(before), "条目集合发生变化"
        for k in before:
            b, g = before[k], got[k]
            assert set(b) == set(g), f"{k} 的字段集合变了"
            for field in b:
                if k in AUTHORITATIVE and field == "name":
                    continue          # 唯一允许变的地方
                assert b[field] == g[field], f"{k}.{field} 被意外改动：{b[field]} → {g[field]}"
        for sym, (name, _full) in AUTHORITATIVE.items():
            if sym in got:
                assert got[sym]["name"] == name, f"{sym} 名称未落实：{got[sym]['name']}"
    except AssertionError:
        shutil.copy2(backup, path)
        raise
    return changed


def main():
    ap = argparse.ArgumentParser(description="按国证官网权威名修正 16 只 *.CNI 指数的 manifest 名称")
    ap.add_argument("--apply", action="store_true", help="实际执行备份+改名（默认只 dry-run）")
    ap.add_argument("--offline", action="store_true", help="跳过联网核对，直接用脚本内置快照表")
    args = ap.parse_args()

    print("=" * 78)
    print("修正 *.CNI 指数名称 —— 只改 manifest 的 name 字段，不碰任何行情数据")
    print("=" * 78)

    if args.offline:
        print("\n[核对] --offline：跳过联网，使用内置快照（2026-08-06 抓自国证官网）")
    else:
        print(f"\n[核对] 从国证官网拉取当前指数列表核对内置快照：{CNI_LIST_URL}")
        try:
            ok, lines = verify_against_live()
        except Exception as e:
            print(f"  ✗ 官网访问失败：{str(e)[:160]}")
            print("  → 核对不过不允许写盘。确认网络后重试，或明确用 --offline 承担快照过期风险。")
            return 1
        for line in lines:
            print(line)
        if not ok:
            print("\n✗ 核对未通过，已中止（未写任何文件）。")
            return 1
        print("  16/16 与官网一致。")

    plans = []
    for path in MANIFESTS:
        if not path.exists():
            print(f"\n[跳过] 不存在：{path}")
            continue
        m = load(path)
        changes = plan_for(m, path)
        plans.append((path, changes))
        print(f"\n[计划] {path}  （共 {len(m)} 条条目，需改 {len(changes)} 条）")
        for sym, old, new in changes:
            full = AUTHORITATIVE[sym][1]
            print(f"    {sym:12s}  「{old}」 → 「{new}」   （{full}）")

    total = sum(len(c) for _, c in plans)
    if not args.apply:
        print(f"\n[dry-run] 合计将改 {total} 条 name。加 --apply 才实际写入。")
        return 0

    if total == 0:
        print("\n无需改动，已是权威名。")
        return 0

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = ROOT / "quant_data" / f".backup_cni_names_{ts}"
    backup_dir.mkdir(parents=True, exist_ok=True)
    print(f"\n[备份] {backup_dir}")

    done = 0
    for path, changes in plans:
        if not changes:
            continue
        n = apply_to(path, backup_dir)
        done += n
        print(f"  ✓ {path}  已改 {n} 条并通过校验")

    print(f"\n✅ 完成：共修正 {done} 条名称。备份在 {backup_dir}")
    print("   行情数据未做任何改动（本脚本不打开任何 parquet）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
