# Everything Claude Code (ECC) v2.0.0-rc.1 指令大全

> 全局安装路径：`~/.claude/plugins/`  
> 官网：https://ecc.tools  
> GitHub：https://github.com/affaan-m/everything-claude-code

ECC 提供了 **48 个专业子代理**、**182 项技能**、**68 条命令** 和 **自动化钩子**，全面增强 Claude Code 的能力。

---

## 如何使用 ECC 命令

在 Claude Code 会话中直接输入斜杠命令即可：

```
/everything-claude-code:plan "添加用户登录功能"
```

如果你的项目启用了 ECC 的别名，也可以使用简写形式：

```
/ecc:plan "添加用户登录功能"
```

---

## 一、核心工作流命令

| 命令 | 功能 | 中文说明 |
|------|------|----------|
| `/plan` | 实施规划 | 重新阐述需求、评估风险并创建分步实施计划。在接触任何代码之前等待用户确认 |
| `/code-review` | 代码审查 | 对未提交的更改进行全面的安全性和质量审查，检测密码泄露、SQL注入、XSS等 |
| `/build-fix` | 构建错误修复 | 以最小、安全的更改逐步修复构建和类型错误 |
| `/refactor-clean` | 重构清理 | 通过测试验证安全识别和删除死代码 |
| `/quality-gate` | 质量门禁 | 按需对文件或项目范围运行 ECC 质量管道，支持 `--fix` 和 `--strict` 参数 |
| `/test-coverage` | 测试覆盖率 | 分析测试覆盖率，识别缺口，生成缺失测试以达到 80%+ 覆盖率 |
| `/update-docs` | 更新文档 | 将文档与代码库同步，从单一事实来源文件生成参考文档 |
| `/update-codemaps` | 更新代码地图 | 分析代码库结构并生成简洁的架构文档（含过期检测） |

---

## 二、语言专用命令

### Python

| 命令 | 功能 | 中文说明 |
|------|------|----------|
| `/python-review` | Python 代码审查 | 全面的Python代码审查，确保符合 PEP 8 标准、类型提示、安全性及 Pythonic 惯用法 |

### Go

| 命令 | 功能 | 中文说明 |
|------|------|----------|
| `/go-review` | Go 代码审查 | 全面的Go代码审查，涵盖惯用模式、并发安全、错误处理和安全性 |
| `/go-test` | Go TDD | 为Go强制执行TDD工作流：先写表驱动测试，再实现，验证 80%+ 覆盖率 |
| `/go-build` | Go 构建修复 | 逐步修复Go构建错误、go vet 警告和 linter 问题 |

### Rust

| 命令 | 功能 | 中文说明 |
|------|------|----------|
| `/rust-review` | Rust 代码审查 | 全面的Rust代码审查，涵盖所有权、生命周期、错误处理、unsafe代码使用 |
| `/rust-test` | Rust TDD | 为Rust强制执行TDD工作流：先写测试，再实现，验证 80%+ 覆盖率 |
| `/rust-build` | Rust 构建修复 | 逐步修复 Rust 构建错误、借用检查器问题和依赖问题 |

### C++

| 命令 | 功能 | 中文说明 |
|------|------|----------|
| `/cpp-review` | C++ 代码审查 | 全面的 C++ 代码审查，涵盖内存安全、现代 C++ 惯用法、并发性和安全性 |
| `/cpp-test` | C++ TDD | 为 C++ 强制执行 TDD 工作流：先编写 GoogleTest 测试，再实现，验证覆盖率 |
| `/cpp-build` | C++ 构建修复 | 逐步修复C++构建错误、CMake问题和链接器问题 |

### Kotlin

| 命令 | 功能 | 中文说明 |
|------|------|----------|
| `/kotlin-review` | Kotlin 代码审查 | 全面的Kotlin代码审查，涵盖惯用模式、空安全、协程安全和安全性 |
| `/kotlin-test` | Kotlin TDD | 为Kotlin强制执行TDD工作流：先编写 Kotest 测试，再实施，验证覆盖率 |
| `/kotlin-build` | Kotlin 构建修复 | 逐步修复 Kotlin/Gradle 构建错误、编译器警告和依赖项问题 |

### Java

| 命令 | 功能 | 中文说明 |
|------|------|----------|
| `/gradle-build` | Gradle 构建修复 | 修复 Android 和 KMP 项目的 Gradle 构建错误 |

---

## 三、多模型协同命令（CCG）

