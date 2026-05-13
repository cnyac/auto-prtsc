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
from engine import run_pattern_search, generate_html_report, calc_ma_dict

# ============================================================
# 配置
# ============================================================
SEMI_DAILY_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "semi_daily_data")
A_SHARE_PARQUET = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "a", "A_Share_Daily_Close_Wide.parquet")
A_SHARE_DETAIL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "a", "A_Share_Daily_Close_Wide_Detail.parquet")
A_SHARE_SLICES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "quant_data", "slices")
A_SHARE_INDEX_SLICES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "quant_data", "index_slices")
A_SHARE_NAMES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "a", "A_Share_Daily_Close_Wide_Names.json")
A_SHARE_REPORT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "a", "报告")

# ============================================================
# 核心函数
# ============================================================

def parse_tonghuashun_xls(xls_path: str) -> tuple:
    """
    解析同花顺导出的 XLS/XLSX 文件。

    期望列名：日期、开盘、最高、最低、收盘、成交量、成交额
    返回：(target_close: np.ndarray, target_dates: List[str], target_ohlcv: Dict)

    注意：成交量需要从"手"×100 转换为"股"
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

    # 成交量单位转换：手→股
    df['volume'] = df['volume'] * 100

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


def run_semi_daily_match(xls_path: str,
                         target_code: str,
                         target_name: str = "",
                         length_range: tuple = (9, 12),
                         use_volume: bool = False,
                         use_ma: bool = False) -> dict:
    """
    执行日内数据形态匹配。

    1. 解析 XLS 获取目标形态数据
    2. 加载现有宽表和详情数据
    3. 调用 run_pattern_search() 进行匹配
    4. 生成 HTML 报告

    返回：{"status": "ok", "report_path": "...", "match_count": N} 或 {"status": "error", "message": "..."}
    """
    print(f"[{datetime.now()}] 开始日内数据匹配...")
    print(f"  XLS 文件：{xls_path}")
    print(f"  目标代码：{target_code}")
    print(f"  形态长度：{length_range[0]}-{length_range[1]}")

    # 步骤 1：解析 XLS
    try:
        target_close, target_dates, target_ohlcv = parse_tonghuashun_xls(xls_path)
        print(f"  XLS 解析成功，共 {len(target_dates)} 个交易日")
    except Exception as e:
        return {"status": "error", "message": f"XLS 解析失败：{str(e)}"}

    # 步骤 2：检查数据文件
    if not os.path.exists(A_SHARE_PARQUET):
        return {"status": "error", "message": f"宽表文件不存在：{A_SHARE_PARQUET}"}
    if not os.path.exists(A_SHARE_DETAIL):
        return {"status": "error", "message": f"详情文件不存在：{A_SHARE_DETAIL}"}

    # 步骤 3：加载详情数据
    try:
        from engine import load_ohlcv_detail
        print(f"[{datetime.now()}] 正在加载详情数据...")
        detail_by_code = load_ohlcv_detail(A_SHARE_DETAIL)
    except Exception as e:
        return {"status": "error", "message": f"加载详情数据失败：{str(e)}"}

    # 步骤 4：加载名称映射
    name_map = {}
    if os.path.exists(A_SHARE_NAMES):
        import json
        with open(A_SHARE_NAMES, 'r', encoding='utf-8') as f:
            name_map = json.load(f)

    # 步骤 5：执行匹配
    try:
        print(f"[{datetime.now()}] 正在全市场匹配形态...")
        results, target_info = run_pattern_search(
            parquet_path=A_SHARE_PARQUET,
            detail_by_code=detail_by_code,
            target_code=target_code,
            length_range=length_range,
            name_map=name_map,
            target_close=target_close,
            target_dates=target_dates,
            target_ohlcv_display=target_ohlcv,
            slices_dir=A_SHARE_SLICES,
            index_slices_dir=A_SHARE_INDEX_SLICES,
            volume_matrix=None,  # 日内数据暂不支持成交额加权
            use_volume=use_volume,
            use_ma=use_ma,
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

    # 确定模式标签
    if use_volume and use_ma:
        mode_label = "成交额 + 均线偏离率加权"
    elif use_volume:
        mode_label = "成交额加权"
    elif use_ma:
        mode_label = "均线偏离率加权"
    else:
        mode_label = "纯价格匹配"

    os.makedirs(A_SHARE_REPORT_DIR, exist_ok=True)
    report_name = target_name if target_name else target_code
    file_path = generate_html_report(
        results, target_info, target_code, report_name,
        output_dir=A_SHARE_REPORT_DIR, mode_label=mode_label
    )

    print(f"[{datetime.now()}] 报告生成完毕：{file_path}")
    print(f"  匹配数量：{len(results)}")

    return {
        "status": "ok",
        "report_path": file_path,
        "match_count": len(results),
        "message": f"生成报告：{os.path.basename(file_path)}"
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
