# 形态复盘引擎 — 项目文档

---

# Part 1：AI 阅读版（机器可解析的结构化规格）

## 1.1 项目身份

| 字段 | 值 |
|------|----|
| 项目名 | 形态复盘引擎 |
| 本质 | 本地量化分析工具，K线形态相似度匹配 |
| 用途 | 个人研究与学习，非商业、非云端、非交易 |
| 市场覆盖 | A股（Tushare 数据源）、美股（yfinance 数据源） |
| 运行环境 | Windows 本地，Python 3.x，无需外网（数据更新除外） |

## 1.2 目录结构

```
auto prtsc/
├── launcher.py                   # 统一入口，port 5002，反向代理到 A/US 引擎
├── engine.py                     # 核心算法：向量化相似度匹配 + HTML 报告生成
├── app_base.py                   # Flask app 工厂（A股/美股共用）
├── config.py                     # 环境变量加载（TUSHARE_TOKEN 等）
├── pool_filter.py                # 股票池筛选引擎（四层漏斗）
├── etf_extractor.py              # ETF 成分权重查询
├── etf_weight_monitor.py         # ETF 权重每日监控、异常检测、报告生成
├── error_messages.py             # 统一错误提示
├── update_all.py                 # 一键更新 A股 + 美股
├── scheduler.py                  # 定时任务调度
├── gap_fill.py                   # 数据缺口补填
├── clean.py                      # 数据清洗工具
├── build_package.py              # 打包工具
├── run_engine.py                 # 命令行引擎入口
│
├── a/                            # A股子系统
│   ├── app.py                    # Flask 服务，port 5000
│   ├── build_universe.py         # 全量爬取 → slices/ + A_Share_Universe.parquet
│   ├── build.py                  # 宽表构建（from-universe 或 akshare 直拉）
│   ├── update.py                 # 增量更新（DuckDB 批量查切片）
│   ├── crawl_index.py            # 指数数据爬取
│   ├── crawl_csi_industry.py     # 中证行业数据
│   ├── refine_pool.py            # 股票池二次过滤
│   ├── retry_failed.py           # 失败切片重试
│   ├── fix_volume_units.py       # 成交额单位修正
│   ├── stock_pool_filtered.json  # 运算池（~1125只）
│   ├── A_Share_Daily_Close_Wide.parquet   # 收盘价宽表（主矩阵）
│   ├── A_Share_Daily_Amount_Wide.parquet  # 成交额宽表（可选维度）
│   └── 报告/                     # HTML 报告输出目录
│
├── us/                           # 美股子系统
│   ├── app.py                    # Flask 服务，port 5001
│   ├── build_universe.py         # 全量爬取 → us/slices/ + US_Universe.parquet
│   ├── build.py                  # 宽表构建
│   ├── update.py                 # 增量更新（yfinance 优先）
│   ├── build_universe.py         # 罗素1000全量爬取
│   └── stock_pool_filtered.json  # 运算池（~866只）
│
├── quant_data/                   # 数据存储根目录（不入 git）
│   ├── slices/                   # A股切片（每只一个 parquet，~5455 个）
│   ├── us/slices/                # 美股切片（~937 个）
│   ├── A_Share_Universe.parquet  # A股全市场合并（~663 MB）
│   ├── us/US_Universe.parquet    # 美股全市场合并
│   └── etf_weights/              # ETF 权重日表（每只 ETF 一个 parquet，按日追加）
│
├── etf_weight_reports/           # ETF 权重报告输出目录（不入 git）
│
└── docs/                         # 项目文档（本文件所在位置）
```

## 1.3 数据管线规格

### A股管线

```
Tushare pro_bar()
    ↓ build_universe.py --update
quant_data/slices/{symbol}.parquet     每只股票完整历史，断点续传
    ↓ DuckDB read_parquet('*.parquet') + SQL 窗口函数
quant_data/A_Share_Universe.parquet   全市场合并 + MA20/MA60 预计算
    ↓ pool_filter.py --market A        四层漏斗（见 1.4 节）
a/stock_pool_filtered.json            ~1125只运算池
    ↓ build.py --from-universe         DuckDB 批量切片读取 + pivot
a/A_Share_Daily_Close_Wide.parquet    形状 (T, N)，T≈3963天，N≈1125只
```