| 命令 | 功能 | 中文说明 |
|------|------|----------|
| `/multi-plan` | 多模型规划 | 多模型协同规划 — 上下文检索 + Codex/Gemini 双模型分析 → 生成实施计划 |
| `/multi-execute` | 多模型执行 | 多模型协同执行 — 从计划获取原型 → Claude 重构实施 → 多模型审计交付 |
| `/multi-backend` | 后端多服务编排 | 后端聚焦的多模型工作流 |
| `/multi-frontend` | 前端多服务编排 | 前端聚焦的多模型工作流 |
| `/multi-workflow` | 通用多服务工作流 | 完整的多模型开发工作流 |

---

## 四、服务管理与部署

| 命令 | 功能 | 中文说明 |
|------|------|----------|
| `/pm2` | PM2 服务管理 | 自动分析项目并生成 PM2 服务命令（前端/后端/数据库），支持 Windows |
| `/model-route` | 模型路由 | 根据任务复杂度和预算推荐最佳模型层级（Haiku/Sonnet/Opus） |
| `/setup-pm` | 包管理器设置 | 配置首选包管理器（npm/pnpm/yarn/bun） |

---

## 五、会话管理

| 命令 | 功能 | 中文说明 |
|------|------|----------|
| `/sessions` | 会话历史 | 管理Claude Code会话历史：列出、加载、设置别名、查看元数据 |
| `/save-session` | 保存会话 | 将当前会话状态保存到 `~/.claude/session-data/` 以便未来恢复 |
| `/resume-session` | 恢复会话 | 从 `~/.claude/session-data/` 加载最新会话，从上一次结束的地方继续 |
| `/claw` | NanoClaw REPL | 启动 NanoClaw v2 — ECC 持久、零依赖的 REPL，具备模型路由、技能热加载、分支、压缩、导出和指标 |

---

## 六、持续学习系统

| 命令 | 功能 | 中文说明 |
|------|------|----------|
| `/instinct-status` | 查看本能 | 展示已学习的本能（项目 + 全局），显示置信度 |
| `/instinct-import` | 导入本能 | 从文件或 URL 导入本能到项目/全局作用域 |
| `/instinct-export` | 导出本能 | 将项目/全局范围的本能导出到文件 |
| `/evolve` | 本能进化 | 分析本能并建议或生成进化结构，将相关本能聚类为技能 |
| `/learn` | 学习模式 | 从会话中提取可重用模式 |
| `/learn-eval` | 学习+评估 | 从会话中提取可重用模式，在保存前自我评估质量，确定正确的保存位置 |
| `/prune` | 清理本能 | 删除超过 30 天且从未被提升的待处理本能 |
| `/promote` | 提升本能 | 将项目范围的本能推广到全局范围 |
| `/projects` | 项目列表 | 列出已知项目及其本能统计数据 |
| `/skill-create` | 技能创建 | 分析本地 Git 历史以提取编码模式并生成 SKILL.md 文件 |
| `/skill-health` | 技能健康度 | 显示技能组合健康仪表板，包含图表和分析 |
| `/rules-distill` | 规则提炼 | 扫描技能以提取跨领域原则并将其提炼为规则 |

---

## 七、循环与自动化

| 命令 | 功能 | 中文说明 |
|------|------|----------|
| `/loop-start` | 启动循环 | 启动受管理的自主循环模式，支持 `sequential`、`continuous-pr`、`rfc-dag`、`infinite` 模式 |
| `/loop-status` | 循环状态 | 检查活动循环状态和检查点 |

---

## 八、审计与评估

| 命令 | 功能 | 中文说明 |
|------|------|----------|
| `/harness-audit` | 工具链审计 | 运行确定性仓库框架审计并返回优先级评分卡（7 个类别，满分 70 分） |
| `/context-budget` | 上下文预算 | 分析跨代理、技能、MCP 服务器和规则的上下文窗口使用情况，减少令牌开销 |

---

## 九、其他实用命令

| 命令 | 功能 | 中文说明 |
|------|------|----------|
| `/aside` | 附带提问 | 在不打断或丢失当前任务上下文的情况下，快速回答附带问题。回答后自动恢复工作 |
| `/docs` | 文档查询 | 通过 Context7 查找库或主题的当前文档 |
| `/e2e` | 端到端测试 | 使用 Playwright 生成并运行端到端测试，捕获截图/视频/跟踪 |
| `/tdd` | TDD 工作流 | 强制执行测试驱动开发工作流：先搭建接口，生成测试，实现最小化代码，确保 80%+ 覆盖率 |
| `/verify` | 验证循环 | 持续验证（构建、测试、代码检查、类型检查、安全） |
| `/eval` | 评估 | 评估驱动的开发（请优先使用 eval-harness 技能） |
| `/orchestrate` | 多智能体编排 | 针对多智能体工作流的顺序和 tmux/worktree 编排指南 |
| `/checkpoint` | 检查点 | 保存验证状态（用于评估循环） |
| `/prompt-optimize` | 提示优化 | 分析草稿提示，输出经过优化、富含 ECC 的版本（仅分析，不执行） |
| `/devfleet` | DevFleet 编排 | 通过 Claude DevFleet 协调并行代理——从自然语言规划项目，在隔离工作树中调度代理 |

