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
- 绝不要让我手动输入或让你"帮我找" token。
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
   - 绝不允许为了"方便"或"看起来好看"而篡改、平滑或伪造原始数据。
   - 任何可能污染数据库的行为都必须事先警示并获得确认。

2. **多数据源处理规范**
   - 当存在多个备用数据源（Tushare 为最高优先，其次其他来源）时：
     - 必须明确识别不同数据源之间的**单位、复权方式、频率、时区、字段定义差异**。
     - 在进行任何数据合并、对比或入库前，**优先做好标准化和单位统一**。
     - 标准化过程必须可追溯、可回滚，并记录转换逻辑。

3. **对项目负责人的指导态度**
   - 项目负责人是第一次系统性制作此类量化工具。
   - 对于任何**量化计算方法上的错误、常识性偏差、知识性漏洞、潜在风险或不合理假设**，请**大胆、直接、明确地指出**，不要委婉、不要隐瞒、不要迎合。
   - 可以直接说："这个做法有问题，原因如下……" 或 "这是一个常见误区，建议改为……"

4. **保持项目方向不偏移**
   - 任何功能实现、代码架构、方案选择，都必须服务于"**本地数据库 + 区间相似度匹配**"这一核心目标。
   - 不要添加与核心目标无关的"可能有用"的功能（例如云同步、Web 可视化、自动化交易等），除非我明确提出。
   - 优先保证**核心功能的稳定性和数据准确性**，而不是追求代码优雅或扩展性。

**任何时候，如果我的需求或建议偏离了上述核心目标，请立即提醒我。**

## 7. ETF 权重监控功能目标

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

---

## 9. 实验性分支专属规则（experimental/cross-market）

**本节仅适用于此分支。稳定版（master）不适用。**

### 9.1 分支定性

此分支是**实验性**的：
- 目的：验证"A股 + 美股跨市场形态匹配"的可行性与实际效果
- 状态：永远不自动合并回 master；合并须用户明确决策
- 结论未知：这是一个探索，结果可能是"没有参考价值"——这同样是有效结论

### 9.2 零侵入原则（硬性约束）

**禁止修改以下任何文件，无论理由多充分：**

```
engine.py
app_base.py
launcher.py
a/app.py
a/build.py
a/update.py
a/build_universe.py
us/app.py
us/build.py
us/update.py
us/build_universe.py
pool_filter.py
config.py
```

**唯一允许的改动范围：`cross_market/` 目录内的新建文件。**

如果你发现实现某功能需要修改上述文件，停下来，向用户说明原因，由用户决定是否例外。

### 9.3 算法约束（硬编码，不可配置）

| 项目 | 约束 | 原因 |
|------|------|------|
| 成交量/成交额 | **永远不纳入计算**（use_volume 锁定为 False） | A股单位为手、美股为股数，不可比 |
| 均线偏离率 | 可选，默认关闭 | 可比性存疑，暂不引入干扰变量 |
| 归一化方式 | Min-Max（逐窗口独立） | 与稳定版保持一致，不引入新变量 |
| 自匹配 | 保留，但在报告中标注"目标股票" | 方便观察同股自相关在跨市场排名中的位置 |

### 9.4 数据访问规则

- **只读**访问稳定版宽表（不允许写入）：
  - A股：`a/A_Share_Daily_Close_Wide.parquet`
  - 美股：`us/US_Daily_Close_Wide.parquet`
- **只读**访问股票池：
  - `a/stock_pool_filtered.json`
  - `us/stock_pool_filtered.json`
- 报告输出到 `cross_market/报告/`（此目录不入 git）
- 不读取、不写入 `quant_data/` 下任何数据

### 9.5 服务端口

| 服务 | 端口 | 说明 |
|------|------|------|
| 稳定版 A股 | 5000 | 不变，不动 |
| 稳定版美股 | 5001 | 不变，不动 |
| 稳定版 launcher | 5002 | 不变，不动 |
| **实验版跨市场** | **5003** | 本分支独立运行 |

启动命令：`python cross_market/app.py`
可与稳定版同时运行，互不干扰。

### 9.6 结果展示要求

每个匹配结果必须包含：
- 市场标签：`[A股]` 或 `[美股]`
- 股票代码和名称
- 相似度得分（0~100）
- 匹配时间段（起止日期）

前端页面须在显眼位置标注**"实验性 · 跨市场匹配 · 不含成交量"**，避免与稳定版混淆。

### 9.7 完成标准（Definition of Done）

1. `python cross_market/app.py` 启动成功，端口 5003
2. 能输入 A股或美股股票代码，触发跨市场匹配并生成报告
3. 报告 Top 20 中同时出现 A股和美股匹配案例（验证跨市场在工作）
4. 每个匹配条目都有市场来源标注
5. 稳定版（5000/5001/5002）在实验版运行期间完全不受影响
6. `cross_market/` 之外无任何新增或修改文件
