# ETF 数据管道与外部 Python 接口

A 股 ETF 切片为 `etf_cc` / `mark_cc` 提供数据，与个股和指数管道隔离。
外部入口保留在根目录 `etf_data_api.py`，内部共享模块归入 `sonetto/`。

## 当前文件与数据

| 路径 | 用途 |
| --- | --- |
| `a/etf_fetchers.py` | Tushare 历史、腾讯快照、AKShare 历史兜底及单位转换 |
| `a/etf_update.py` | 池内标的缺口 / 尾部更新、全量回填 |
| `etf_data_api.py` | A 股 ETF / 美股区间数据、更新触发及名称读取 |
| `data/quant_data/etf_slices/<code>.parquet` | A 股 ETF 独立切片 |
| `data/quant_data/etf_slice_manifest.json` | ETF 历史日期范围 |
| `data/quant_data/etf_dlq.jsonl` | 更新失败明细 |
| `data/quant_data/etf_update_summary_<ts>.json` | 单次汇总 |
| `data/quant_data/us/slices/<code>.parquet` | 美股复用现有切片 |

ETF 不混入个股池或个股宽表。当前接口直接读切片，不依赖 ETF 宽表重建。
旧 `a/etf_build.py` 与默认库 Universe 长表已经退役。

## 单位

权威定义见 [数据口径](数据口径.md)，切片中 A 股 ETF 成交量为股、成交额为元。

| 来源 | 成交量转换 | 成交额转换 |
| --- | --- | --- |
| Tushare `fund_daily` | 手 × 100 | 千元 × 1000 |
| 腾讯快照 | 手 × 100 | 万元 × 10000 |
| AKShare ETF 历史 | 手 × 100 | 元，原值 |

美股成交量为股；公开接口的 amount 列可为空，不猜测生成成交额。

## 更新命令

在主项目目录运行：

```powershell
python a/etf_update.py
python a/etf_update.py --single SH510050
python a/etf_update.py --full-backfill
```

默认池路径为 `D:\git\etf_cc\config\pool_a.yaml`。外部调用应显式传自己的池路径，避免误更新另一项目的池。
此管道不会重建个股宽表。网页虽保留 ETF 更新接口，客户 TDX_ONLY / READONLY 模式不允许 ETF 全池更新。

## 保持兼容的 7 个函数

| 函数 | 返回 / 用途 |
| --- | --- |
| `get_a_etf_ohlcv(codes, start_date, end_date)` | DataFrame：date/code/open/close/high/low/volume/amount |
| `get_a_etf_realtime(codes)` | 腾讯快照 `{code: dict或None}` |
| `run_a_etf_daily_update(pool_path=None, full_backfill=False)` | ETF 更新汇总 dict |
| `get_us_ohlcv(codes, start_date, end_date)` | 同列结构的美股 DataFrame；amount 可为空 |
| `run_us_single_update(code)` | 单只美股更新，返回 bool |
| `get_a_etf_pool_names(pool_path=None)` | `{code: name}` |
| `get_us_names()` | 美股名称映射 |

区间边界包含起止日。缺数据的标的不出现在区间结果中；空结果仍保留列结构。

`etf_cc` 当前还直接使用 `us.update._download_via_akshare` / `_merge_to_slices`，以及根 `config` 和 `trade_cal`。
这些现有依赖必须保持兼容；不能仅凭「唯一公开入口」的描述移动或删除它们。