### 美股管线

```
yfinance（优先）→ akshare/Sina（降级）
    ↓ us/build_universe.py
quant_data/us/slices/{symbol}.parquet
    ↓ DuckDB
quant_data/us/US_Universe.parquet
    ↓ pool_filter.py --market US
us/stock_pool_filtered.json           ~866只（罗素1000过滤）
    ↓ us/build.py
us/US_Daily_Close_Wide.parquet        形状 (T, N)，T≈4109天，N≈866只
```

## 1.4 股票池筛选阈值

### A股（pool_filter.py）

| 层 | 条件 | 阈值 |
|----|------|------|
| L1 | 非ST | — |
| L2 | 近20日均成交额 | ≥5000万元 |
| L3 | 总市值 | ≥50亿元 |
| L3 | 流通市值 | ≥30亿元 |
| ETF豁免 | 一线宽基权重 | ≥0.5%（510050/510300）|
| ETF豁免 | 二线宽基权重 | ≥2.0%（510500/159915）|

### 美股（pool_filter.py）

| 条件 | 阈值 |
|------|------|
| 股价 | ≥$5 |
| 近20日均成交额 | ≥$5000万 |
| 近20日均成交量 | ≥10万股 |
| 总市值 | ≥$20亿 |

## 1.5 核心算法规格（engine.py）

### 相似度计算

```python
# 归一化方式：Min-Max，对每个滑窗独立归一化
norm = (window - min) / (max - min + 1e-9)

# 价格距离（必选）
dist_price = sqrt(sum((norm_window - norm_target)^2))

# 成交额距离（可选，log1p 后归一化）
dist_vol = sqrt(sum((norm_log_vol_w - norm_log_vol_t)^2))

# MA偏离率距离（可选，5条均线平均）
dist_ma = mean([sqrt(sum((norm_ma_k_w - norm_ma_k_t)^2)) for k in [5,10,20,30,60]])

# 加权综合距离
dist = sqrt(w_p * dist_price^2 + w_vol * dist_vol^2 + w_ma * dist_ma^2)

# 相似度得分 [0, 100]
similarity = clip((1 - dist / sqrt(L)) * 100, 0, 100)
```

### 权重方案（四档）

| 模式 | w_price | w_vol | w_ma |
|------|---------|-------|------|
| 纯价格匹配 | 1.0 | 0.0 | 0.0 |
| 成交额加权 | 0.7 | 0.3 | 0.0 |
| 均线偏离率加权 | 0.8 | 0.0 | 0.2 |
| 成交额+均线加权 | 0.6 | 0.25 | 0.15 |

### 去重（NMS）

- 每只股票内：禁区半径 = `window_len // 2`
- 每只股票最多保留 5 个不重叠的命中位置
- 全市场最终输出：Top 20（按相似度降序）
- 过滤条件：命中窗口结束后至少还有 2 个交易日（避免结束边界）

### 形态长度

- 范围：`length_range = (min_len, max_len)`，默认 `(9, 12)`
- 约束：min ≥ 2，max ≤ 60
- 多长度遍历：对范围内每个 L 独立匹配，汇总后取全局 Top 20

## 1.6 Web 服务接口

### launcher.py（port 5002）

| 路由 | 方法 | 说明 |
|------|------|------|
| `/` | GET | 主控面板 HTML |
| `/api/proxy/<market>/<path>` | GET/POST | 透传到 A(5000)/US(5001) |
| `/api/proxy/report/<market>/<filename>` | GET | 报告文件代理 |
| `/api/heartbeat` | POST | 前端心跳（30s 无心跳自动关闭） |

### app_base.py 通用路由（两市场共用）

