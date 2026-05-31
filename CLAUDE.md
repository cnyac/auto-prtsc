# CLAUDE.md

Behavioral guidelines to reduce common LLM coding mistakes.

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

## 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them - don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.
- 对于金融数据尤其是 A 股相关数据，优先检查 Tushare 可用性并从环境变量读取凭证。

## 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

## 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it - don't delete it.

When your changes create orphans:
- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

## 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:
```
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

Strong success criteria let you loop independently. Weak criteria ("make it work") require constant clarification.

## 5. Data Sources and Credentials Priority
**Always respect user's paid and pre-configured resources first.**

### Credentials Handling
- Before suggesting or using any API key, token, or secret, **always first read from environment variables**.
- Use `os.getenv()` / `os.environ.get()` (Python) 或等价方式优先读取。
- 绝不要让我手动输入或让你“帮我找” token。
- 如果环境变量中没有对应值，再明确告诉我缺少哪个变量。

### A 股及相关数据源优先级（最高优先）
对于以下内容，必须**严格优先使用我已付费的 Tushare**：
- A 股个股数据（行情、基本面、财务等）
- A 股 ETF 数据
- A 股指数（上证、深证、中证等）数据
- 港股通、沪深股通相关 A 股数据

**优先级顺序：**
1. **Tushare**（最高优先，已付费，必须首选）
2. 仅当用户明确要求或其他原因无法使用 Tushare 时，才考虑其他数据源
3. 绝不要主动推荐免费的 akshare、baostock、yfinance 等替代方案，除非我明确指示

在使用 Tushare 时：
- 默认使用 `pro_bar()`、`pro_api()` 等正式接口
- 优先使用 token 从环境变量 `TUSHARE_TOKEN` 读取
- 遇到限频、字段缺失等问题时，先报告，不要擅自切换数据源

**如果不确定数据源是否可用，先问我，不要自行决定。**

## 6. Project Core Objective（最高优先级指导原则）

**本项目唯一核心目标：**
创建一个**完全本地部署、依托本地数据库**的量化分析工具。其主要功能是：

- 对用户**选定的行情区间数据**（K线、成交量、价格序列等）
- 与**经过筛选的数据池**中的历史数据
- 进行**相似度匹配**，找出历史上走势最相似的参考案例

这个工具仅用于**个人研究和学习**，**不用于云端部署、不用于销售、不用于任何商业用途**。

### 关键原则（必须严格遵守）

1. **数据真实性是绝对第一优先级**
   - 所有涉及数据的操作（获取、清洗、入库、调整、标准化）必须以**真实性、准确性**为最高准则。
   - 绝不允许为了“方便”或“看起来好看”而篡改、平滑或伪造原始数据。
   - 任何可能污染数据库的行为都必须事先警示并获得确认。

2. **多数据源处理规范**
   - 当存在多个备用数据源（Tushare 为最高优先，其次其他来源）时：
     - 必须明确识别不同数据源之间的**单位、复权方式、频率、时区、字段定义差异**。
     - 在进行任何数据合并、对比或入库前，**优先做好标准化和单位统一**。
     - 标准化过程必须可追溯、可回滚，并记录转换逻辑。

3. **对项目负责人的指导态度**
   - 项目负责人是第一次系统性制作此类量化工具。
   - 对于任何**量化计算方法上的错误、常识性偏差、知识性漏洞、潜在风险或不合理假设**，请**大胆、直接、明确地指出**，不要委婉、不要隐瞒、不要迎合。
   - 可以直接说：“这个做法有问题，原因如下……” 或 “这是一个常见误区，建议改为……”

4. **保持项目方向不偏移**
   - 任何功能实现、代码架构、方案选择，都必须服务于“**本地数据库 + 区间相似度匹配**”这一核心目标。
   - 不要添加与核心目标无关的“可能有用”的功能（例如云同步、Web 可视化、自动化交易等），除非我明确提出。
   - 优先保证**核心功能的稳定性和数据准确性**，而不是追求代码优雅或扩展性。

**任何时候，如果我的需求或建议偏离了上述核心目标，请立即提醒我。**

## 8. 指数切片数据规范（index_slices/）

### 文件格式
- 路径：`quant_data/index_slices/{symbol}.parquet`
- SH/SZ 格式：`sh000001`、`sz399006`（6位数字代码加前缀）
- CNI 国证格式：`980018.CNI`（直接用 ts_code 作文件名）

### 数据来源与单位
- **历史数据**：全部来自 Tushare `index_daily`，vol 和 amount **不做单位转换**，原样存入
- **增量更新**（`a/update.py`）：优先 `rt_idx_k`，失败回退 `index_daily`，两路**均不乘 ×100 / ×1000**，与历史保持同一单位
- **成交量字段**：存储的是 Tushare 原始 vol（手），不是股数

### 成交量兜底规则
- 历史 `成交量=0` 的行（akshare 来源遗留），已用同行 `成交额` 值填充
- SH/SZ 665 只指数已于 2026-05-11 全量用 Tushare `index_daily` 回填，数据完整

### CNI 国证指数追踪
- `a/update.py` 的 `index_daily` fallback 已支持非 sh/sz 格式：文件名即 ts_code
- 已纳入 16 只主流国证行业指数（980016~980112.CNI），日常 `python a/update.py` 自动更新

## 7. Claude Code 运行环境约束（必读）

### 项目根目录
- **主项目目录**：`D:\git\auto prtsc\`
- **工作树路径**（`.claude\worktrees\...`）与主目录**不共享数据**，切勿在工作树路径运行更新脚本
- 所有数据文件（`quant_data/`、`.env`、宽表）均在主项目目录

### 运行脚本的正确方式
- **必须使用前台 PowerShell 工具**，不要使用 Monitor 或 run_in_background 运行 Python 更新脚本
- 原因：Monitor 和后台任务均通过 `/usr/bin/bash` 执行，PowerShell 语法（`$env:`、Windows 路径、`*>` 重定向）在 bash 中不工作，导致脚本静默失败、无任何输出
- 正确示例：
  ```
  PowerShell工具: $env:PYTHONIOENCODING = "utf-8" ; Set-Location "D:\git\auto prtsc" ; python update_all.py --market A
  timeout: 600000
  ```

### 数据更新注意事项
- 运行更新前，先确认 `D:\git\auto prtsc\.env` 中有有效的 `TUSHARE_TOKEN`
- 如果在错误路径（工作树）运行，Tushare 会报 `api init error`（找不到 `.env`），并非 token 失效
- 切片数据在 `D:\git\auto prtsc\quant_data\slices\`（约 5768 个），宽表在 `D:\git\auto prtsc\a\A_Share_Daily_Close_Wide.parquet`

## 8. ETF 权重监控功能目标

**功能定位：**
在现有 ETF 权重获取功能基础上衍生，新增每日自动化监控模块，独立于形态匹配主功能运行。

**核心目标：**
- 每日自动采集 A 股和美股市场主流 ETF 前 10 大权重股的权重数值并入库
- 生成**周报**和**月报**，回顾各 ETF 权重变化趋势

**本地数据存储：**
- 为每只被追踪的 ETF 单独建立权重日表，按日追加，记录该 ETF 当日前 10 大成分股及其权重
- 存储格式与现有体系一致（parquet），不依赖云端

**报告节奏：**
- 每周最后一个交易日（通常为周五）生成**周报**，回顾本周各 ETF 权重变化趋势
- 每月最后一个交易日生成**月报**，回顾本月各 ETF 权重变化趋势
- 无日报（ETF 持仓调整频率为季度级，日报意义不大）

**A 股与美股时差对齐规则（数据采集层）：**
- 采集在 A 股收盘后触发（每日 17:30）
- A 股数据取**当日**（T 日）；美股数据取**前一交易日**（T-1 日），因为美股收盘时间晚于采集触发时间

**实现约束：**
1. **数据源**：A 股 ETF 权重优先使用东方财富 EM PCF，兜底使用 akshare 季报；美股使用 yfinance
2. **报告**：输出为本地 HTML 文件，与现有报告风格一致；不做邮件/推送等外部集成，除非明确要求
3. **复用**：优先复用现有 ETF 相关代码，不重复造轮子

## 9. 单只更新机制（匹配前置 hook）

每次用户触发形态匹配前，系统自动对目标股票运行单只更新（`update_single_stock_us` / `update_single_stock`）。

### 检测与补齐逻辑

1. **历史缺口扫描**（`_find_gap_start`，位于 `us/update.py`）
   - 扫描切片中最近 365 天的数据，逐对相邻数据点调用 `missing_sessions(d1, d2, market)`
   - 使用 `trade_cal.py` 封装的 `exchange-calendars` 库精确判断（A股：XSHG，美股：XNYS）
   - 返回第一个缺失交易日作为补齐起点；无缺口返回 None
   - **节假日、调休、周末均不误报**，365 天窗口外由季度全量回填兜底

2. **尾部补齐**
   - 若切片最新日期 < 今日目标交易日，将 `latest + 1` 也纳入补齐起点

3. **合并一次拉取**
   - 取历史缺口起点与尾部起点中较早的，从该日期到今日一次性拉取，数据源只返回实际交易日数据

4. **写入**：concat + drop_duplicates + sort → 原子写入（.tmp 文件替换）

### 性能
- 无缺口时：< 5ms（纯内存计算）
- 有缺口时：+2~10 秒（一次 API 拉取，补完后下次跳过）

### 交易日历工具
- 文件：`trade_cal.py`（项目根目录）
- 依赖：`exchange-calendars`（pip 安装）
- 接口：`missing_sessions(d1, d2, market)` / `is_trading_day(date, market)`
- 日历对象模块级单例缓存，无文件 IO

## 10. 美股池与周线匹配

### 美股股票池
- 配置文件：`us/stock_pool_filtered.json`（**914 只**，2026-05-18 扩池）
- 罗素 1000 + 大宗商品（`BZ=F` / `GC=F` / `GLD`）+ 主流指数 ETF + yfinance 原生指数
- 主流 ETF 涵盖：宽基（`SPY` / `QQQ` / `IWM` / `RSP` / `DIA` / `VTI` / `VOO` / `EFA` / `EEM`）、SPDR 行业（`XLE` / `XLF` / `XLK` / `XLV` / `XLY` / `XLP` / `XLI` / `XLU` / `XLB` / `XLRE` / `XLC`）、债券（`TLT` / `IEF` / `SHY` / `HYG` / `LQD`）、商品（`SLV` / `GDX` / `UNG` / `DBA` / `USO` / `UUP`）、主题（`SOXX` / `SMH` / `ARKK` / `KWEB` / `XBI` / `ITA` / `VIXY` / `IBIT` / `ETHA`）
- yfinance 原生指数：`^GSPC` / `^DJI` / `^IXIC` / `^RUT` / `^VIX` / `^TNX`（前缀 `^` 直接作 ticker，update.py 不做大小写或符号转换）
- 中文名映射：池子 JSON 的 `name` 字段已为用户清单 + ETF 写入中文名，`build_from_universe()` 重建宽表时从 pool 同步生成 `US_Daily_Close_Wide_Names.json`，引擎报告会显示中文名
- **注意**：`XAUUSD=X` 在当前 yfinance 版本已不可用（404），不要使用

### 周线宽表
- 美股：`us/US_Weekly_Close_Wide.parquet`（854 周 × 915 列）
- A 股：`a/A_Share_Weekly_Close_Wide.parquet`（854 周 × 817 列）
- 生成方式：从对应日线宽表做 `df.resample('W-FRI').last().ffill().fillna(0)`
- 美股：`build_weekly_from_daily()`（位于 `us/build.py`），每次重建日线宽表时自动同步
- A 股：暂无封装，已用 `pd.read_parquet → resample → to_parquet` 一次性生成；日线宽表重建后需手动重跑这条命令
- **局限**：周线宽表只含收盘价（不含 OHLCV 详情），适合周线收盘形态匹配，不适合周 K 线 OHLC 形态分析。若需周 K 线 OHLC，需从 `quant_data/slices/` 切片层重新聚合（open=周一开盘 / high=本周最大 / low=本周最小 / close=周五收盘）

### 周线匹配
- 前端：匹配参数区有「日线 / 周线」单选按钮
- 请求体：`frequency: 'D'`（默认）或 `'W'`
- 后端（`app_base.py`）：`frequency='W'` 时切换到 `weekly_parquet_file`，并对目标股票的日线数据做 `resample('W-FRI').last()` 降采样后再送入引擎
- `AppConfig` 新增可选参数 `weekly_parquet_file`，目前仅美股引擎（`us/app.py`）配置了此项

## 11. 维护脚本（scripts/）

一次性或应急使用的工具脚本，**不参与日常更新流程**。

### 数据诊断

**`scripts/check_volume_units.py`**
扫描所有切片，按成交量中位数排序，找出数量级异常（疑似单位错误）的文件。
```bash
python scripts/check_volume_units.py
```

### 数据修复（Tushare 重拉）

**背景**：2026-05 发现 `a/update.py` 中 baostock 路径存在错误的 `×100`（vol）和 `×1000`（amount）乘法，导致 baostock 兜底写入的切片成交量/成交额 100×/1000× 偏大。代码 bug 已在 `a/update.py` 修复（3 处），历史数据通过以下脚本全量重拉修复。

**`scripts/refetch_stocks_from_tushare.py`**
扫描 `quant_data/slices/` 中有成交量突变（相邻行比值 >50×，排除 <1 的近零值）的切片，从 Tushare `pro.daily()` 全量重拉并覆盖写入（vol×100 手→股，amount×1000 千元→元），保留原切片的 `振幅`/`换手率`/`symbol` 等 Tushare 不提供的列。
```bash
python scripts/refetch_stocks_from_tushare.py            # 实际重拉
python scripts/refetch_stocks_from_tushare.py --dry-run  # 只列出受影响文件
```
- 2026-05-16 已运行：1851 成功，14 失败（均为退市股，不在股票池内）
- 重拉后宽表需重建：`python a/build.py --from-universe`

**`scripts/refetch_index_from_tushare.py`**
扫描 `quant_data/index_slices/` 中有突变的指数切片，从 Tushare `index_daily` 逐年重拉（vol/amount 原样存入，不做单位转换，符合第 8 节指数规范）。
```bash
python scripts/refetch_index_from_tushare.py             # 实际重拉
python scripts/refetch_index_from_tushare.py --dry-run   # 只列出受影响文件
```
- 2026-05-11 已运行：74 只 SH/SZ 指数全部成功

### 注意事项
- 突变检测阈值 50× 会将部分**合理的市场事件**（停牌复牌、重大公告爆量等）误报为异常，属正常现象，无需处理
- 上述脚本均依赖 `TUSHARE_TOKEN` 环境变量（从 `.env` 读取），运行前确认 token 有效

### 美股池扩展（一次性增量）

**`scripts/add_us_etf_index.py`**
向美股 `stock_pool_filtered.json` 增量补充指数 / ETF / 个股，并写入中文 / 英文公司名。
- 内置 `ADD_LIST`（新增 ticker 清单）与 `NAME_OVERRIDES`（code → 中文 / 英文公司名）
- 对池中**不存在**的 ticker 逐个调用 `update_single_stock_us(ticker)` 拉历史；成功的入池，失败的打印清单不入池
- 对池中**已存在**的 ticker 应用 `NAME_OVERRIDES` 中的名字覆盖（中文名）
- 完成后需手动重建宽表：`python us/build.py --from-universe --pool us/stock_pool_filtered.json`
```bash
python scripts/add_us_etf_index.py
```
- 2026-05-18 已运行：45 只新增全部成功（含 6 只 `^` 前缀原生指数），池子 869 → 914；34 只已有 ticker 应用中文名
- 后续若需追加 ticker：编辑脚本顶部 `ADD_LIST` / `NAME_OVERRIDES` 再次运行即可（已存在的不会重复拉）

## 12. 日内匹配的市场 + 频率切换

**位置**：`a/semi_daily_match.py`（路径保留在 `a/` 是历史原因，实际已是市场无关模块）。

### 接口

```python
run_semi_daily_match(xls_path, target_code, target_name="",
                     length_range=(9,12), use_volume=False, use_ma=False,
                     market="A", frequency="D")
