# 形态复盘引擎 — 鉴往 / The Mirror

本地量化分析工具：选一只股票的最近几根K线，在全市场历史数据里找走势最相似的片段，生成 HTML 报告。

- 市场：A 股（Tushare）、美股（yfinance）、大宗商品
- 运行：Windows 本地，Python 3.x，`python launcher.py` → `http://127.0.0.1:5002`

> AI 开发约束见 `CLAUDE.md`（数据源优先级、更新命令、前端护栏等）。

---

## 快速启动

### 开发环境与测试

项目使用独立 `.venv`，避免系统 Python、Anaconda 与打包运行时互相污染：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\bootstrap.ps1
powershell -ExecutionPolicy Bypass -File scripts\test.ps1
```

`bootstrap.ps1` 会探测 F 盘但不会要求它在线。`test.ps1` 依次运行 Ruff、仓库卫生检查和 pytest，
并禁用仓库内 pytest 缓存，
不会读取或更新行情数据库。默认安装端用户运行时依赖；需要运行全量建库和维护脚本时使用
`scripts\bootstrap.ps1 -FullRuntime` 安装完整数据源依赖。

清理缓存默认只预览；构建产物和日志必须显式选择，行情库、报告、`.env` 与断点状态不在清理范围：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\clean_workspace.ps1
powershell -ExecutionPolicy Bypass -File scripts\clean_workspace.ps1 -IncludeBuilds -IncludeLogs -Apply
```

### 首次初始化

```bash
# 1. 配置凭证
cp .env.example .env   # 默认源填 TUSHARE_TOKEN；TDX 单标的补缺填长桥三件套

# 2. A 股全量建库
python a/build_universe.py
python pool_filter.py --market A
python a/build.py --from-universe

# 3. 美股（可选）
python us/build_universe.py
python pool_filter.py --market US
python us/build.py --from-universe
```

### 日常使用

```bash
python launcher.py                          # 启动服务
python a/update.py --catch-up               # 补齐缺失交易日（推荐）
python us/update.py                         # 美股日常增量（按需）
```

使用通达信库时，如果全库落后，匹配前会用长桥日 K 临时补齐当前目标到最近完整收盘日，再由腾讯接口拼接盘中当天。长桥数据不写入 `tdx_db`；价格、成交量和成交额必须先与 TDX 重叠日对账成功，否则会拒绝补缺并提示更新通达信库。

长桥凭证用开发者后台生成的三件套 `LONGBRIDGE_APP_KEY/APP_SECRET/ACCESS_TOKEN`，写入 `%APPDATA%\Sonetto\.env`（或项目根 `.env`）。Access Token 有效期 3 个月，过期报 401004 后去后台重置再填回。不要配 OAuth / REGION（lb_sg 账户行情后端未开通，详见 CLAUDE.md）。长桥失败时自动降级 Tushare（需 `TUSHARE_TOKEN`）→ baostock（免凭证），各源均须通过 TDX 重叠日单位校准。

---

## 界面操作

1. 选市场（A 股 / 美股）→ 搜索股票
2. 设形态长度（默认 9~12 根 K 线，最长 150）
3. 可选勾选「成交额加权」「均线偏离率」「近因加权」
4. 点「运行」→ 报告链接

### 匹配模式

| 模式 | 适用场景 |
|---|---|
| 纯价格（默认） | 只看 K 线形状，最快 |
| 成交额加权 | 量价配合相似 |
| 均线偏离率加权 | 关注均线位置 |
| 成交额 + 均线 | 最严格 |

**近因加权**是可叠加的独立开关，不是第五种模式：勾上之后，越靠近今天的 K 线在相似度里
占的分量越大（半衰期 = 窗口长度的一半，末端权重约为首端的 4 倍），作用于上表中已启用的
全部通道。适合「更在意最近这段走势像不像」的场景。**不勾选时匹配结果与以往完全一致。**

### 日内匹配

从同花顺导出 XLS（列名：`日期/开盘/最高/最低/收盘/成交量/成交额`），上传到「日内匹配」Tab，选市场和频率。

「均线偏离率」「近因加权」与主力匹配同一实现，可照常勾选。「成交额加权」在日内路径**恒不生效**——
XLS 末根是当日盘中的未完成成交量，与宽表的全日成交量量纲不可比，勾了也会被如实忽略并在报告里标明。

选周线时多一个「包含未完成周K」开关：XLS 末根本身就是盘中未完成的一天，降周线后末周几乎必然残缺，
因此**默认剔除**这根残缺周K；勾选保留时报告里会标注数据可能在本周内继续变化。

### 报告文件名

`YYYYMMDD_代码_名称.html`（日线）/ `YYYYMMDD_代码_名称_周线.html`（周线与周K→日K）。
日线刻意不加后缀，与历史报告逐字一致。两种都能被 Sonetto 报告管理器正常收录。
周线与周K→日K在文件名上不区分，二者的差别由报告内的频率 badge 承载。

---

## 报告

存放于 `a/报告/` 和 `us/报告/`。独立 HTML 文件，可离线查看。

- 相似度 ≥85% 有参考价值
- 「存图(ZIP)」批量导出 PNG，「存档网页」保存离线单文件

---

## 目录结构

```
launcher.py          统一入口 (port 5002)
engine.py            核心算法：向量化相似度匹配
app_base.py          Flask app 工厂（A/US 共用）
a/                   A 股子系统（app.py port 5000, update.py, build.py）
us/                  美股子系统（app.py port 5001, update.py, build.py）
quant_data/          数据存储（slices/ + index_slices/ + etf_slices/ + us/slices/）
tdx_db/              通达信双库（可选）
templates/           前端（观潮设计系统，暗色 zinc 主题）
report-manager/      独立分发的报告管理器（Electron，与匹配程序分开打包分开升级）
scripts/             维护脚本（一次性数据修复等）
```

---

## Sonetto 报告管理器

独立 Electron 程序，管理引擎生成的 HTML 报告：按行业栏目归类、K 线图浏览、删除/撤销、保存。与匹配程序（引擎+前端）完全分离分发，各自独立安装升级。

```bash
cd report-manager && npm install && npm start       # 开发
cd report-manager && npm run build                  # 打包 .exe
```

详见 `report-manager/用户手册.html`。

---

## 端用户版打包

`python build_client.py all` 一条命令生成端用户分发的两件套（匹配程序 zip + 数据包 7z），详见 `docs/打包发布指南.md`。

旧的 Electron/NSIS 单体打包脚本已经退役；端用户分发统一使用 `build_client.py`。

---

## 注意事项

- 仅供个人研究，不构成投资建议
- 历史相似形态不代表未来走势重演
- 不要在交易时段（9:30-15:00）更新数据