| 路由 | 方法 | 说明 |
|------|------|------|
| `/api/pool` | GET/POST | 读写股票池 |
| `/api/search` | GET | 搜索股票（`?q=`）|
| `/api/run` | POST | 触发形态匹配运算 |
| `/api/reports` | GET | 列出报告文件 |
| `/api/build` | POST | 触发宽表重建 |
| `/api/update` | POST | 触发增量更新 |
| `/report/<filename>` | GET | 提供报告文件 |

### /api/run 请求体

```json
{
  "code": "000001",
  "length_min": 9,
  "length_max": 12,
  "use_volume": false,
  "use_ma": false
}
```

## 1.7 数据源优先级

| 市场 | 优先级 | 数据源 | 凭证环境变量 |
|------|--------|--------|-------------|
| A股 | 1（必选） | Tushare | `TUSHARE_TOKEN` |
| 美股 | 1 | yfinance | 无需凭证 |
| 美股 | 2（降级） | akshare/Sina | 无需凭证 |
| 美股 | 可选 | xfinlink | `XFINLINK_API_KEY` |
| 美股 | 可选 | tushare us_daily | `TUSHARE_TOKEN` |

凭证从 `.env` 文件加载，格式见 `.env.example`。

## 1.8 ETF 权重监控规格

### 触发时机

| 任务 | 触发时间 | 触发条件 |
|------|----------|----------|
| 日报 | 每个工作日 17:30 | A股收盘后，随 launcher.py 自动运行 |
| 周报 | 每周五 17:30 | 在日报基础上额外生成 |

### 数据时差对齐

日报同时包含两部分：
- **A股**：当日（T日）各 ETF 前10权重及变动
- **美股**：前一交易日（T-1日）各 ETF 前10权重及变动

原因：美股收盘时间（北京时间次日凌晨）晚于报告生成时间，T-1日是可用的最新美股数据。

### 存储结构

```
quant_data/etf_weights/
├── A_510050.parquet   # 每只ETF一个文件
├── A_510300.parquet
├── US_SPY.parquet
└── ...
```

列：`date (str YYYYMMDD)`, `rank (int 1~10)`, `code`, `name`, `weight (float %)`

### 异常检测规则

| 类型 | 条件 | 严重级别 |
|------|------|---------|
| 权重大幅变动 | 单日绝对变动 ≥ 1.5ppt | medium（≥3.0ppt 为 high）|
| 排名大幅变动 | 排名变动 ≥ 3 位 | medium |
| 新进前10 | 前日不在前10，今日进入 | medium |
| 退出前10 | 前日在前10，今日退出 | medium |

### 数据源

- A股 ETF：东方财富 PCF 接口（主）→ akshare 季报（兜底）
- 美股 ETF：FMP API（主）→ yfinance（兜底）

### 报告输出

```
etf_weight_reports/
├── etf_daily_20260510.html     # 日报
└── etf_weekly_20260510.html    # 周报（周五额外生成）
```

## 1.9 关键约束与禁区

- **不允许**篡改、平滑或伪造原始数据
- **不允许**在未获确认前切换数据源
- 形态长度上限硬编码为 60（防止过拟合）
- 宽表修改前必须检查 launcher.py 前端是否同步
- ETF 权重监控不做推送/邮件集成，不做 Web UI，仅输出本地 HTML

---

# Part 2：使用者阅读版

## 这是什么

一个跑在你电脑上的量化复盘工具。核心功能是：

> 选一只股票的最近几根K线，在全市场（A股约1100只 / 美股约860只）历史数据里，找走势最像的历史片段。

生成一份本地 HTML 报告，左边是你的目标形态，右边是历史相似案例，带K线图、成交量、均线，可以下载存档。

---

## 快速启动

### 第一次使用（全量初始化）

```bash
# 1. 配置凭证（必须）
cp .env.example .env
# 编辑 .env，填入你的 TUSHARE_TOKEN

# 2. 爬取 A 股全市场（耗时较长，约数小时）
python a/build_universe.py

# 3. 生成运算池
python pool_filter.py --market A

# 4. 构建宽表
python a/build.py --from-universe

# 5.（可选）美股同理
python us/build_universe.py
python pool_filter.py --market US
python us/build.py --from-universe
```