```

- `market`: `"A"` / `"US"` —— 决定走 A 股 / 美股池子
- `frequency`: `"D"` / `"W"` —— 周线时把 XLS 日线序列 `resample('W-FRI').last()` 降采样后再送匹配引擎

### 市场配置常量

`MARKET_CONFIG` 字典定义两市场的 parquet / detail / slices / index_slices / names / report_dir 路径，以及 **`volume_unit_factor`**（A 股 100 手→股，美股 1 已是股数）。`parse_tonghuashun_xls(xls_path, volume_unit_factor)` 据此决定是否对成交量列做 ×100。

### API 与前端

- `/api/semi_daily/run`（`launcher.py`）从 form-data 接收 `market` / `frequency`，透传给匹配模块；报告 URL 按 market 分流到 `/reports/a/...` 或 `/reports/us/...`
- 前端「日内匹配」Tab 顶部有「A 股 / 美股」单选段 + 「日线 / 周线」单选；切美股时输入框 placeholder 自动变为 `AAPL` / `苹果`
- 默认值：market=A, frequency=D（保持向后兼容）

### 注意
- 美股 XLS 列名映射沿用同花顺中文列名（`日期 / 开盘 / 最高 / 最低 / 收盘 / 成交量 / 成交额`），如果从 TradingView / yfinance 导出，需保证导出时列名一致或先手动改名
- 周线模式下，若 XLS 行数不足 `min_len` 个周，会直接返回错误（例如 XLS 只有 30 行日线 ≈ 6 周，min_len=9 时无法匹配）

## 13. A 股 ETF 数据管道（外部项目 etf_cc 所需）

**背景**：姊妹项目 `D:\git\etf_cc`（量价分析自动化）需要 A 股 ETF 池的日线数据。本项目原生只覆盖个股 (`quant_data/slices/`) 与指数 (`quant_data/index_slices/`)，**不含任何 ETF 切片**。2026-05-20 新增本管道，与现有股票/指数管道**完全隔离**。

### 隔离边界（重要：不要在其它流程中混用）

- **数据目录**：`quant_data/etf_slices/`（独立，不进 `slices/` 也不进 `index_slices/`）
- **manifest**：`quant_data/etf_slice_manifest.json`（独立）
- **失败明细**：`quant_data/etf_dlq.jsonl`
- **单次汇总**：`quant_data/etf_update_summary_<ts>.json`
- **宽表输出**：`a/A_Share_ETF_Daily_Close_Wide.parquet` + `_Detail.parquet` + `_Names.json`
- **池配置**：`D:\git\etf_cc\config\pool_a.yaml`（**单一来源**，本项目不维护副本）

**不要**：
- 不要把 ETF 切片合并到 `A_Share_Universe.parquet` 或 `A_Share_Daily_Close_Wide.parquet`（那是个股宽表）
- 不要在 `update_all.py` 里调 `etf_update.update_pool`（ETF 更新由 etf_cc 项目自行触发；除非用户明确要求合并到统一调度）
- 不要修改 `etf_update.py` / `etf_fetchers.py` / `etf_build.py` 的单位约定 — 已与 `DATA_SOURCE_UNITS.md` 对齐
- 不要把 ETF 池加进 `stock_pool_filtered.json`

### 文件清单

| 路径 | 职责 |
|---|---|
| `a/etf_fetchers.py` | 三源取数（Tushare `fund_daily` 主 / 腾讯快照 备 / akshare 兜底）|
| `a/etf_update.py` | 池更新（缺口+尾部补齐 / 单只 / 全量回填）|
| `a/etf_build.py` | 从切片重建 ETF 宽表 |
| `etf_data_api.py` | etf_cc 项目的唯一外部 API |

### 数据源单位（已转换为统一标准：成交量=股，成交额=元）

| 接口 | vol 原单位 | amount 原单位 | 转换 |
|---|---|---|---|
| Tushare `pro.fund_daily` | 手 | 千元 | vol×100, amount×1000 |
| 腾讯 `qt.gtimg.cn` | 手 | 万元 | vol×100, amount×10000 |
| akshare `fund_etf_hist_em` | 手 | 元 | vol×100, amount 不变 |

### 入口命令

```bash
# 标准日常增量（pool_a.yaml 全 39 只）
python a/etf_update.py