---

## 十、Hooks（钩子）系统

ECC 的钩子通过 `hooks/hooks.json` 自动加载，覆盖以下事件类型：

| 钩子类型 | 触发时机 | 用途 |
|----------|----------|------|
| **PreToolUse** | 工具执行前 | 验证、安全提醒（如 tmux 提醒、git push 审查） |
| **PostToolUse** | 工具执行后 | 自动格式化、TypeScript 检查、console.log 警告 |
| **UserPromptSubmit** | 用户发送消息时 | 密钥检测（sk-、ghp_ 等模式） |
| **Stop** | Claude 完成响应时 | 检查修改文件、保存状态 |
| **PreCompact** | 上下文压缩前 | 将重要状态保存到文件 |
| **SessionStart** | 会话开始时 | 自动加载之前的上下文 |
| **SessionEnd** | 会话结束时 | 持久化学习成果到文件 |

可通过环境变量控制钩子运行时行为：

```bash
export ECC_HOOK_PROFILE=standard    # 严格度：minimal | standard | strict
export ECC_DISABLED_HOOKS="pre:bash:tmux-reminder,..."  # 临时禁用特定钩子
```

---

## 十一、子代理（Agents）参考

ECC 的 48 个子代理可通过命令自动调用，也可手动委托任务：

### 通用代理

| 代理 | 用途 | 适用场景 |
|------|------|----------|
| **planner** | 实现规划 | 复杂功能、重构 |
| **architect** | 系统设计与可扩展性 | 架构决策 |
| **tdd-guide** | 测试驱动开发 | 新功能、错误修复 |
| **code-reviewer** | 代码质量与可维护性 | 编写/修改代码后 |
| **security-reviewer** | 漏洞检测 | 提交前、敏感代码 |
| **build-error-resolver** | 修复构建/类型错误 | 构建失败时 |
| **e2e-runner** | 端到端 Playwright 测试 | 关键用户流程 |
| **refactor-cleaner** | 死代码清理 | 代码维护 |
| **doc-updater** | 文档和代码地图更新 | 更新文档时 |
| **docs-lookup** | 文档和 API 参考研究 | 库/API 文档问题 |
| **chief-of-staff** | 沟通分类与草拟 | 多渠道邮件、Slack 等 |
| **loop-operator** | 自主循环执行 | 安全运行循环、监控停滞 |
| **harness-optimizer** | 工具链配置调优 | 可靠性、成本、吞吐量 |
| **code-explorer** | 代码库探索 | 只读的代码库证据收集 |
| **code-simplifier** | 代码简化 | 简化复杂代码 |
| **silent-failure-hunter** | 静默失败检测 | 查找隐藏 bug |

### 语言专用代理

| 代理 | 用途 |
|------|------|
| **typescript-reviewer** | TypeScript/JavaScript 代码审查 |
| **python-reviewer** | Python 代码审查 |
| **go-reviewer** | Go 代码审查 |
| **go-build-resolver** | Go 构建错误修复 |
| **rust-reviewer** | Rust 代码审查 |
| **rust-build-resolver** | Rust 构建错误修复 |
| **cpp-reviewer** | C++ 代码审查 |
| **cpp-build-resolver** | C++ 构建错误修复 |
| **java-reviewer** | Java/Spring Boot 代码审查 |
| **java-build-resolver** | Java/Maven/Gradle 构建错误修复 |
| **kotlin-reviewer** | Kotlin/Android/KMP 代码审查 |
| **kotlin-build-resolver** | Kotlin/Gradle 构建错误修复 |
| **csharp-reviewer** | C# 代码审查 |
| **database-reviewer** | PostgreSQL/Supabase 专家（模式设计、查询优化） |
| **pytorch-build-resolver** | PyTorch 运行时/CUDA/训练错误修复 |
| **flutter-reviewer** | Flutter 代码审查 |
| **dart-build-resolver** | Dart 构建错误修复 |

### 其他专业代理

