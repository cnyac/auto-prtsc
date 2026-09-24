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
    resample_ohlcv_weekly, resample_ohlcv_ndays,
    drop_incomplete_last_week, drop_incomplete_last_ndays,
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
    # 注意「金额」必须在列——下面 col_map 把「金额」也映射成 amount，漏掉它就会
    # 在 float('42,767') 处炸掉。同花顺的日线导出没有金额列，所以这个缺陷一直没暴露，
    # 直到 2026-08-13 喂进一份带金额列的 3 日线导出才发现。
    numeric_cols = ['总手', '成交量', '成交额', '金额', '开盘', '收盘', '最高', '最低', 'amount']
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


def detect_xls_frequency(target_dates, market="A"):
    """从 XLS 自带的日期列反推**这份表格本身**是什么周期的 K 线。

    返回 'D'（日线）/ '3D'（3日线）/ 'W'（周线）/ None（判不出）。

    判据是相邻两行之间隔了几个**交易日**（用交易所日历数，不是自然日），取中位数
    抗噪（年末残根、停牌、长假都只影响个别行）。实测：同花顺 3 日线导出 1110 行里
    1095 行间隔恰为 3；各份日线导出恒为 1。

    存在的意义：用户上传的表格既可能是日线也可能是 3 日线/周线，界面上分不出来，
    盲目再聚合一次会把 3 日线变成 9 日线。有了它就能"表格已经是目标周期就直接用"。
    """
    if not target_dates or len(target_dates) < 5:
        return None
    # 只取尾部若干根来判：一来我们关心的就是"当前"周期，二来老导出可能从 2005 年起，
    # 而 exchange_calendars 的 XSHG 日历只到 2006-08-14，整段传进去会 DateOutOfBounds。
    tail = list(target_dates)[-60:]
    try:
        import exchange_calendars as ec
        cal = ec.get_calendar("XSHG" if market == "A" else "XNYS")
        lo = max(str(tail[0]), cal.first_session.strftime("%Y-%m-%d"))
        hi = min(str(tail[-1]), cal.last_session.strftime("%Y-%m-%d"))
        if lo > hi:
            return None
        sess = [d.strftime("%Y-%m-%d") for d in cal.sessions_in_range(lo, hi)]
    except Exception:
        return None
    target_dates = tail
    pos = {d: i for i, d in enumerate(sess)}
    idx = [pos[d] for d in target_dates if d in pos]
    if len(idx) < 5:
        return None
    gaps = sorted(b - a for a, b in zip(idx, idx[1:]))
    med = gaps[len(gaps) // 2]
    if med == 1:
        return "D"
    if med == 3:
        return "3D"
    if med in (4, 5, 6):
        return "W"
    return None


def _last_ndays_bar_size(target_dates, market="A", n=3):
    """表格本身已是 N 日K 时，用日历数出末根实际走完了几个交易日。
    数不出来时返回 n（当作完整，不擅自剔除用户的数据）。"""
    if len(target_dates) < 2:
        return n
    try:
        import exchange_calendars as ec
        cal = ec.get_calendar("XSHG" if market == "A" else "XNYS")
        span = cal.sessions_in_range(target_dates[-2], target_dates[-1])
        return max(1, len(span) - 1)      # 不含上一根的收官日
    except Exception:
        return n


def _resample_weekly(target_close, target_dates, target_ohlcv):
    """把日级目标序列降采样到周线：真聚合（open=当周首日开盘/high=max/low=min/
    close=末日收盘/量额=sum），日期标签=当周最后一个交易日（非自然周五）。
    委托 engine.resample_ohlcv_weekly，与 /api/run 周线路径同一实现。"""
    return resample_ohlcv_weekly(target_close, target_dates, target_ohlcv)


_detail_cache = {}


def _cached_detail(detail_path):
    """只缓存最近用过的一份 Detail（A 股或美股），按文件 mtime 失效，重建宽表后自动重读。"""
    from engine import load_ohlcv_detail
    key = (detail_path, os.path.getmtime(detail_path))
    if key not in _detail_cache:
        _detail_cache.clear()
        print(f"[{datetime.now()}] 正在加载详情数据...")
        _detail_cache[key] = load_ohlcv_detail(detail_path)
    return _detail_cache[key]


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

    # 表格自己是什么周期？界面上分不出来，只能从日期列反推——否则拿一份同花顺
    # 3 日线导出去跑 3D2D，会被再聚合一次变成 9 日线。
    native_freq = detect_xls_frequency(target_dates, market)
    _FREQ_CN = {"D": "日线", "3D": "3日线", "W": "周线"}
    print(f"  表格自带周期识别：{_FREQ_CN.get(native_freq, '判不出（按日线处理）')}")
    _WANTED = {"D": "D", "W": "W", "3D2D": "3D"}[frequency]
    if native_freq is not None and native_freq != _WANTED and native_freq != "D":
        return {"status": "error",
                "message": (f"上传的表格是{_FREQ_CN[native_freq]}数据，与所选「"
                            f"{_FREQ_CN[_WANTED]}」不符。请改选对应周期，或换一份日线导出。")}
    already_aggregated = (native_freq == _WANTED and _WANTED != "D")

    # 周线模式：把日线目标降采样到周线
    partial_week_note = None
    if frequency == "W":
        try:
            if already_aggregated:
                print("  表格本身已是周线，直接使用，不再降采样")
            else:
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
        # 3日K→日K库：目标按同花顺口径聚合成 3 日K，池子仍是日线宽表。
        # 末根按该口径经常是残的（今天多半不是该组收官日），故与周线一样走开关。
        try:
            if already_aggregated:
                # 表格本身就是同花顺 3 日线导出 —— 直接用它自己的聚合，最忠实。
                nday_sizes = [3] * len(target_dates)
                nday_sizes[-1] = _last_ndays_bar_size(target_dates, market, n=3)
                print(f"  表格本身已是3日线（{len(target_dates)} 根），直接使用，"
                      f"末根走完 {nday_sizes[-1]} 个交易日")
            else:
                target_close, target_dates, target_ohlcv, nday_sizes = resample_ohlcv_ndays(
                    target_close, target_dates, target_ohlcv, n=3)
                print(f"  3日K聚合后：{len(target_dates)} 根，末根走完 {nday_sizes[-1]} 个交易日")

            if not include_partial_week:
                target_close, target_dates, target_ohlcv, dropped_days = drop_incomplete_last_ndays(
                    target_close, target_dates, target_ohlcv, nday_sizes, n=3)
                if dropped_days:
                    partial_week_note = f"已剔除未完成的最新一根3日K（当时仅走完 {dropped_days} 个交易日）"
                    print(f"  {partial_week_note}，剩余 {len(target_dates)} 根")
            elif nday_sizes and nday_sizes[-1] < 3:
                partial_week_note = (f"已保留未完成的最新一根3日K"
                                     f"（当前仅走完 {nday_sizes[-1]} 个交易日，之后还会变化）")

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

    # 步骤 3：加载详情数据（跑在 launcher 进程里，原先每次调用都全量重读）
    try:
        detail_by_code = _cached_detail(detail_path)
    except Exception as e:
        return {"status": "error", "message": f"加载详情数据失败：{str(e)}"}

    # 步骤 4：加载名称映射
    name_map = {}
    if cfg["names"] and os.path.exists(cfg["names"]):
        import json
        try:
            with open(cfg["names"], 'r', encoding='utf-8') as f:
                name_map = json.load(f)
        except (OSError, json.JSONDecodeError) as exc:
            print(f"  名称映射不可用，回退到代码显示: {str(exc)[:120]}")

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
            bar_period="W-FRI" if frequency == "W" else None,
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
