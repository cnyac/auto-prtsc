"""写盘前 schema 校验 + 断档护栏 —— 共用低层模块。

供 a/update.py、us/update.py、a/etf_update.py、scripts/tdx/tdx_update.py 在真正写盘之前
调用，校验/清洗"即将写入的新数据"（刚拉取到、尚未与 existing 合并的 DataFrame）。

绝不触碰已在盘的历史数据：存量的额外列（如美股 917 只切片的 entity_id/ticker/
entity_name/gics_sector、ETF 39 只切片的"昨收"）本次不清理——那是需要用户批准、
且要先备份的独立数据修复动作，本模块只负责挡住"以后"再发生同类污染。

---- Schema 校验 ----

行为：
  - 新数据带了 schema 外的列 → 丢弃该列 + 打印/记录告警（不拒绝整批数据，否则会让
    兜底数据源全部失效——现象A的教训是"静默扩列"，不是"多余列本身"，只要不静默、
    丢了就好）
  - 新数据缺少必需列 → 拒绝写入（返回 None），调用方应把这批数据当作失败处理
  - 一律不静默：丢列/拒绝都打印清楚"标的 + 来源 + 列名"

已知例外（A 股个股 13 列 schema 里，5 列不算"必需"）：
  docs/运行护栏.md §8 文档化的 A 股个股 13 列 schema 是 catch_up_update 按日批量写入这一条
  路径产出的完整列集合。但 daily_incremental_update 的快照写入器、update_single_stock
  单只补缺、quarterly_backfill 的区间拉取——这些早已存在、正常运行的写盘路径，
  只产出核心 8 列（日期/开盘/收盘/最高/最低/成交量/成交额/symbol），不产出
  股票代码/振幅/涨跌幅/涨跌额/换手率 这 5 个衍生统计列。如果把这 5 列也当作"必需"，
  会导致上述路径的每一次正常写入都被拒绝——这不是本次闸门要抓的问题（现象A是
  "意外多出未知列"，不是"合法产出的列集合本就比文档少"）。因此本模块把这 5 列标记
  为 known_optional：出现则保留，缺失既不拒绝也不告警。

---- 断档护栏 ----

check_continuity() 复刻 us/update.py 的 _is_continuous_or_overlapping：只校验新旧
数据"衔接处"（库内末日 -> 新数据首日之间是否跨越了未被覆盖的交易日），不校验整段
历史连续性，因此"回填历史中间缺口"（新数据首日 <= 库内末日）永远放行。

这个函数本身无法区分"个股停牌后复牌"与"管道批量故障"——两者在衔接处的表现完全
一致：existing_last 落后、其间市场确有交易日。A 股停牌极常见（长期停牌可达数年），
若把 check_continuity() 的结果直接当拒绝写入的唯一依据，会把大量合法的停牌恢复
误判为断档。evaluate_gap_batch() 用"批次内触发比例"这个额外信号做区分：真实的
管道故障（如 2026-05-14~06-15 那次 Tushare 对上交所静默失败）会让同一批次里一大片
标的同时出现完全相同的缺口，而停牌只会零星命中个别标的。据此：
  - 命中比例/数量达到阈值 -> 判定为系统性故障，整批拒绝 + 大声告警
  - 命中比例低 -> 判定为个别停牌恢复，正常放行（不拒绝，只做可见性日志）
"""
import logging

import pandas as pd

logger = logging.getLogger(__name__)

REL_CLOSE_TOL = 1e-3  # 口径校准容差，与 scripts/tdx/tdx_update.py 的 REL_CLOSE_TOL 保持一致

SCHEMAS = {
    "a_stock": {
        "required": ["日期", "开盘", "收盘", "最高", "最低", "成交量", "成交额", "symbol"],
        "known_optional": ["股票代码", "振幅", "涨跌幅", "涨跌额", "换手率"],
    },
    "a_index_etf": {
        "required": ["日期", "开盘", "收盘", "最高", "最低", "成交量", "成交额", "symbol"],
        "known_optional": [],
    },
    "us_stock": {
        "required": ["date", "open", "high", "low", "close", "volume", "symbol"],
        "known_optional": [],
    },
}


def validate_schema(df, kind, symbol=None, source=None):
    """校验/清洗即将写入的新数据。

    返回值：
      - df 为 None 或空 -> 原样返回（无数据可校验）
      - 存在 schema 外的列 -> 丢弃后返回清洗后的 DataFrame（同时打印告警）
      - 缺少必需列 -> 返回 None（调用方应视为该批写入失败/拒绝）
      - 否则原样返回
    """
    if df is None or len(df) == 0:
        return df
    schema = SCHEMAS[kind]
    allowed = set(schema["required"]) | set(schema["known_optional"])
    who = symbol if symbol else "?"
    if source:
        who = f"{who}(来源={source})"

    extra_cols = [c for c in df.columns if c not in allowed]
    if extra_cols:
        msg = f"[schema:{kind}] {who} 丢弃 schema 外的列 {extra_cols}，已剔除，不落盘"
        try:
            print(f"  [!] {msg}")
        except Exception:
            pass
        logger.warning(msg)
        df = df.drop(columns=extra_cols)

    missing = [c for c in schema["required"] if c not in df.columns]
    if missing:
        msg = f"[schema:{kind}] {who} 缺少必需列 {missing}，拒绝写入"
        try:
            print(f"  [X] {msg}")
        except Exception:
            pass
        logger.error(msg)
        return None

    return df


