#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
日内数据形态匹配模块

用途：解析同花顺导出的 XLS/XLSX 文件（任意时点数据），调用现有引擎进行形态匹配。
定位：临时方案，最小侵入现有代码。
"""
import os
import sys
import pandas as pd
import numpy as np
from datetime import datetime

# 添加父目录到路径，以便导入 engine 模块
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import (
    run_pattern_search, generate_html_report, calc_ma_dict,
    resample_ohlcv_weekly, resample_ohlcv_ndays, drop_incomplete_last_week,
)

# ============================================================
# 配置
# ============================================================
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEMI_DAILY_DIR = os.path.join(ROOT, "semi_daily_data")

import config as _cfg

MARKET_CONFIG = {
    "A": {
        "parquet":        os.path.join(_cfg.A_DATA_DIR, "A_Share_Daily_Close_Wide.parquet"),
        "weekly_parquet": os.path.join(_cfg.A_DATA_DIR, "A_Share_Weekly_Close_Wide.parquet"),
        "detail":         os.path.join(_cfg.A_DATA_DIR, "A_Share_Daily_Close_Wide_Detail.parquet"),
        "slices":         os.path.join(_cfg.QUANT_DATA, "slices"),
        "index_slices":   os.path.join(_cfg.QUANT_DATA, "index_slices"),
        "names":          os.path.join(_cfg.A_DATA_DIR, "A_Share_Daily_Close_Wide_Names.json"),
        "report_dir":     os.path.join(ROOT, "a", "报告"),
        # A 股同花顺导出"手"为单位，要 ×100 转股
        "volume_unit_factor": 100,
    },
    "US": {
        "parquet":        os.path.join(_cfg.US_DATA_DIR, "US_Daily_Close_Wide.parquet"),
        "weekly_parquet": os.path.join(_cfg.US_DATA_DIR, "US_Weekly_Close_Wide.parquet"),
        "detail":         os.path.join(_cfg.US_DATA_DIR, "US_Daily_Close_Wide_Detail.parquet"),
        "slices":         os.path.join(_cfg.QUANT_DATA, "us", "slices"),
        "index_slices":   None,                # 美股无独立指数切片
        "names":          os.path.join(_cfg.US_DATA_DIR, "US_Daily_Close_Wide_Names.json"),
        "report_dir":     os.path.join(ROOT, "us", "报告"),
        # 美股 XLS 成交量已经是股数，无需换算
        "volume_unit_factor": 1,
    },
}

# 向后兼容：保留旧常量名，指向 A 股配置
A_SHARE_PARQUET      = MARKET_CONFIG["A"]["parquet"]
A_SHARE_DETAIL       = MARKET_CONFIG["A"]["detail"]
A_SHARE_SLICES       = MARKET_CONFIG["A"]["slices"]
A_SHARE_INDEX_SLICES = MARKET_CONFIG["A"]["index_slices"]
A_SHARE_NAMES        = MARKET_CONFIG["A"]["names"]
A_SHARE_REPORT_DIR   = MARKET_CONFIG["A"]["report_dir"]

# ============================================================
# 核心函数
# ============================================================

def parse_tonghuashun_xls(xls_path: str, volume_unit_factor: int = 100) -> tuple:
    """
    解析同花顺导出的 XLS/XLSX 文件。

    期望列名：日期、开盘、最高、最低、收盘、成交量、成交额
    返回：(target_close: np.ndarray, target_dates: List[str], target_ohlcv: Dict)

    volume_unit_factor: A 股 100（手→股），美股 1（已是股数）
    """
    if not os.path.exists(xls_path):
        raise FileNotFoundError(f"XLS 文件不存在：{xls_path}")

    df = None
    last_error = None

    # 尝试 1: 作为真正的 Excel 文件读取 (.xlsx)
    if xls_path.endswith('.xlsx') and df is None:
        try:
            df = pd.read_excel(xls_path, engine='openpyxl')
        except Exception as e:
            last_error = e

    # 尝试 2: 作为真正的 Excel 文件读取 (.xls)
    if xls_path.endswith('.xls') and df is None:
        try:
            df = pd.read_excel(xls_path, engine='xlrd')
        except Exception as e:
            # 可能是同花顺的"伪 XLS"（实际是 GBK 文本），继续尝试下面的方法
            last_error = e

    # 尝试 3: 作为 GBK 编码的文本文件读取（同花顺导出的"伪 XLS"）
    if df is None:
        for sep in ['\t', ',', ';']:
            for encoding in ['gbk', 'gb2312', 'utf-8']:
                try:
                    df = pd.read_csv(xls_path, sep=sep, encoding=encoding, low_memory=False)
                    if df is not None and not df.empty:
                        print(f"[提示] 文件实际为 {encoding} 编码的文本文件，分隔符：'{sep}'")
                        break
                except Exception:
                    continue
            if df is not None and not df.empty:
                break

    # 尝试 4: 无编码指定的 read_csv（让 pandas 自动检测）
    if df is None:
        try:
            df = pd.read_csv(xls_path, low_memory=False)
        except Exception as e:
            last_error = e

    if df is None or df.empty:
        raise ValueError(f"无法解析文件：{xls_path}。可能是格式错误或文件损坏。原始错误：{last_error}")

    # 打印调试信息
    print(f"[调试] 列名：{df.columns.tolist()}")
    print(f"[调试] 行数：{len(df)}")

    # 清洗数据：移除数字列中的引号和千位分隔符
    # 同花顺导出的格式："995,587,050" -> 995587050
    def clean_numeric(val):
        if pd.isna(val):
            return val
        s = str(val).strip('"').strip("'").replace(',', '')
        try:
            return float(s)
        except:
            return val

    # 对可能是数字的列进行清洗
    numeric_cols = ['总手', '成交量', '成交额', '开盘', '收盘', '最高', '最低', 'amount']
    for col in df.columns:
        if any(cn in col for cn in numeric_cols):
            df[col] = df[col].apply(clean_numeric)

    # 标准化列名映射（支持多种可能的列名别名）
    col_map = {}
    for cn, en in [
        ('日期', 'date'), ('时间', 'date'),
        ('收盘价', 'close'), ('收盘', 'close'),
        ('开盘价', 'open'), ('开盘', 'open'),
        ('最高价', 'high'), ('最高', 'high'),
        ('最低价', 'low'), ('最低', 'low'),
        ('成交量', 'volume'), ('总手', 'volume'), ('成交量 (手)', 'volume'),
        ('成交额', 'amount'), ('成交额 (元)', 'amount'), ('金额', 'amount'),
    ]:
        if cn in df.columns:
            col_map[cn] = en

    # 检查必需列（检查原始列名或映射后的列名）
    # 必需列的中文别名
    required_aliases = {
        'date': ['日期', '时间'],
        'open': ['开盘价', '开盘'],
        'high': ['最高价', '最高'],
        'low': ['最低价', '最低'],
        'close': ['收盘价', '收盘'],
        'volume': ['成交量', '总手', '成交量 (手)'],
    }

    missing = []
    for en_name, cn_aliases in required_aliases.items():
        # 检查是否有任何一个别名存在于 df 中
        if not any(cn in df.columns for cn in cn_aliases):
            # 找到缺失的英文列名对应的中文名称
            missing.append(cn_aliases[0])

    if missing:
        raise ValueError(f"XLS 缺少必需列：{missing}。当前列名：{df.columns.tolist()}")

    df = df.rename(columns=col_map)

    # 确保有成交额列（如果没有，用 0 填充）
    if 'amount' not in df.columns:
        df['amount'] = 0.0

    # 成交量单位转换：A 股 手→股（×100）；美股保持原值（×1）
    if volume_unit_factor != 1:
        df['volume'] = df['volume'] * volume_unit_factor

    # 日期解析：兼容 "2025-02-10，一" 这种带中文星期和引号的格式
    # 先用正则提取日期部分（YYYY-MM-DD 或 YYYY/MMDD 等）
    import re
    def extract_date(val):
        if pd.isna(val):
            return None
        s = str(val).strip('"').strip("'")  # 移除引号
        # 提取日期部分，忽略中文星期（如"，一"、"，二"等）
        m = re.match(r'(\d{4})[-/](\d{1,2})[-/](\d{1,2})', s)
        if m:
            return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
        # 尝试匹配 YYYYMMDD
        m = re.match(r'(\d{4})(\d{2})(\d{2})', s)
        if m:
            return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
        return None  # 无法匹配则返回 None，后续会被 dropna 过滤

    df['date'] = df['date'].apply(extract_date)
    df['date'] = pd.to_datetime(df['date'], errors='coerce')
    df = df.dropna(subset=['date'])
    df['date'] = df['date'].dt.strftime('%Y-%m-%d')
    df = df.sort_values('date').reset_index(drop=True)

    # 提取目标数据
    target_close = df['close'].values.astype(float)
    target_dates = df['date'].tolist()

    # 构建 ohlcv 字典
    target_ohlcv = {}
    for _, row in df.iterrows():
        target_ohlcv[row['date']] = {
            'open': float(row['open']),
            'close': float(row['close']),
            'high': float(row['high']),
            'low': float(row['low']),
            'volume': float(row['volume']),
            'amount': float(row['amount']) if pd.notna(row['amount']) else 0.0
        }

    # 计算 MA
    ma_data = calc_ma_dict(target_close)
    for i, date in enumerate(target_dates):
        for n in [5, 10, 20, 30, 60]:
            target_ohlcv[date][f'ma{n}'] = ma_data[f'ma{n}'][i]

    return target_close, target_dates, target_ohlcv


def _resample_weekly(target_close, target_dates, target_ohlcv):
    """把日级目标序列降采样到周线：真聚合（open=当周首日开盘/high=max/low=min/
    close=末日收盘/量额=sum），日期标签=当周最后一个交易日（非自然周五）。
    委托 engine.resample_ohlcv_weekly，与 /api/run 周线路径同一实现。"""
    return resample_ohlcv_weekly(target_close, target_dates, target_ohlcv)


def run_semi_daily_match(xls_path: str,
                         target_code: str,
                         target_name: str = "",
                         length_range: tuple = (9, 12),
                         use_volume: bool = False,
                         use_ma: bool = False,
                         market: str = "A",
                         frequency: str = "D",
                         use_recency: bool = False,
                         include_partial_week: bool = False) -> dict:
    """
    执行日内数据形态匹配。

    market: "A" / "US" —— 决定走 A 股池子还是美股池子
    frequency: "D"(日线) / "W"(周线) / "3D2D"(3日K→日K库)
        —— W 时把 XLS 日线降采样为周K并打周线宽表；
           3D2D 时聚合为 3 日K，池子仍是日线宽表（与 /api/run 同语义）
    use_recency: 近因加权，越靠近末端的 K 线在距离里权重越大（与主力匹配同一实现）
    include_partial_week: 周线模式下是否保留尚未走完的最新一根周K。
        日内 XLS 的末根本身就是当日盘中的未完成 bar，降周线后末周几乎必然残缺，
        故默认剔除，与主力匹配语义一致。
    """
    if market not in MARKET_CONFIG:
        return {"status": "error", "message": f"未知 market: {market}"}
    if frequency not in ("D", "W", "3D2D"):
        frequency = "D"
    cfg = MARKET_CONFIG[market]

    print(f"[{datetime.now()}] 开始日内数据匹配 (market={market}, frequency={frequency})...")
    print(f"  XLS 文件：{xls_path}")
    print(f"  目标代码：{target_code}")
    print(f"  形态长度：{length_range[0]}-{length_range[1]}")

    # 步骤 1：解析 XLS（带单位换算因子）
    try:
        target_close, target_dates, target_ohlcv = parse_tonghuashun_xls(
            xls_path, volume_unit_factor=cfg["volume_unit_factor"]
        )
        print(f"  XLS 解析成功，共 {len(target_dates)} 个交易日")
    except Exception as e:
        return {"status": "error", "message": f"XLS 解析失败：{str(e)}"}

    # 周线模式：把日线目标降采样到周线
    partial_week_note = None
    if frequency == "W":
        try:
            target_close, target_dates, target_ohlcv = _resample_weekly(
                target_close, target_dates, target_ohlcv
            )
            print(f"  周线降采样后：{len(target_dates)} 个周")

            # XLS 末根是当日盘中的未完成 bar，降周线后末周几乎必然残缺。
            # 默认剔除；勾选保留时如实提示，不静默让残缺周参与匹配。
            if not include_partial_week:
                target_close, target_dates, target_ohlcv, dropped = drop_incomplete_last_week(
                    target_close, target_dates, target_ohlcv, market)
                if dropped:
                    partial_week_note = "已剔除未完成的最新一根周K"
                    print(f"  {partial_week_note}，剩余 {len(target_dates)} 个周")
            else:
                _, _, _, would_drop = drop_incomplete_last_week(
                    target_close, target_dates, target_ohlcv, market)
                if would_drop:
                    partial_week_note = "已保留未完成的最新一根周K（数据可能在本周内继续变化）"

            if len(target_dates) < max(length_range[0], 2):
                return {"status": "error",
                        "message": f"XLS 数据不足以构成周线形态（需要 ≥{length_range[0]} 周，实际 {len(target_dates)} 周）"}
        except Exception as e:
            return {"status": "error", "message": f"周线降采样失败：{str(e)}"}

    elif frequency == "3D2D":
        # 3日K→日K库：目标聚合成 3 个交易日一根，池子仍是日线宽表。
        # 从末端向前切分，末根恒含 3 根日K —— 其中最后一根是 XLS 的盘中未完成 bar，
        # 语义与日线模式一致（日内匹配的意义就在于把当下这根算进去），故不做剔除。
        try:
            target_close, target_dates, target_ohlcv = resample_ohlcv_ndays(
                target_close, target_dates, target_ohlcv, n=3)
            print(f"  3日K聚合后：{len(target_dates)} 根")
            if len(target_dates) < max(length_range[0], 2):
                return {"status": "error",
                        "message": f"XLS 数据不足以构成 3 日K形态（需要 ≥{length_range[0]} 根，实际 {len(target_dates)} 根）"}
        except Exception as e:
            return {"status": "error", "message": f"3日K聚合失败：{str(e)}"}

    # 步骤 2：选用宽表（按 frequency 切到日线 / 周线；3D2D 用日线）
    parquet_path = cfg["weekly_parquet"] if frequency == "W" else cfg["parquet"]
    detail_path = cfg["detail"]
    if not os.path.exists(parquet_path):
        return {"status": "error", "message": f"宽表文件不存在：{parquet_path}"}
    if not os.path.exists(detail_path):
        return {"status": "error", "message": f"详情文件不存在：{detail_path}"}

    # 步骤 3：加载详情数据
    try:
        from engine import load_ohlcv_detail
        print(f"[{datetime.now()}] 正在加载详情数据...")
        detail_by_code = load_ohlcv_detail(detail_path)
    except Exception as e:
        return {"status": "error", "message": f"加载详情数据失败：{str(e)}"}

    # 步骤 4：加载名称映射
    name_map = {}
    if cfg["names"] and os.path.exists(cfg["names"]):
        import json
        with open(cfg["names"], 'r', encoding='utf-8') as f:
            name_map = json.load(f)

    # 步骤 5：执行匹配
    try:
        print(f"[{datetime.now()}] 正在全市场匹配形态...")
        results, target_info = run_pattern_search(
            parquet_path=parquet_path,
            detail_by_code=detail_by_code,
            target_code=target_code,
            length_range=length_range,
            name_map=name_map,
            target_close=target_close,
            target_dates=target_dates,
            target_ohlcv_display=target_ohlcv,
            slices_dir=cfg["slices"],
            index_slices_dir=cfg["index_slices"],
            volume_matrix=None,  # 日内数据暂不支持成交额加权
            use_volume=use_volume,
            use_ma=use_ma,
            use_recency=use_recency,
        )
    except ValueError as e:
        return {"status": "error", "message": f"匹配失败：{str(e)}"}
    except Exception as e:
        return {"status": "error", "message": f"匹配异常：{str(e)}"}

    if target_info is None:
        return {"status": "error", "message": "匹配结果为空，可能目标代码不在数据集中"}

    # 步骤 6：生成报告
    if not results:
        print(f"[{datetime.now()}] 未发现匹配结果")
        return {"status": "ok", "message": "未发现匹配结果", "report_path": None, "match_count": 0}

    # 确定模式标签 —— 日内路径固定 volume_matrix=None，成交额加权实际恒不生效，
    # 标签不得声称"成交额加权"（即使 use_volume=True），如实反映。
    # 频率由独立的 freq badge 承载（generate_html_report(frequency=)），此处只留市场与通道
    market_label = "美股" if market == "US" else "A 股"
    if use_volume and use_ma:
        mode_label = f"{market_label} | 均线偏离率加权（成交额加权日内数据不支持，已忽略）"
    elif use_volume:
        mode_label = f"{market_label} | 纯价格匹配（成交额加权日内数据不支持，已忽略）"
    elif use_ma:
        mode_label = f"{market_label} | 均线偏离率加权"
    else:
        mode_label = f"{market_label} | 纯价格匹配"
    # 近因加权作用于全部启用的通道，是正交修饰而非独立通道
    if use_recency:
        mode_label += " | 近因加权"
    # mode badge 只承载「匹配用了什么方法」；未完成周这类数据处置说明走返回字段 → 前端提示

    os.makedirs(cfg["report_dir"], exist_ok=True)
    report_name = target_name if target_name else target_code
    file_path = generate_html_report(
        results, target_info, target_code, report_name,
        output_dir=cfg["report_dir"], mode_label=mode_label, frequency=frequency
    )

    print(f"[{datetime.now()}] 报告生成完毕：{file_path}")
    print(f"  匹配数量：{len(results)}")

    return {
        "status": "ok",
        "report_path": file_path,
        "match_count": len(results),
        "message": f"生成报告：{os.path.basename(file_path)}",
        "partial_week_note": partial_week_note,
    }


# ============================================================
# 命令行入口
# ============================================================

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="日内数据形态匹配工具")
    parser.add_argument("--xls", required=True, help="同花顺导出的 XLS/XLSX 文件路径")
    parser.add_argument("--code", required=True, help="股票代码")
    parser.add_argument("--name", default="", help="股票名称（可选）")
    parser.add_argument("--min-len", type=int, default=9, help="最小形态长度（默认 9）")
    parser.add_argument("--max-len", type=int, default=12, help="最大形态长度（默认 12）")
    parser.add_argument("--volume", action="store_true", help="启用成交额加权")
    parser.add_argument("--ma", action="store_true", help="启用均线偏离率加权")
    parser.add_argument("--market", choices=["A", "US"], default="A", help="市场（默认 A 股）")
    parser.add_argument("--frequency", choices=["D", "W"], default="D", help="K 线周期 D=日线 W=周线")
    parser.add_argument("--recency", action="store_true", help="启用近因加权")
    parser.add_argument("--include-partial-week", action="store_true",
                        help="周线模式下保留未完成的最新一根周K（默认剔除）")

    args = parser.parse_args()

    # 参数验证
    if args.min_len < 2 or args.max_len > 150 or args.min_len > args.max_len:
        print("错误：形态长度必须在 2-150 之间，且 min_len <= max_len")
        sys.exit(1)

    # 确保 semi_daily_data 目录存在
    os.makedirs(SEMI_DAILY_DIR, exist_ok=True)

    # 执行匹配
    result = run_semi_daily_match(
        xls_path=args.xls,
        target_code=args.code,
        target_name=args.name,
        length_range=(args.min_len, args.max_len),
        use_volume=args.volume,
        use_ma=args.ma,
        market=args.market,
        frequency=args.frequency,
        use_recency=args.recency,
        include_partial_week=args.include_partial_week,
    )

    if result["status"] == "ok":
        if result.get("report_path"):
            print(f"\n成功！报告路径：{result['report_path']}")
            print(f"匹配数量：{result['match_count']}")
        else:
            print(f"\n完成：{result['message']}")
    else:
        print(f"\n失败：{result['message']}")
        sys.exit(1)