# 单只
python a/etf_update.py --single SH510050

# 首次/补缺：从 2010-01-01 全量回填
python a/etf_update.py --full-backfill

# 切片完成后重建宽表
python a/etf_build.py
```

### 与 etf_cc 项目的契约

etf_cc 通过 `import etf_data_api as api` 调用，提供 5 个函数：
- `get_a_etf_ohlcv(codes, start, end) -> DataFrame`
- `get_a_etf_realtime(codes) -> dict`（腾讯快照，用于盘中 11:35 / 盘后 15:05）
- `run_a_etf_daily_update() -> summary_dict`
- `get_us_ohlcv(codes, start, end) -> DataFrame`（复用现有美股切片）
- `get_a_etf_pool_names() / get_us_names()`

**改这些函数签名前**，先确认 etf_cc 侧的调用方是否仍能跑（参见 `D:\git\etf_cc\src\` 下的 ingest/factors 模块）。

### 美股侧用法（无新增管道）

美股已有的 `quant_data/us/slices/` 切片含完整 OHLCV，`us/US_Daily_Close_Wide_Detail.parquet` 也是 long-format OHLCV，可直接满足 etf_cc 对 high/low/volume 的需求。**不需要为美股新建 high/low wide pivot**。
## 14. 前端设计系统：鉴往 / The Mirror（观潮系列）

前端使用从 etf_cc「观潮」项目抽出的**观潮设计系统**（详见 Obsidian `Projects/观潮设计系统/`）。本项目的品牌 wordmark 是「鉴往 / The Mirror.」，与「观潮 / The Tide.」是姊妹（一个向前观，一个向后鉴），共用同一套暗色 zinc 主题 + 红强调 + DotField 鼠标交互背景。

### 关键文件

- `templates/index.html` 单文件嵌入所有 CSS+JS+HTML
- `static/lib/dot-field.js` DotField 点阵背景（215 行原生 JS，零依赖）
- 字体：Geist + JetBrains Mono + ZCOOL XiaoWei（中文 wordmark）+ Cormorant Garamond Italic（英文 tagline）

### 改前端的护栏（违反必出 bug）

1. **绝不引入 Tailwind `forms` 插件** —— 它会用 `!important` 给所有原生表单控件强制白底，覆盖 `color-scheme:dark` 与本项目的自绘 checkbox/radio/date/select 样式
2. **绝不引入纯绿色** —— 色盲禁区。涨跌染色已经约定红涨蓝跌；UI 成功状态用白（`var(--foreground)`），不用绿
3. **`#toast-container` / `#brand-sig` 永远 `position:fixed`** —— 不要被批量 `position:relative; z-index:1` 规则拉进文档流（踩坑 #2，会导致 toast 弹出时 nav 下沉 40px）
4. **CSS 写 `@media(...){#id{...}}` 时务必加空格** —— `{#` 会被 Jinja 误判为注释起始符，整页 500（[[feedback-jinja-css-id-selector]]）
5. **DotField 持续 RAF 会让无头浏览器截图永远超时** —— 验证 UI 用 `preview_eval` 读 DOM 状态，不要硬截图

