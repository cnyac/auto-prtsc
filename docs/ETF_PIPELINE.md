# A 股 ETF 数据管道（auto-prtsc 侧）

> 创建时间：2026-05-20
> 服务对象：姊妹项目 `D:\git\etf_cc`（量价分析自动化）
> 与现有 auto-prtsc 主业务（形态匹配）**完全隔离**，不影响个股/指数管道运行。

---

## 一、为什么单建一套

- auto-prtsc 原生池 (`stock_pool_filtered.json`) 是个股，不含 ETF
- ETF 接口与个股不同（Tushare `fund_daily` vs `daily`），且 etf_cc 的池子由 etf_cc 维护
- 不污染现有 `quant_data/slices/`、`A_Share_Universe.parquet`、宽表

## 二、目录与文件

```
auto-prtsc/
├── a/
│   ├── etf_fetchers.py                    # 三源取数
│   ├── etf_update.py                      # 池更新入口
│   ├── etf_build.py                       # 宽表重建
│   ├── A_Share_ETF_Daily_Close_Wide.parquet         # 收盘宽表 (date × code)
│   ├── A_Share_ETF_Daily_Close_Wide_Detail.parquet  # long-format OHLCV
│   └── A_Share_ETF_Daily_Close_Wide_Names.json      # code → 中文名
├── etf_data_api.py                        # etf_cc 唯一外部 API
└── quant_data/
    ├── etf_slices/<code>.parquet          # 隔离的 ETF 切片
    ├── etf_slice_manifest.json
    ├── etf_dlq.jsonl                      # 失败明细（追加）
    └── etf_update_summary_<ts>.json       # 单次运行汇总

etf_cc/
└── config/pool_a.yaml                     # 池配置（单一来源，本项目读取）
```

## 三、数据源与单位

| 源 | 接口 | vol 原 | amount 原 | 转换 |
|---|---|---|---|---|
| Tushare（主）| `pro.fund_daily` | 手 | 千元 | ×100 / ×1000 |
| 腾讯（备）| `qt.gtimg.cn` | 手 | 万元 | ×100 / ×10000 |
| akshare（兜底）| `fund_etf_hist_em` | 手 | 元 | ×100 / 不变 |

写入切片前在 `etf_fetchers.py` 内部转换；切片中字段统一为：成交量=股，成交额=元。

## 四、入口命令

```bash
# 首次（必须）：从 2010-01-01 全量回填全池
python a/etf_update.py --full-backfill

# 之后日常增量（仅缺口+尾部）
python a/etf_update.py

# 单只
python a/etf_update.py --single SH510050

# 切片更新完后，按需重建宽表
python a/etf_build.py
```

## 五、隔离边界（不要做的事）

1. **不要**把 ETF 切片合并进 `A_Share_Universe.parquet` 或 `A_Share_Daily_Close_Wide.parquet`
2. **不要**把 ETF 加进 `stock_pool_filtered.json`
3. **不要**让 `update_all.py` / `scheduler.py` 调 `etf_update` —— ETF 更新由 etf_cc 项目自行触发
4. **不要**修改 fetchers 里的单位转换 —— 与 `a/DATA_SOURCE_UNITS.md` 已对齐

如果未来要纳入统一调度，应该新增一条独立 cron，不要塞进现有 A 股个股流程。

## 六、etf_cc 调用契约

etf_cc 通过 `import etf_data_api as api` 调用，不直接读切片。

| 函数 | 用途 |
|---|---|
| `get_a_etf_ohlcv(codes, start, end)` | 区间 OHLCV |
| `get_a_etf_realtime(codes)` | 当日快照（腾讯） |
| `run_a_etf_daily_update()` | 触发池更新 |
| `get_us_ohlcv(codes, start, end)` | 美股区间（复用现有切片） |
| `get_a_etf_pool_names()` / `get_us_names()` | 名称映射 |

**改这些签名前**请先确认 `D:\git\etf_cc\src\` 的调用方仍能跑。

## 七、美股侧说明

美股 etf_cc 池所需的 high/low/volume 数据，**已经由现有切片** (`quant_data/us/slices/<code>.parquet`) 和 Detail 宽表 (`us/US_Daily_Close_Wide_Detail.parquet`) 完整提供。不需要为美股建独立 ETF 管道，也不需要新增 high/low wide pivot。
