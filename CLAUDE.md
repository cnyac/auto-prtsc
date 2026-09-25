# CLAUDE.md

> 目录与每个文件是干什么的：见 `docs/项目结构.md`。运行日志在 `logs/`。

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
```

## 5. Data Sources & Credentials

**A 股数据严格使用 Tushare（已付费），token 从 `TUSHARE_TOKEN` 环境变量读取。**

- 绝不主动推荐 akshare、baostock、yfinance 替代，除非用户明确指示
- 遇到限频、字段缺失时先报告，不擅自切换数据源
- 所有 API key/token 都从环境变量读，绝不让用户手动输入

## 6. Core Objective

**本地部署的量化分析工具：对选定行情区间与历史数据池做相似度匹配。**

仅用于个人研究学习，不用于云端/商业/自动交易。

### 关键原则
1. **数据真实性第一** — 不允许为方便而篡改原始数据，任何污染数据库的行为必须事先确认
2. **多数据源标准化** — 合并前必须对齐单位、复权方式、频率、时区、字段定义
3. **直言不讳** — 对量化方法上的错误、常识偏差、不合理假设要大胆直接指出
4. **方向不偏移** — 所有功能服务于「本地数据库 + 区间相似度匹配」，不加无关功能

## 7. Runtime Environment

### 项目根目录
- **主项目**：`D:\git\auto prtsc\`（所有数据文件、`.env`、宽表均在此）
- **工作树**（`.claude\worktrees\...`）与主目录**不共享数据**，切勿在工作树运行更新脚本

### 运行脚本
- **必须使用前台 PowerShell 工具**，不要用 Monitor 或 run_in_background（它们走 `/usr/bin/bash`，PS 语法会静默失败）
- 运行前确认 `.env` 中有有效的 `TUSHARE_TOKEN`（工作树路径找不到 `.env` 会报 `api init error`）
- 示例：`$env:PYTHONIOENCODING = "utf-8" ; Set-Location "D:\git\auto prtsc" ; python a/update.py`

### A 股更新模式

| 场景 | 命令 | 原理 | 耗时 |
|---|---|---|---|
| **默认（任何情况都用这个）** | **`python a/update.py`**（= `--catch-up`） | 按交易日快照 × N 天（每 10 天写一次盘）+ 指数区间查询 | 落后 1 天 ~2-3 分钟；落后 45 天实测 ~15 分钟 |
| 匹配前自动 | `python a/update.py --single 000001` | 缺口扫描 + 单股拉取 | <5 秒 |

不带参数即 catch-up（`--catch-up` 保留为兼容别名）。核心优势：`pro.daily(trade_date=X)` 一次返回全市场 ~5500 只，N 天缺口 = N 次调用（非 5768×N）。指数用 `index_daily` 逐只区间查询（带 0.12s 节流防限频）。

2026-09-24 全量更新实测后的三处优化（契约见 `tests/test_catchup_batching.py`）：
- **只拉交易日**（`trade_cal` XSHG）：原先逐自然日调接口，周末/节假日白打还被记成 fail。
- **攒批落盘** `CATCHUP_WRITE_EVERY=10`：写盘成本是「全库 5768 只各读写一遍」~87s/轮、与带几天数据无关，原先每天一轮，落后 45 天要 ~65 分钟；现为每 10 个交易日一轮（实测 10 天一批 ~140s）。一批写完才标 ok，断点语义不变。
- **指数限频重试**（`_index_daily_call`）：658 只 × 最多两个 ts_code 会在中段撞每分钟限频，原先连着 28 只（含沪深300）被当失败跳过；现等 61s 重试一次。名称带「(退市)」的 86 只指数直接跳过，不再每次白查两遍。

⚠ **旧的 plain 模式（只写目标日一天）已于 2026-09-24 删除**：它被 catch-up 完全覆盖，在落后多日的库上还会给全市场制造静默缺口
（2026-05-14 那次 2109 只沪市股票断档 23 天就是它造成的），且快照降级链含 akshare/efinance/baostock。**不要加回来。**
同批删除的还有：`a/build_universe.py`（akshare 建库，launcher「向后扩展」调它的 `--extend-to` 参数它根本没有，一直是坏的）、
`us/build_universe.py`（绕过写盘护栏与外盘路由，`us/update.py` 的自适应窗口已覆盖）、`pool_filter.py`（会整份覆盖手工维护的股票池）、
子应用无人调用的 `/api/update`、`/api/build`、`/api/job_status`，以及 A 股/美股的 `--quarterly-backfill`（名为"全量回填"，实际只从各切片末尾往后补，与 catch-up / 美股自适应窗口重复，且慢几十倍、降级链含 akshare）。**更新入口只剩下表这几条。**

⚠ **本仓库没有「从零建库」脚本**（被删的 `a/build_universe.py` 走 akshare、`us/build_universe.py` 同样被日更覆盖）：新机器靠数据包 / 拷贝 `quant_data/`；新增美股标的用 `scripts/maintenance/add_us_tickers.py`（拉全历史）。

### 美股更新
- `python us/update.py` — 日常增量（yfinance → akshare 新浪兜底；落后 >5 天自动改区间下载，不会留缺口）
- xfinlink / Tushare 美股源已删（xfinlink key 403 多时、Tushare 美股从未启用），`--source` 参数一并移除
- `python us/build.py --from-universe --pool us/stock_pool_filtered.json` — 重建宽表

### ETF 更新（独立管道，为 `D:\git\etf_cc` 供数据）
- `python a/etf_update.py` — 日常增量（39 只，池配置在 `etf_cc/config/pool_a.yaml`）
- 数据目录 `quant_data/etf_slices/`，**不要混入** `slices/` 或 `index_slices/`
- 不要把 ETF 加进 `stock_pool_filtered.json` 或 `A_Share_Daily_Close_Wide.parquet`

## 8. Data Pipeline Reference

成交量、成交额及各数据源转换的权威表见 `docs/数据口径.md`；本节保留事故背景和具体管道护栏。

### 数据目录结构

| 目录 | 内容 | 单位约定 |
|---|---|---|
| `quant_data/slices/` | A 股个股（~5768 只） | 成交量=股, 成交额=元 |
| `quant_data/index_slices/` | A 股指数（658 只） | vol/amount = Tushare 原值（手/千元），**不做转换** |
| `quant_data/us/slices/` | 美股（914 只） | volume=股, 无 amount |
| `quant_data/etf_slices/` | A 股 ETF（39 只） | 成交量=股, 成交额=元 |

✅ `slices/` 的成交量/成交额已于 2026-07-30 用 Tushare 原值全库重写对齐（`scripts/maintenance/refetch_volume_from_tushare.py`），5766/5768 只逐值相符。两处例外见 `docs/数据待办.md` 第 3 条。

⚠ **但 `slices/` 的历史价格是 akshare 前复权，不是不复权** —— 与 `3a7b6e5` 提交信息里的结论相反（那次只比对了边界重叠日，而前复权锚点就在当下，边界处 qfq 恒等于 raw，故结构上看不见深层历史）。当前写入路径已统一为不复权，所以**历史段(qfq) 与新增段(raw) 会随每次除权除息缓慢裂开**。详见 `docs/数据待办.md` 第 4 条。
### 指数切片命名
- SH/SZ：`sh000001.parquet`、`sz399006.parquet`（前缀小写 + 6 位代码）
- 国证 CNI：`980018.CNI.parquet`（直接用 ts_code）
- 中证 CSI：`931008.CSI.parquet`（直接用 ts_code）—— 新增中证指数一律走这个形式，
  **不要再用 sh/sz 前缀**，库里残留的 `sh000812`/`sh930721` 等是历史包袱，见下方警告

⚠ **国证指数在 Tushare 裂成两个命名空间**：10 只只在 `.CNI` 下有行情，6 只
（980016/980017/980018/980022/980027/980030）只在 `.SZ` 下有，而国证官网两批都认。
切片文件名**统一用 `.CNI`**——通达信只认这个形式（`tdx_fetchers.to_tdx_code` 含点原样透传），
改名会让 TDX 管道取不到数。兜底在取数侧：`a/update.py` 的 `_index_ts_codes()` /
`_index_daily_try()` 对 `.CNI` 先试自己、空了再试 `.SZ`，四个取数点全走它。
**删掉这条兜底 = 那 6 只静默停更**（2026-07 起冻结一个月才发现），契约见 `tests/test_index_ts_codes.py`。

这 16 只的名称曾全部张冠李戴，已于 2026-08-06 按国证官网权威名修正
（`scripts/maintenance/fix_cni_index_names.py`，只改 manifest 的 name，不动行情）；
`sz980017` 已并入 `980017.CNI` 并删除；22 条无切片的幽灵 manifest 条目已清理且根因已修。
详见 `docs/数据待办.md` 第 6 条 —— **动指数 manifest / 改指数命名前必读**。

⚠ **中证指数同理裂在 `.CSI`**：`sh0008xx`(25) / `sh930xxx`(16) / `sz931800` 这些文件名的真身是
`000801.CSI` / `930651.CSI` / `931800.CSI`，查 `.SH`/`.SZ` 恒空。**41 只曾静默停更**，其中
16 只 `sh930xxx` 切片里只剩 1 行而 manifest 谎报 earliest 是 2015~2021（2026-08-13 发现）。
兜底同样在 `_index_ts_codes()`：对 `sh`/`sz` 追加 `.CSI` 候选。**blanket 而非白名单**，依据是
两命名空间**结构性不相交**（实测 SSE+SZSE 693 只 vs CSI 8000 只，裸代码交集 0）——
**交集哪天不为 0 了，这条必须改回白名单**。补历史用 `scripts/maintenance/thaw_csi_index_slices.py`。

⚠ **整个 CSI 命名空间（8000 只，权益相关约 3800）与 SW 申万（950 只）仍未进库** ——
`a/crawl_index.py` 只查 Tushare `index_basic` 的 SSE/SZSE（2026-09-24 起纯 Tushare，去掉了 akshare 列表与腾讯日线源），只新增库里没有的指数（按裸代码判重，深交所 98xxxx 国证按 `.CNI` 命名）；先 `--dry-run` 看清单。扩池范围待定，见 `docs/数据待办.md` 第 8 条。
⚠ **指数切片与 Tushare 的一致性**（2026-09-24 全库诊断 `scripts/maintenance/rewrite_index_history_tushare.py`，报告在 `quant_data/index_rewrite_report_*.json`）：658 只里 590 只有差异，其中 530 只只是价格第三位小数的舍入差；**收盘差 >0.1% 的 10 只已用 Tushare 重写**（sh000001/000007/000170/000849/000867/000869、sz399299/399302/980001/980023，备份 `quant_data/_backup_index_rewrite_20260924_223550/`）。**未修（用户决定暂不动）**：约 50 只成交量口径不同（如 sz399001 深证成指 2010~2026-07 量为 Tushare 的 1.3~16 倍）、范围内缺 23340 个交易日（如 sz399812 只有 Tushare 的一半）、28986 行指数发布前的回溯历史 Tushare 没有（来源为旧爬虫，无从核实）。要修就对名单跑 `--apply --only ...`；注意宽表里的指数改了会让匹配结果与旧报告不可比。
目前只按需单独补了 **`931008.CSI` 汽车指数**（2026-08-13，用户点名）：文件名直接用 ts_code
`931008.CSI.parquet`（同国证 `.CNI` 惯例，不再造"sh/sz 前缀却不属于交易所"的命名谎言）；
**只收 2017-08-02 起 2193 行**，因为 2013-07-15~2017-08-01 那 989 行只有收盘、Tushare 与中证官网
都补不了，全量收会在 K 线图中间开个四年空洞。**未加入 tdx_db**（那是通达信源的库，不混写）。

### 个股切片 schema（13 列）
`日期, 股票代码, 开盘, 收盘, 最高, 最低, 成交量, 成交额, 振幅, 涨跌幅, 涨跌额, 换手率, symbol`

### 指数/ETF 切片 schema（8 列）
`日期, 开盘, 收盘, 最高, 最低, 成交量, 成交额, symbol`

### 写盘护栏（`slice_schema.py`，A股/美股/ETF/TDX 四条管道共用）
1. **schema 校验** — 多余列丢弃并告警，缺必需列直接拒写。A 股 13 列拆为 8 必需（`日期/开盘/收盘/最高/最低/成交量/成交额/symbol`）+ 5 可选：只有 catch-up 产出全 13 列，daily/single/quarterly 历来只产 8 列核心列。
2. **断档护栏** — 只挂在 catch-up 的全市场按日快照写入点（`_batch_write_slices`；原 plain 模式的两处随之删除）。单只标的分不清「停牌」与「管道故障」（72% 的 A 股有停牌型历史缺口），故改用批次横截面：缺口只影响批内少数标的→视为停牌放行；影响 ≥10% 或 ≥1000 只→判定系统性故障，**整批拒写并告警**。阈值按 2026-05-14 事故（2109/5768≈36.6%）与长尾发散人口（272 只）之间校准。
3. **脏行防御** — `_reject_invalid_rows` 拒绝日期 NaT / OHLC 全 NaN 的行落盘。
4. **价格校准闸** — `check_price_calibration()`：同一日期的既有值与新取值必须吻合，用于捕捉复权口径漂移。原挂在 `a/build_universe.py`（已删），**目前没有写盘路径挂载它**，函数与单测保留，新增「会重拉重叠日」的路径时接上。

逐标的显式区间拉取路径**不挂**断档护栏：那里没有批次可比，硬拒会让停牌复牌的标的死锁（重复 fetch 永远返回同样的截断区间）。

### 断点续传与进度（`update_state.py`）
A股/美股/ETF/TDX 全部管道接入。同一状态文件既存 done 集合供续跑跳过，也供 launcher 读 current/total/counts/phase 渲染前端进度。`job + target_date` 双匹配才复用 checkpoint（防止拿旧日期记录跳过当日应更新标的）。终态转存 `.prev.json` 供前端「查看上次更新结果」。数据源返回空一律记 `fail` 而非 `skip`（分不清节假日与限频，宁可重试不可静默漏标的）。

### 宽表
⚠ **全市场长表 `A_Share_Universe.parquet` / `US_Universe.parquet` 已于 2026-09-24 删除**（652MB + 163MB，切片的整库合并副本，
运行时与打包都不读）。其唯一读者 `pool_filter.py` 也已删除（它会整份覆盖手工维护的股票池）。**不要再加回整库合并步骤。**
股票池只通过前端「选股建池」或 `scripts/maintenance/add_us_tickers.py` 维护。
- A 股日线：`a/A_Share_Daily_Close_Wide.parquet` — 由 `a/build.py --from-universe` 从切片重建
- A 股周线：`a/A_Share_Weekly_Close_Wide.parquet` — `resample('W-FRI').last().ffill().fillna(0)`，
  由 `a/build.py` 的 `build_weekly_from_daily()` 产出（`--from-universe` 末尾自动跑，或单跑 `--weekly`）。
  **2026-08-06 前它没有任何构建代码**，是个孤儿产物；日内匹配的周线路径读的就是它
- 美股：`us/US_Daily_Close_Wide.parquet` + `US_Weekly_Close_Wide.parquet` — `us/build.py` 自动同步
- 周线宽表只含收盘价，不含 OHLCV

⚠ **宽表与 Detail 都只保留 2010 年以后的历史**（A 股在 `a/build.py` 的 SQL WHERE 里硬编码；美股在 `us/build.py` 的 `HISTORY_START` 常量）。**切片保留全量原始历史，只截断这两个派生产物** —— 要更早的数据就改常量重建，不要去动切片。

美股 2026-08-06 补上这条截断：切片最早到 1972 年，宽表原为 13712 行 × 915 列。滑窗展开（`sliding_window_view`）与 MA 偏离矩阵的内存/耗时随行数线性膨胀，开「均线偏离率」时 `^GSPC` 单次匹配实测 **110s**，撞上 launcher 代理的 **120s 超时**（`launcher.py:109`），前端表现为一直转圈后失败。截断后宽表 4176 行，同一匹配降到 **27.8s**（纯价格 11.8s）。

⚠ **Detail 用 `DetailStore` 紧凑存储，不要改回 `{code: DataFrame}` 字典**（2026-09-24）：旧实现
groupby 出几千个常驻 DataFrame，美股 689MB；现为一块 float64 数组 + 行区间，按需现造，常驻 186MB
（含 `pyarrow` 内存池释放，不释放则 +600MB）。取值与旧实现逐位一致，基准钉在 `tests/test_detail_store.py`。
日内匹配（跑在 launcher 进程）按 mtime 缓存一份。
**已评估并否决的提速**：① 相似度公式代数展开（Σx²−2mnΣx…）—— 近平段窗口（约 12%）灾难性抵消，
分数误差最高 42 分、数千个 80 分闸门翻转；② float32 —— 仅快 1.3~1.5× 且分数漂移。核心核函数保持逐位不变。

⚠ **匹配按标的分块，不要改回全量物化**（`engine.py` 的 `_MATCH_CHUNK_BYTES` / `_chunk_size`，2026-08-14 加）。
`sliding_window_view` 本身是零拷贝视图，但**归一化那一步会把它物化**成
(标的数 × 窗口数 × L) float64 —— 美股池 L=40 就是 **1.13 GiB**（917×4139×40×8）。
原写法 `np.sum(rw * (norm_w - norm_t)**2, axis=2)` 还会连开 4 份临时数组，开均线偏离率
再来 5 轮，峰值 3~5 GiB，用户实测直接 `Unable to allocate 1.13 GiB`。
- 各标的之间**完全独立**（归一化与求和都只在 `axis=2` 上做），故按标的分块 +
  原地运算后**结果逐位相同**（`array_equal`，18 种通道组合已验证）。这条是硬要求：
  分数一旦漂移，80 分候选闸门、`(1-dist/√L)*100` 的得分映射、历史报告可比性全废。
- 实测 L=40：峰值 1.13 GiB → **300 MB**，均线偏离率 27.8s → **11.0s**（分块还改善了缓存局部性）。
- 契约钉在 `tests/test_match_chunking.py`（含尾块/边界块/`_chunk_size` 不得为 0）。
  里面抄了一份分块前的原实现做数值基准，**改分块逻辑时不要动它**。

⚠ **美股宽表的日期轴锁死在 XNYS 交易日**（`us/build.py` 的 `_lock_to_us_calendar`，2026-08-14 加）。
池里有非美股日历的标的 —— `^KS11` 走韩国日历、`XAUUSD` 伦敦金全球 24/5。pivot 的 index 是
所有标的日期的**并集**，它们会把「美股休市但自己在交易」的日子（独立日、感恩节、马丁路德金日……）
注入宽表：`^KS11` 注入 125 行、`XAUUSD` 注入 132 行，实测合计 146 行。而紧接着的 `ffill` 会在
这些新行上把全部 900+ 只美股拉成 0 收益平段 —— 落进匹配窗口就是凭空捏造的横盘 K 线，约占 3%。
- **只取交集、绝不 reindex 补全**：XNYS 说是交易日但库里全员无数据的情况应当暴露为缺口，
  不该由这里造行掩盖。首次启用剔除 146 行（其中 4 行是加新标的前就存在的，同类污染）。
- 反过来「美股开市但外盘标的休市」（`^KS11` 有 222 天，占它自身 5.4%）只能靠 ffill 填平：
  宽表结构上只允许一条日期轴，这是把外盘标的塞进美股宽表的固有代价，**无解，别去修**。
- Detail 表**不加**这条锁：它是长表、无 ffill，每行都是真实观测，没有污染问题。

⚠ **短历史标的会被 `bfill` 反向填成平线**：`DRAM`（2026-04-02 上市）在宽表里 2010-01-04~2026-04-01
共 4086 行被 bfill 成恒定的 27.76。这是 `ffill().bfill().fillna(0)` 的既有行为（`IBIT`/`ETHA` 同样中招），
不是本次引入。**影响的是它作为「被搜索的候选」**——那 4086 行是假横盘；作为**目标序列**取末端
N 根则完全正常。给这类新上市标的做匹配时心里要有数。

### 美股股票池
⚠ **拆股会在美股切片里留下假断崖**（2026-09-25 全池修复 437 只，见 `docs/数据待办.md` 第 9 条）：`us/update.py` 只追加新 bar，不会回头按新复权因子改历史，拆股日前后差出 N 倍（KLAC 曾高 10 倍）。修法：`scripts/maintenance/refetch_us_history_yfinance.py --only <嫌疑> --apply` 整只重拉替换（默认只诊断；新历史起点晚一年以上会列为待复核，可能是代码复用或改名，确认后加 `--force-short`）。
⚠ **2026-09 公司行动**：AVB+EQR 于 08-17 合并为 Vivmark Residential（NYSE: **VMRK**，法律存续方为 EQR，
yfinance 上 VMRK 带 EQR 全部历史）→ 池中 EQR/AVB 换成 VMRK；LBRDK 于 08-19 被 Charter 收购退市（CHTR 已在池）→ 移出。
旧切片保留未删。**全项目只有一份股票池**：A 股 `a/stock_pool_filtered.json`、美股 `us/stock_pool_filtered.json`
（前端「选股建池」维护）；旧的 `stock_pool.json` 已删 —— 2026-09-24 前通达信 A 股宽表误用它（808 只，与界面池交集仅 726）。
- `us/stock_pool_filtered.json`（917 只）：罗素 1000 + 主流 ETF + 大宗商品 + yfinance 原生指数
- `^` 前缀原生指数直接作 ticker，不做转换
- `XAUUSD=X` 已不可用（yfinance 404），不要使用 —— 伦敦金现货改用外盘源 `XAUUSD`，见下
- 增量补标的用 `python scripts/maintenance/add_us_tickers.py "^KS11:韩国综合指数" --rebuild`
  （分隔符是 `:` 不是 `=`，因为 `GC=F`/`XAUUSD=X` 这类 ticker 自带 `=`）

⚠ **伦敦金现货 `XAUUSD` 走独立的外盘源**（2026-08-14 加）：yfinance 的 `XAUUSD=X` / `XAU=X`
均 404，新浪美股接口只认美股 ticker，所以它挂在 `_FOREIGN_HIST_SYMBOLS` →
`ak.futures_foreign_hist(symbol="XAU")`，且**独占路由不回落**降级链（回落等于放任某天
取回一个同名的别的品种）。批量管道里被显式排除，改在写盘阶段后逐只走
`update_single_stock_us`。契约钉在 `tests/test_us_foreign_symbols.py`。
- **`GC=F` 不是伦敦金的替身**：它是 COMEX 期货连续合约，与 XAU 现货日收益相关仅 0.903；
  而 GLD 对 GC=F 同样是 0.903，说明位移出在期货结算切点、不在现货侧。XAU 对 GLD 相关
  0.968、XAU/GLD 比值年化漂移 0.38% ≈ GLD 管理费率 0.40% —— 现货口径已交叉验证。
- 该源 **volume 恒为 0**（外盘现货无集中撮合量）→ 成交额加权通道对它天然不生效。
- 该源 **3.06% 的 bar 的 `open` 落在 [low, high] 之外**（open 与 h/l/c 取自不同时段切分，
  中位越界 0.33%、最大 4.31%，集中在节假日薄成交日）。**收盘序列不受影响**（不自洽日
  与 GLD 的收益偏差 0.218% vs 正常日 0.154%），故匹配（走 close）无碍，只影响 K 线图显示。
  **没有做钳制修正** —— 那是篡改原始值，要改须先确认。

⚠ **`^`/`=F` 标的的兜底源覆盖不全**：`us/update.py` 的降级链是 yfinance → akshare(新浪)，
而新浪不认 `^GSPC` 这种写法（直接 IndexError）。已建映射表 `_SINA_US_SYMBOLS`：
`^GSPC→.INX`、`^DJI→.DJI`、`^IXIC→.IXIC`（三只实测与 yfinance 逐日 0.0000% 偏差）。
**`^RUT`/`^VIX`/`^TNX`/`GC=F` 新浪无源，仍是 yfinance 单源**——一抖就 503 阻断匹配，
属已知敞口。⚠ **不要凭代码形似往映射表里加**：`BZ=F` 在新浪确有 `BZ`，但那是 BOSS直聘
（2021 上市，$16），不是布伦特原油（2007 年起，$89），加了等于把中概股写进原油切片。
契约钉在 `tests/test_us_sina_symbols.py`。

### 单只前置更新（匹配前自动触发）
⚠ **取不到最新日线不再阻断匹配**（2026-09-24）：单只补齐的拉取区间终点是最近完整交易日、必含交易日，空返回一律 `return False`（此前当"节假日"返回成功，停更标的会静默用旧数据出报告）；`app_base` 拿到 False/异常后用本地数据继续，响应带 `target_data_warning`「…本次使用本地数据（截至 YYYY-MM-DD）」，前端 toast + 日志。原先只有「客户版 + 美股」降级、其余 500/503 阻断。

每次形态匹配前，默认源由 `update_single_stock` 自动检测目标股票近一年缺口 + 尾部补齐。使用 `trade_cal.py`（`exchange-calendars`）精确判断交易日。无缺口 <5ms，有缺口 +2~10s。

**盘中快照（`include_intraday`）的指数路由**：`a/etf_fetchers.fetch_index_snapshot()` 腾讯优先、取不到回落东财
`push2 ulist.np`（secid：`.CNI`→`0.`、`.CSI`→`2.`、sh/sz 先交易所再 `2.`）。腾讯只收录 16 只国证 `.CNI` 中的 6 只、
中证 `.CSI` 与 8 只 `sh930xxx` 全无，2026-09-24 前这 25 只盘中模式一律失败。东财单位：成交量=手（与腾讯同值）、
成交额=元→÷1000 对齐指数切片的千元。东财对连发请求会直接断连，内置重试一次。**`980111.CNI` 国证生物三家都无实时源**，
仍会响亮报错。契约见 `tests/test_index_intraday_snapshot.py`。

TDX 源不调用上述 Tushare 管道；改由 `target_gap_fill.py` 检查目标切片尾部，仅在确有缺口时补日K到最近完整收盘日，**降级链：长桥 `ForwardAdjust` → Tushare（不复权，`fallback_fetchers.py`）→ baostock（不复权，免凭证）**。补齐数据**只在请求内存中使用**，不写 `tdx_db`、manifest 或宽表。每个源独立走同一校准闸门（`normalize_with_tdx`），取数额外包含至少 2 个 TDX 重叠日：收盘价末日偏差须 ≤0.5%；成交量个股只允许自动识别 `×1(股)` / `×100(手→股)`，指数/ETF 另放开 `×0.01(股→手，baostock 指数)`，成交额亦须对账识别倍率（Tushare=手/千元、baostock=股/元，实测校准误差 ~1e-8）；口径不明即降级下一源，全败才拒绝。兜底源不复权的原因：尾部无除权时不复权==前复权；有除权时 TDX 锚点已漂移，连续性护栏必须整体拒绝并引导全库更新。随后才允许腾讯快照拼接今天。

长桥认证**以三件套为准**：`%APPDATA%\Sonetto\.env`（或项目根 `.env`）配 `LONGBRIDGE_APP_KEY/APP_SECRET/ACCESS_TOKEN`，开发者后台生成，Access Token 有效期 3 个月，过期报 401004 后去后台重置再填回。**不要配 OAuth**：本账户主体为长桥新加坡（token `ac=lb_sg`），OAuth 会话在行情后端未开通，全市场返回 500000 internal error（2026-07-12 实测，trace_id=9b9fc8ac33864be48901aa04a69f5e4e）；也不要设 `LONGBRIDGE_REGION=cn`（大陆网关同样 500000），SDK 默认端点 `openapi.longbridge.com` 即可。代码保留 OAuth-first 逻辑（`LONGBRIDGE_OAUTH_CLIENT_ID` 配置时优先），仅供长桥侧修复后启用。

### K线周期（`frequency`）四种模式
前端「K线周期」单选 → 请求体 `frequency` → 后端选宽表 + 目标序列聚合方式。**长度语义永远是「目标序列的根数」**，滑窗在池子宽表上按同样点数滑动。

| frequency | 目标序列 | 池子宽表 | 说明 |
|---|---|---|---|
| `D` | 日K原样 | 日线 | 默认 |
| `W` | 周K（`resample_ohlcv_weekly`） | **周线** | 唯一用周线宽表的模式 |
| `W2D` | 周K | 日线 | 周形态去日线库里找 |
| `3D2D` | 3日K（`resample_ohlcv_ndays(n=3)`） | 日线 | 3日形态去日线库里找 |
| `M` | 月K（`resample_ohlcv_monthly`） | **月线** | **仅美股**（前端只在美股 tab 显示） |
| `M2D` | 月K | 日线 | 月形态去日线库里找（同 `W2D`，前端仅美股） |

⚠ **月线 `M`**（2026-09-24 加，长线用）：月线宽表 `us/US_Monthly_Close_Wide.parquet` 由 `us/build.py`
的 `build_monthly_from_daily()` 从日线宽表取**每月最后一个交易日那一行**（标签是真实交易日，不是自然月末 ——
周线宽表用 `resample('W-FRI')` 标自然周五，月线刻意不照抄，否则候选展示对不上 Detail）。`--from-universe` 末尾自动跑，
或单跑 `--monthly`；`tdx_db/us` 副本同理。宽表 2010 起截断 → **只有约 200 根月K**，覆盖不到 2000/2008 两轮熊市。
- 候选的展示K线经 `run_pattern_search(bar_period=...)` → `_aggregate_detail()` 从日线 Detail **真聚合**成月K/周K。
  周线 `W`（主匹配与日内匹配）同样传 `bar_period="W-FRI"`：**2026-09-24 前周线报告的候选K线其实是「周五那天的日K」**，
  开高低全错，且节假日周五直接缺根。
- `M2D`（月K→日K）**不增加历史深度**：日线宽表同样 2010 起截断。它增加的是候选窗口数（日线步长滑窗，
  约为 `M` 的 21 倍），比对的是「L 根月K 的形状 vs L 根日K 的形状」，与 `W2D` 同一套语义。
  强制关闭成交额加权；类比预测层走日线宽表，horizons 仍是 5/20/60 日。
- 类比预测层 horizons 改为 3/6/12 个月（`forecast["unit"]="个月"`，报告按 unit 显示）；60 个月会把大部分窗口挤出数据尾部。
- 未完成月K 复用 `include_partial_week` 开关与 `drop_incomplete_last_week(period_freq="M")`（XNYS 日历判断本月是否走完）。

⚠ **`W2D` / `3D2D` 强制关闭成交额加权**（`app_base.py` 的 `_AGG_TO_DAILY_VOL_NOTE`）：目标是多日总量，池子窗口是日成交量，量纲不可比。响应字段沿用 `w2d_volume_note`（前端已接住），文案按频率区分。

⚠ **3日K 按同花顺口径聚合**（`resample_ohlcv_ndays`）—— 老板看的是同花顺的图，口径必须对得上：
- **按自然年重新起算**，每年从该标的**自己**在该年的首个交易日开始数，跨年不合并
- 年内每 3 个交易日一根，**标签取组内最后一个交易日**
- **每年末根吃余数**（1~2 天）—— 这是同花顺自己的口径，不是 bug，照留
- 锚点是标的自己的交易日、**不是市场日历**（300308 上市于市场当年第 62 个交易日，
  同花顺首根标 04-12 即它自己的第 3 根，而非市场对齐的 04-11）。停牌股因此与别的标的错开。

2026-08-13 用中际旭创 300308 的同花顺 3 日线导出反推并验证：**1110 根标签逐根命中**，
聚合值逐列吻合。契约钉在 `tests/test_resample_ndays.py`。

⚠ 由此**末根经常是残的**（三天里有两天今天都不是收官日），故 `3D2D` 与周线一样走
「包含未完成K」开关（复用 `include_partial_week` 字段，前端文案按频率切换）。
**此前的实现是"从末端向前切、末根恒完整"，那是错的** —— 它每天都会把整条序列重新分组，
且与同花顺的固定分区边界错开，老板对图时会发现对不上。

### 日内匹配（`a/semi_daily_match.py`）
**前端入口已并入「形态匹配」页**（2026-09-24）：目标来源切到「上传 XLS」即走本路径，与数据库匹配共用长度/周期/通道控件；
XLS 模式下隐藏 `W2D`/月线、数据源、盘中开关，成交额加权置灰（原独立的「日内匹配」标签页已删）。**这是用户的手工兜底，别删。**
前端「A 股/美股」+ 「K线周期」切换 → `market`/`frequency` 参数 → `MARKET_CONFIG` 选路径。XLS 列名沿用同花顺中文（`日期/开盘/最高/最低/收盘/成交量/成交额`）。支持 `D` / `W` / `3D2D`（**不支持 `W2D`**）。

已与主力匹配对齐：`use_recency`（近因加权，同一实现）、`include_partial_week`（周线与 3D2D 都默认剔除残缺末根）、`3D2D`（同一个 `resample_ohlcv_ndays`，同花顺口径）。

⚠ **上传表格自己是什么周期，由 `detect_xls_frequency()` 从日期列反推**（相邻两行隔几个*交易日*取中位数：日线=1、3日线=3、周线≈5），用户无需声明：
- 表格已是目标周期 → **直接用，不再聚合**（同花顺 3 日线导出喂进 3D2D 若再聚合一次就成了 9 日线，且静默出错、报告照出）
- 表格是日线 → 按所选周期聚合
- 周期不符（如 3 日线表配「日线」）→ **响亮报错**，不静默凑合
- 判不出（如非 A 股日历的品种）→ 宽容按日线处理，与改动前行为一致

只看序列**尾部 60 根**：老导出可能从 2005 年起，而 `exchange_calendars` 的 XSHG 日历只到 2006-08-14，整段传进去会 `DateOutOfBounds`。

**仍未对齐、且刻意不做的**：成交额加权（日内路径 `volume_matrix=None` 恒不生效，XLS 末根是盘中不完整成交量，与宽表全日量纲不可比，接上就是假精度）。**未做、可后续补的**：类比预测层（传 `forecast_top_n=100` 即可）、W2D、`default`/`tdx` 数据源切换（`MARKET_CONFIG` 目前是硬编码路径）。

### 报告文件名的频率后缀
`build_report_filename()`（`engine.py`）是唯一构造点：日线不加后缀（与历史报告逐字一致），`W`/`W2D` 都加 `_周线`，`3D2D` 加 `_3日线`。

⚠ **Sonetto 报告管理器用 `/^(\d{8})_([^_]+)_(.+)\.html$/`（`report-manager/main.js:63`）解析文件名，解析失败的报告不会被收录。** 第 3 组贪婪、吃得下下划线，所以后缀只能加在第 3 段；第 2 段（代码）永远不得含下划线。契约由 `tests/test_report_freq_label.py` 钉死（测试里抄了一份同样的正则，改一边要改两边）。

报告内另有独立的频率 badge（`_freq_badge_html`），区分 日线/周线/周K→日K/3日K→日K。**不要把频率拼进 `mode_label`** —— mode badge 的配色是按整串精确查表的，拼接会让所有 badge 掉进灰色兜底。

### mode badge 的职责边界
`mode_label` **只讲「匹配用了什么方法」**（通道组合 + 近因加权），不再堆数据来源/新鲜度告警——用户明确要求报告正文保持干净。

⚠ **告警改走 API 响应字段 → 前端 toast + 日志。删任何一条 badge 文本前，先确认前端接住了对应字段，否则等于静默丢失数据质量提示。** 2026-08-03 收窄 badge 时发现 `target_gap_warning`（临时补缺失败）、`data_completion`（尾部 N 根为补齐数据）、`intraday`（盘中截至时刻）三条此前**只**存在于 badge，前端从未接收，已一并补上前端展示。

### 近因加权匹配（可选项，默认关闭）
前端复选框「近因加权」→ 请求体 `use_recency` → `run_pattern_search(use_recency=)` → `vectorized_matching(recency_w=)`。越靠近末端的 K 线在距离里权重越大，指数衰减，半衰期 = 窗口长度的一半（末端/首端 ≈ 3.9:1，有效样本约 87%）。**同时作用于价格/均线/成交量三条通道**，是正交修饰而非独立通道。

- **权重归一化到 `Σw = L`** —— 这条保证加权距离与等权距离共用上界 √L，故得分映射 `(1-dist/√L)*100`、80 分候选闸门、下游基线全部无需改动。**改半衰期公式时务必保留这条归一化。**
- `recency_w=None` 时逐点乘的是标量 `1.0`，IEEE754 下为恒等运算 —— 关闭时与改动前**逐位相同**（已实测 `maxdiff=0.00e+00`）。现有匹配方式零影响。
- 权重随 L 变，故 `length_range` 循环内**逐个长度重算**。
- 未接入：`/api/mirror` 瘦膜端点（刻意固定纯价格匹配）、`a/semi_daily_match.py` 日内匹配。

⚠ **既有隐患（非本功能引入）**：`sim_matrix >= 80` 这个绝对分数闸门正好坐在分数分布的陡峭段，分布轻微平移会让候选数在 0.83×~2.58× 间摆动（实测 5 标的 × 3 窗长）。P99 分位数仅偏移 <1.5 分，说明分数尺度是好的，脆的是「用绝对分当门槛」。今后若要加门槛类逻辑，**用分位数不要用绝对分**。

**末端硬门槛（"最后 N 日必须够像"）—— 已评估，暂不做**。详见 `scripts/dev/experiment_tail_n.py` 头部。

### 维护脚本（`scripts/`，2026-09-24 按用途分为 `tdx/`、`maintenance/`、`datasource/`、`dev/`，每个文件的用途见 `docs/项目结构.md`）
体检 / 修复类（可反复跑，默认 dry-run，`--apply` 才写盘）：
- `verify_slices.py` — **全库体检**：扫 10 个切片库的尾部落后、内部缺口、manifest 一致性。`--check-suspension` 用 Tushare `suspend_d` 交叉验证，把缺口拆成「停牌可解释 / 真缺口 / 无法判定」三类
- `refetch_volume_from_tushare.py` — 用 Tushare 原值重写个股切片的成交量/成交额两列（**只碰这两列，价格原封不动**）。带断点续传，`--limit N` 分段跑；幂等，重跑已一致的标的记 skip
- `clean_nat_rows.py` — 清理 NaT 脏行（写前强制备份 + 逐文件校验）

- `fix_cni_index_names.py` — 按国证官网权威名修正 `*.CNI` 指数 manifest 的 `name`（只改名，不碰行情；每次运行先联网核对内置快照，核对不过拒绝写盘）
- `rewrite_index_history_tushare.py` — 用 Tushare 重写指数切片**既有日期范围内**的历史（重叠日整行换 Tushare 值、补范围内缺口、发布前回溯行保留、范围外不碰）；默认只诊断出报告，`--apply` 前整份备份，`--only` 限定名单
- `thaw_csi_index_slices.py` — 解冻真身在 `.CSI` 的中证指数切片并补回从未落盘的历史。自动探测「交易所后缀取不到数、但 `.CSI` 取得到」的切片；**重叠日收盘校准闸门 ≤0.5%**，对不上整只拒绝（`sz931800` 就是这么被拦的，差 52.6%）。单次拉全量不分批（分批会撞限频后静默返回残缺历史），任何异常整只放弃
灾难恢复 / 手工扩池：
- `refetch_stocks_from_tushare.py` — 从 Tushare 全量重拉个股切片（修复历史单位 bug）
- `refetch_index_from_tushare.py` — 重拉指数切片
- `add_us_tickers.py` — 向美股池增量补充 ticker（命令行传参，见「美股股票池」一节）

### ETF 管道与 etf_cc 的契约
`etf_data_api.py` 提供 5 个函数供 `D:\git\etf_cc` 调用：`get_a_etf_ohlcv` / `get_a_etf_realtime` / `run_a_etf_daily_update` / `get_us_ohlcv` / `get_a_etf_pool_names`。**改签名前确认 etf_cc 侧兼容**。

## 9. Frontend: 鉴往 / The Mirror

暗色 zinc 主题 + 红强调，纯色背景。`templates/index.html` 单文件嵌入所有 CSS+JS+HTML。

### 护栏（违反必出 bug）
1. **绝不引入 Tailwind `forms` 插件** — `!important` 白底覆盖暗色主题自绘控件
2. **绝不用纯绿色** — 色盲禁区；涨跌=红/蓝，成功状态用白 `var(--foreground)`
3. **`#toast-container` / `#brand-sig` 永远 `position:fixed`** — 不要被批量 `position:relative` 拉进文档流
4. **CSS `@media(...){#id{...}}` 必须加空格** — `{#` 被 Jinja 误判为注释起始符，整页 500
5. **不要再加全屏动画背景**（2026-09-24 删除 DotField 点阵）— 用户明确嫌它占内存、没用