### 移植到新项目时

直接抄 Obsidian `Projects/观潮设计系统/` 的 7 篇文档，标准三步：抄令牌（01）→ 抄组件（02）→ 抄装饰（03 DotField + 04 品牌签名）。本项目（`templates/index.html` 整个 head + body 顶部 + body 末尾的 init 脚本）就是一个完整的"复制粘贴示例"。

### Sonetto 打包同步

前端改动后，`dist/sonetto-software/` 不会自动跟随（gitignored）。两种同步方式：
- 临时验证：`Copy-Item templates/index.html, static/lib/dot-field.js -Destination dist/sonetto-software/... -Force`
- 正式打包：`python build_package.py`（会 copytree templates + static）

## 15. 通达信(TdxQuant)双库 — `tdx_db/`

在现有库（Tushare/akshare/FMP）之外，新增一套**完全由通达信 TdxQuant 重铸**的隔离数据库 `tdx_db/`（gitignored，约 917MB，结构镜像现有库），前端可在「现有库 / 通达信库」间切换。**现有库零改动**。

### 取数与适配层
- SDK：`D:\tdx\PYPlugins\user\tqcenter.py`，跨目录 import 可用；**取数前必须启动并登录通达信客户端**（`TdxW.exe`），否则 `tq.initialize` 报"请确认是否打开通达信客户端"。
- `tdx_fetchers.py`：`fetch_daily(name,start,end,market,kind)`。**A股/指数/ETF 用前复权 `dividend_type='front'`**（与现有 akshare qfq 口径一致，已验证逐年精确复现）；**必须 end=今天**（前复权锚点漂移）。单位：成交量=股(直接用)、成交额=万元×10000→元。代码映射 `to_tdx_code`：个股 6→.SH/0·3→.SZ/4·8·9→.BJ；指数 sh000001→000001.SH、国证 980016.CNI 原样；ETF SH510050→510050.SH。三种输出 schema：A股13列 / 指数·ETF 8列 / 美股英文7列。
- **TDX 数据深度 ~2010 起**；pre-2010 历史 TDX 没有（现有库有，这是双库取舍：现有库历史更长，TDX 库单位更干净/复权更准）。