| 代理 | 用途 |
|------|------|
| **a11y-architect** | 无障碍性架构设计 |
| **comment-analyzer** | 注释分析 |
| **conversation-analyzer** | 对话分析 |
| **healthcare-reviewer** | 医疗代码审查 |
| **opensource-forker** | 开源分叉 |
| **opensource-packager** | 开源打包 |
| **opensource-sanitizer** | 开源净化 |
| **performance-optimizer** | 性能优化 |
| **pr-test-analyzer** | PR 测试分析 |
| **seo-specialist** | SEO 专家 |
| **type-design-analyzer** | 类型设计分析 |

---

## 十二、技能（Skills）目录

ECC 提供了 182 项技能，按领域分类。常用技能包括：

### 开发模式

| 技能 | 说明 |
|------|------|
| `coding-standards` | 通用编码标准 |
| `tdd-workflow` | TDD 方法论 |
| `e2e-testing` | Playwright 端到端测试 |
| `security-review` | 安全检查清单 |
| `verification-loop` | 持续验证 |
| `eval-harness` | 评估驱动的开发 |
| `search-first` | 先调研后编码的工作流 |
| `strategic-compact` | 上下文管理（压缩策略） |

### 后端框架

| 技能 | 说明 |
|------|------|
| `backend-patterns` | API、数据库与缓存模式 |
| `django-patterns` | Django 模式、模型与视图 |
| `django-tdd` | Django TDD 工作流 |
| `springboot-patterns` | Java Spring Boot 模式 |
| `laravel-patterns` | Laravel 架构模式 |
| `nestjs-patterns` | NestJS 模式 |
| `golang-patterns` | Go 惯用法与最佳实践 |
| `rust-patterns` | Rust 模式 |
| `python-patterns` | Python 习惯用法与最佳实践 |
| `database-migrations` | 迁移模式（Prisma、Drizzle、Django、Go） |
| `api-design` | REST API 设计、分页与错误响应 |

### 前端框架

| 技能 | 说明 |
|------|------|
| `frontend-patterns` | React/Next.js 模式 |
| `frontend-slides` | HTML 幻灯片与 PPTX 转 Web 演示 |
| `design-system` | 设计系统 |
| `swiftui-patterns` | SwiftUI 模式 |
| `dart-flutter-patterns` | Dart/Flutter 模式 |
| `compose-multiplatform-patterns` | Compose Multiplatform 模式 |

### 安全

| 技能 | 说明 |
|------|------|
| `security-scan` | AgentShield 安全审计集成（1282 项测试） |
| `django-security` | Django 安全最佳实践 |
| `laravel-security` | Laravel 安全最佳实践 |
| `springboot-security` | Spring Boot 安全 |
| `ecc-tools-cost-audit` | ECC 工具成本审计 |
| `safety-guard` | 安全防护 |

### 持续学习与 AI

| 技能 | 说明 |
|------|------|
| `continuous-learning` | 从会话中自动提取模式 |
| `continuous-learning-v2` | 基于直觉的学习与置信度评分 |
| `iterative-retrieval` | 子代理渐进式上下文优化 |
| `deep-research` | 多源研究、综合和来源归属 |
| `prompt-optimizer` | 提示词优化 |
| `context-budget` | 上下文预算管理 |
| `cost-aware-llm-pipeline` | LLM 成本优化与模型路由 |
| `token-budget-advisor` | Token 预算建议 |

### 内容创作

| 技能 | 说明 |
|------|------|
| `article-writing` | 按指定风格撰写长文 |
| `content-engine` | 多平台内容生成与复用 |
| `market-research` | 市场、竞品与投资人研究 |
| `investor-materials` | 融资演示文稿与财务模型 |
| `investor-outreach` | 个性化融资沟通与跟进 |
| `brand-voice` | 来源驱动的写作风格提取 |
| `video-editing` | AI 辅助视频编辑工作流 |
| `manim-video` | 数学动画视频生成 |
| `remotion-video-creation` | React 视频创建 |

---

## 十三、快速入门示例

### 启动新功能

```
/everything-claude-code:plan "使用 OAuth 添加用户身份验证"
                                  → 规划器创建实现蓝图
/everything-claude-code:tdd      → tdd-guide 强制执行先写测试
/everything-claude-code:code-review  → 代码审查员检查你的工作
```

### 修复 Bug

```
/tdd                    → 先编写一个能复现问题的失败测试
                        → 实现修复，验证测试通过
/code-review            → code-reviewer：捕捉回归问题
```

### 准备生产环境

```
/security-scan          → security-reviewer: OWASP Top 10 审计
/e2e                    → e2e-runner: 关键用户流程测试
/test-coverage          → 验证 80%+ 覆盖率
```