### 页面结构（2026-09-24 精简）
标签页：形态匹配（默认页，含「数据库 / 上传 XLS」目标来源切换）· 选股建池 · 数据管理 · 报告库。
低频项默认折叠（`<details class="fold">`）：匹配的「高级选项」（三个加权通道、数据源）、批量导入、ETF 成分股提取。
「更新通达信库」及其进度面板在数据管理页。数据状态只在数据管理页可见时轮询。

### 报告内嵌的 echarts 是精简构建
`static/lib/echarts.min.js` 被 `engine.generate_html_report` **整段内嵌进每份报告**，故做了按需构建（1000KB → 545KB，
仅含 candlestick/line/bar + grid/title/tooltip/axisPointer/markArea/dataZoom-inside + canvas）。
**报告新增图表类型或组件时必须按文件头说明重建**，否则对应配置静默不生效、不报错。

### 打包同步
前端改动后端用户版目录不自动跟随。正式打包：`python build_client.py all`（详见 `docs/打包发布指南.md`）。端用户版为 TDX_ONLY 模式（`SONETTO_TDX_ONLY=1`）：A 股历史库仅走通达信，无 Tushare 全库管道；如需当前目标临时补缺，长桥三件套 + `TUSHARE_TOKEN`（降级源）放 `%APPDATA%\Sonetto\.env`，baostock 免凭证兜底。旧的单体打包流程已经退役。