### 关键约束（踩过的坑）
- **美股不用 TDX**：通达信对美股 `none/front/back` 完全相同=**原始未复权**（有拆股跳空），不可用于形态匹配。故 `tdx_db` 美股=**现有源(FMP已复权)副本**（`provenance=existing_source`），切换对美股为 no-op。
- **退市股回退**：A股 TDX 取空（退市股）→ 用现有源切片归一回退（`legacy_fallback`），保覆盖面。
- **A股复权分歧**：用户已决定**采信通达信前复权**。注：TDX front 与现有 akshare qfq 约 22% 个股存在真实形态分歧（除分红季锚点缩放外），通达信(专业终端)通常更准。

### 脚本（`scripts/`）
- `tdx_backfill.py --market A/US --kind stock/index/etf [--force]`：全量回填（续传/DLQ/provenance/退市回退）。US 恒走现有源拷贝。
- `tdx_build.py`：重建 tdx_db 宽表（复用 a/build.py、us/build.py、a/etf_build.py，参数化/monkeypatch 指向 tdx_db）。
- `tdx_validate_db.py` / `tdx_validate_full.py` / `tdx_verify_slice.py`：双库交叉验证。
- `tdx_probe.py` / `tdx_probe_sameday.py`：可行性探针（留档）。
- `tdx_db/provenance.json`：每只标的来源（tdx / legacy_fallback / existing_source）。