### 日常使用

```bash
# 启动
python launcher.py
# 浏览器打开 http://127.0.0.1:5002

# 日常数据更新（每天收盘后）
python update_all.py
```

---

## 界面操作

1. 在"形态匹配运算"面板选择市场（A股 / 美股）
2. 搜索并选择目标股票
3. 拖动滑块设置形态长度（默认9~12根K线，最长60根）
4. 可选：勾选"成交额加权"或"均线偏离率加权"
5. 点击"运行"，等待计算完成（数秒内）
6. 点击报告链接，在浏览器中查看结果

---

## 报告说明

报告是一个独立 HTML 文件，存放在 `a/报告/` 或 `us/报告/` 目录。

- **左侧**：目标形态（当前股票最近 N 根K线，黄色高亮区）
- **右侧**：历史相似片段（可在下方列表中点击切换，按相似度排序）
- **相似度分数**：0~100%，通常 ≥85% 才有参考价值
- **"存图(ZIP)"**：批量导出所有图表为 PNG
- **"存档网页"**：保存为离线可用的单文件 HTML

---

## 匹配模式说明

| 模式 | 适用场景 |
|------|---------|
| 纯价格匹配（默认） | 只看K线形状，速度最快 |
| 成交额加权 | 想找量价配合相似的历史案例 |
| 均线偏离率加权 | 关注均线位置（超买/超卖状态） |
| 成交额+均线加权 | 最严格，计算稍慢 |

---

## ETF 权重监控

`launcher.py` 启动后，每个工作日 17:30 自动采集主流 ETF 前10大权重股数据，与前一日对比，生成 HTML 日报；每周五额外生成周报。

**报告位置：** `etf_weight_reports/` 目录

**报告内容：**
- A股各 ETF 当日前10权重及变动（含异常标注）
- 美股各 ETF 前一交易日前10权重及变动
- 周报：本周各 ETF 权重变化趋势表

报告自动生成，无需手动操作。

---

## 数据更新说明

每天收盘后运行一次 `python update_all.py` 即可。

脚本会：
1. 从 Tushare 拉取 A股今日数据，追加到各只股票的切片文件
2. 从 yfinance 拉取美股今日数据（如失败自动降级）
3. 重建宽表（约1~2分钟）

**注意**：不要在交易日9:30~15:00之间更新，Tushare 当日数据未收盘。

---

## 常见问题

**Q：启动报错"缺少数据文件"**
A：需要先运行初始化流程（`build_universe.py` → `pool_filter.py` → `build.py`）。首次运行耗时较长。

**Q：形态长度该设多少？**
A：一般用默认的 9~12。太短（<5根）噪音大，太长（>30根）过拟合，找不到相似案例。

**Q：结果全是同一只股票的不同时期**
A：正常现象，说明该股走势有自相关性。可以将该股从结果中过滤，关注其他股票的案例。

**Q：相似度都很低（<70%）**
A：可能是当前形态较为独特，或形态长度偏长。尝试缩短长度，或换用纯价格匹配模式。

**Q：运行后没有生成报告**
A：检查 `a/报告/` 目录是否有新文件，或查看终端日志报错信息。

---

## 文件说明速查

| 文件/目录 | 说明 |
|-----------|------|
| `.env` | 凭证配置（不入 git） |
| `quant_data/` | 所有本地数据（不入 git） |
| `a/stock_pool_filtered.json` | A股运算池（可手动编辑增删个股） |
| `a/报告/` | A股形态匹配报告输出目录 |
| `us/报告/` | 美股形态匹配报告输出目录 |
| `etf_weight_reports/` | ETF 权重日报/周报输出目录 |
| `quant_data/etf_weights/` | ETF 权重历史日表（parquet，按日累积） |
| `scheduler.log` | 定时任务日志 |

---

## 注意事项

- 本工具仅供个人研究，不构成投资建议
- 历史相似形态不代表未来走势必然重演
- 请遵守 Tushare 的使用条款，不要频繁批量拉取数据