## 10. TDX 通达信双库 — `tdx_db/`

隔离数据库 `tdx_db/`（gitignored），前端「现有库/通达信库」切换。**现有库零改动**。

### 关键约束
- **取数前必须启动并登录通达信客户端**，否则 `tq.initialize` 报错
- **A 股用前复权 `dividend_type='front'`**，必须 `end=今天`（锚点漂移）
- **美股不用 TDX**（通达信美股无复权=原始名义价），`tdx_db` 美股 = 现有源副本
- **退市股回退**：TDX 取空 → 用现有源切片归一回退
- **A 股复权分歧**：采信通达信前复权（约 22% 个股与 akshare qfq 有真实差异）
- 单位：成交量=股（直接用），成交额=万元×10000→元
- **长桥只补当前目标尾部且仅驻留内存**：TDX 原始切片/宽表始终不混写；每次先用 TDX 重叠日校准价格、量、额口径

⚠ **通达信客户端必须先做「盘后数据下载」**（2026-09-24 事故）：TQ 接口只返回客户端**本地已下载**的行情。
客户端刚启动、没补盘后数据时，它只给到上次下载日 + 当天一根；旧的增量逻辑照单追加，
**5504 只个股 / 547 只指数凭空出现 2026-08-27~09-23 共 20 个交易日的内部空档**，周K 同时缺 4 周且残留一根 08-26 半截周，
宽表 ffill 后变成全市场假横盘。现已加两道防护（契约 `tests/test_tdx_update_gaps.py`）：
- **客户端覆盖探针**：每类开跑前用基准标的（000001 / sh000001）试取「库尾或库内空档 ~ 目标日」，缺交易日即整类中止、不写一行，提示去补盘后数据
- **日线增量补洞**：近一年内有内部缺口时从缺口前起取、重叠合并（停牌也会命中，只是多取一段）；周K 本就按窗口整段替换
- 补完盘后数据后须 `--no-resume` 重跑（当天的 checkpoint 已把各标的记为完成）。2026-09-25 实测修复：个股 5504→57（剩余均为停牌，与现有库一致），周K指数全修复
- **周K 缺周检测**（`_first_weekly_gap`，按 W-FRI 周期比对）：原先只看最后一根，最后一根新就跳过，中间缺周永远补不上
- **指数/ETF 连续性拒写**（`skip_gap`）：指数不停牌，新数据与库尾间缺交易日即拒写、停在原尾部（匹配时由补缺降级链补尾）。⚠ 客户端「盘后数据下载」只覆盖股票与常用指数：国证/深证细分指数的本地日线（`D:/tdx/vipdoc/<sh|sz>/lday/*.day`）停在 2026-05-28，TQ 取数只返回当天一根。**解法：`tf.refresh_daily_cache()`（`tq.refresh_kline`）让客户端从服务器补拉该标的日K**，`update_one` 发现取回数据缺交易日时自动先刷新再重取。2026-09-25 以此修复 390 只：369 只因重叠日对不上走全量重拉，经 Tushare 核对**旧值是错的**（6~7 月若干天整段错位一日，如 sz399811 旧 07-10 收盘=真 07-09），新值与 Tushare 逐位一致；历史无丢失，指数日线空档归零。先撤掉的孤立 09-24 bar 备份在 `tdx_db/_backup_orphan_bar_0924_20260925_161450/`