### 前端双库切换实现
- `AppConfig` 新增 `alt_sources` dict（`{"tdx": {parquet_file/detail_file/names_file/slices_dir/weekly_parquet_file/volume_file}}`），缺省键回落默认源。`a/app.py`、`us/app.py` 已配置 tdx 源路径。
- `app_base.py` `/api/run` 读请求体 `data_source`（`default`/`tdx`），经 `_resolve_source()` 选路径；缓存按文件路径键（支持多源）。**单只前置更新(§9)仅默认源启用**（TDX 库为建库日快照，不应用现有管道写入）。
- 前端「数据源：现有库 / 通达信库」单选（`templates/index.html`，遵守 §14 观潮护栏），请求体带 `data_source`。
- `a/build.py`、`us/build.py` 的 `build_from_universe` 加可选 `index_slices_dir`/`slices_dir` 参数（向后兼容）；修复 `us/build.py build_weekly_from_daily` 用模块常量推导路径的 bug（改为按 daily_path 推导）。

### 日常更新（双库长期并行）
- 现有库：照旧 `python update_all.py` 等。
- TDX 库：`python scripts/tdx_backfill.py --market A --kind stock`（增量靠 --force 或续传）+ `python scripts/tdx_build.py` 重建宽表。**前提：通达信客户端开着并登录**。