def check_continuity(existing_last, new_first, market):
    """写盘前断档护栏：新数据首日必须 <= 库内末日的下一个交易日，否则视为断档。

    完全重叠/覆盖（新数据首日 <= 库内末日，即"回填历史中间缺口"）视为正常，交给
    调用方的 dedupe 逻辑处理。只校验衔接处，不校验整段历史连续性。
    """
    if new_first <= existing_last:
        return True
    from trade_cal import missing_sessions
    missed = missing_sessions(existing_last, new_first, market)
    return len(missed) == 0


def evaluate_gap_batch(candidates, market, systemic_threshold=0.1, systemic_floor=1000):
    """对一批"即将写入"的标的做断档护栏批量评估，区分"个别停牌恢复" vs "批量管道故障"。

    candidates: {key: (existing_last, new_first)}
    systemic_threshold: 命中断档护栏的标的占比达到此比例 -> 判定为系统性故障
    systemic_floor: 或命中的绝对数量达到此值 -> 同样判定为系统性故障（占比小但绝对
      数量很大的场景下的兜底）

    两个阈值都是经验值，校准依据（2026-07-29 用 quant_data/slices 实测）：
      - 现象B真实事故命中约 2109/5768 (~36.6%)，10% 门槛留有充分余量。
      - 当前库里 latest_date 明显落后主流簇（很可能是真实停牌/长期停牌）的标的约
        272/5768 (~4.7%)——systemic_floor 必须明显高于这个数，否则同一批次里凑巧
        同时出现的多只停牌恢复会被误判成系统性故障。floor=1000 留了约 3.7 倍余量。
      - 两个阈值都只是启发式，不是精确解——数据量变化（股票池扩容/长期停牌高发期）
        后应重新用 impact_continuity_guard.py 这类只读脚本核实，而不是假设阈值永远适用。

    返回 (gapped_keys: set, is_systemic: bool)。
      - is_systemic=False：gapped_keys 判定为个别停牌恢复，调用方应正常放行写入。
      - is_systemic=True：gapped_keys 判定为批量管道故障，调用方应拒绝这些标的的
        本次写入（记 fail，让 checkpoint/下次运行重试）并大声告警。
    """
    gapped = set()
    for key, (existing_last, new_first) in candidates.items():
        if not check_continuity(existing_last, new_first, market):
            gapped.add(key)
    if not candidates:
        return gapped, False
    frac = len(gapped) / len(candidates)
    is_systemic = len(gapped) >= systemic_floor or frac >= systemic_threshold
    return gapped, is_systemic


def check_price_calibration(existing_df, new_df, date_col="日期", close_col="收盘", tol=REL_CLOSE_TOL):
    """写盘前口径校准护栏：新数据与库内在"同一个日历日期"重叠处的收盘价必须吻合，
    否则判定为复权口径不一致（如误用前复权/后复权源写入不复权库），拒绝写入。

    判定边界（为什么不会误伤真实除权）：
    真实除权改变的是"除权日之后"价格相对于"除权日之前"价格的比例关系——即相邻
    交易日之间的价格变化——不会改写某一个具体历史日期本身的不复权收盘价数值。
    换句话说，同一个交易日的不复权收盘价是历史事实，不论什么时候、用哪个不复权
    数据源去查，结果都必须一致；如果两次查询的是同一天却对不上，只可能是：
    (1) 口径不一致（前复权/后复权 vs 不复权），或 (2) 数据源本身的修正/错误，
    这两种都应该被拒绝，不是本函数要放行的"合法除权跳变"。
    本函数只比对"重叠日期"这一个点，从不比较不同日期之间的价格差，因此结构上
    不可能把"除权造成的相邻日跳变"误判为"口径不一致"。

    复用 scripts/tdx/tdx_update.py::overlap_check_and_merge 的比对方式（同一个相对容差
    REL_CLOSE_TOL=1e-3），但本函数只负责"检查"，不负责合并——merge 语义由各调用方
    自行决定（如 IroncladAShareCrawler 沿用 drop_duplicates(keep='first') 保留旧值）。

    返回 (ok: bool, max_rel_diff: float 或 None)。
      - 无重叠日期 → 无法判断，放行 (True, None)：不能因为没有比对基准就拒绝写入。
      - 有重叠但任一侧收盘价缺失/无法转换为数值 → 视为不可信，拒绝 (False, None)。
      - 有重叠且可比 → 按重叠日期中的最大相对偏差判定。
    """
    if existing_df is None or len(existing_df) == 0 or new_df is None or len(new_df) == 0:
        return True, None
    if date_col not in existing_df.columns or date_col not in new_df.columns:
        return True, None
    if close_col not in existing_df.columns or close_col not in new_df.columns:
        return True, None

    ex = existing_df.set_index(pd.to_datetime(existing_df[date_col]))
    nw = new_df.set_index(pd.to_datetime(new_df[date_col]))
    common = ex.index.intersection(nw.index)
    if len(common) == 0:
        return True, None

    ex_close = pd.to_numeric(ex.loc[common, close_col], errors="coerce")
    nw_close = pd.to_numeric(nw.loc[common, close_col], errors="coerce")
    if ex_close.isna().any() or nw_close.isna().any():
        return False, None

    rel_diff = (ex_close - nw_close).abs() / ex_close.abs().replace(0, pd.NA)
    if rel_diff.isna().any():
        return False, None

    max_diff = float(rel_diff.max())
    return max_diff <= tol, max_diff