### 更新命令
```bash
# 全量回填（A股个股 ~17min, 指数 ~2min, ETF ~4s）
python scripts/tdx/tdx_backfill.py --market A --kind stock --force
python scripts/tdx/tdx_backfill.py --market A --kind index --force
python scripts/tdx/tdx_backfill.py --market A --kind etf --force

# 重建宽表
python scripts/tdx/tdx_build.py

# 增量更新（重叠校验自动探测除权，对不上则整只全量重拉；库越旧耗时越长，全新鲜时 ~85s）
python scripts/tdx/tdx_update.py
```
更新为**手动触发**（用户按需，通常半月/一月一次）：前端「更新通达信库」按钮（`launcher.py /api/tdx/update`）或上述命令。需通达信客户端在线，未开则明确报错退出。不挂 scheduler 定时任务。TDX 源匹配时按「长桥→Tushare→baostock」降级链临时补当前目标；缺凭证、无权限、限频、复权/单位不一致或返回空时逐源降级、不污染本地库，全链失败则 TDX_ONLY 新鲜度硬门槛继续阻断并提示全库更新退路。只读行情探针：`longbridge_probe.py --code 000001 --kind stock [--source tushare|baostock|jumei]`（OAuth 注册/授权脚本保留但本账户不可用，见上文认证段）。**聚美智数**（阿里云市场 cmapi00065924，APPCODE 简单认证，`POST /finance/a-kline-restoration`，`type=101 fuquan=0`）已实现 `jumei_fetchers.py` fetcher 与探针，实测口径成交量=手/成交额=元（经重叠日闸门 ×100/×1 自动识别），单次调用返回最近 100 根日K；**当前仅探针验证、默认未挂入 `_default_sources` 降级链**，试用满意后配 `JUMEI_APPCODE` 并在 `target_gap_fill._default_sources` 挂入即可（位置任选，数据真实性由重叠日闸门保证）。

