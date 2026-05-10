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

## 7. ETF 权重监控功能目标

**功能定位：**
在现有 ETF 权重获取功能基础上衍生，新增每日自动化监控模块，独立于形态匹配主功能运行。

**核心目标：**
- 每日追踪 A 股和美股市场主流 ETF 前 10 大权重股的权重数值
- 与前一日数据对比，检测权重的显著异常变动
- 生成结构化的每日权重变化报告并推送给用户

**本地数据存储：**
- 为每只被追踪的 ETF 单独建立权重日表，按日追加，记录该 ETF 当日前 10 大成分股及其权重
- 存储格式与现有体系一致（parquet 或 json），不依赖云端

**报告节奏（每周）：**
- 每个交易日生成一份**日报**，共 5 份
- 每周最后一个交易日（通常为周五）额外生成一份**周报**，回顾本周各 ETF 权重变化趋势
- 周报在当日日报基础上附加，不替代日报

**A 股与美股时差对齐规则：**
- 日报在 A 股收盘后触发生成
- A 股数据取**当日**（T 日）；美股数据取**前一交易日**（T-1 日），因为美股收盘时间晚于 A 股报告生成时间
- 示例：周二报告 = 周二 A 股权重变化 + 周一美股权重变化
- 周一日报中的美股数据对应上周五美股收盘数据

**实现约束：**
1. **数据源**：A 股 ETF 权重严格优先使用 Tushare；美股 ETF 权重可使用 yfinance 等公开源
2. **异常检测**：基于统计或阈值方法（如单日权重变动超过 X%），不引入复杂模型
3. **报告**：输出为本地 HTML 或文本文件，与现有报告风格一致；不做邮件/推送等外部集成，除非明确要求
4. **复用**：优先复用现有 ETF 相关代码，不重复造轮子