### 前端切换
`app_base.py` 读请求体 `data_source`（`default`/`tdx`），经 `_resolve_source()` 选路径。`AppConfig.alt_sources` 配置 TDX 源路径。

## 知识库指针（Obsidian Vault）

跨项目的可复用模式、决策史与「血泪坑」沉淀在 Obsidian vault，**不重复本文件的操作护栏**——会过期的操作真相/护栏以本 CLAUDE.md 为准，vault 只补「这类怎么做」与「当初为什么这么定」。

**先检索再动手**（任何 agent 都能跑，跨项目查复用要点/血泪坑）：
`python F:\obsidian\Vault\scripts\vault_query.py 关键词 [关键词...]`

**触发 → 读哪篇**：

| 手上的活 | 去 vault 看 |
| --- | --- |
| 改数据管道 / 加数据源 / 断档 / 缺口 | `形态复盘引擎-数据基础设施.md` 血泪坑 + `Modules\多数据源主备降级.md` |
| 碰 subprocess / 编码 / GBK / 中文乱码 | `形态复盘…md` 血泪坑（Windows subprocess GBK 那条） |
| 打包 / 客户端分发 / 数据包 | `形态复盘…md` 端用户分发 + `Modules\桌面离线安装包打包.md` |
| 改前端 / UI / 视觉 | `Projects\观潮设计系统\00 索引.md` |
| 大规模重构 | `Modules\大规模代码重构方法论.md` + `Projects\大迭代重构.md` |
| 报告管理器（Sonetto） | `Projects\Sonetto 报告管理工具.md` |

- 本项目笔记根：`F:\obsidian\Vault\Projects\形态复盘引擎-数据基础设施.md`
- 复用模块总览：`F:\obsidian\Vault\Modules\模块总览.md` · 记录约定：`F:\obsidian\Vault\库规范.md`
