# 形态复盘引擎 — 鉴往 / The Mirror

本地行情库 + 历史形态匹配 + 离线 HTML 报告。支持 A 股、美股及库内大宗商品。

## 启动与开发

Windows PowerShell：

```powershell
# 开发环境；需要全量数据管道时加 -FullRuntime
powershell -ExecutionPolicy Bypass -File scripts\dev\bootstrap.ps1 -FullRuntime
powershell -ExecutionPolicy Bypass -File scripts\dev\test.ps1

# 日常启动
.venv\Scripts\python.exe launcher.py
```

已有运行环境仍可用 `python launcher.py`。浏览器地址 `http://127.0.0.1:5002`。
A 股 / 美股子应用端口仍为 5000 / 5001。
客户版按 [客户安装手册](客户安装手册.md) 解压软件与数据包，再运行 `启动.bat`。

开发规则见根 `AGENTS.md`；模块用途见 [项目结构](项目结构.md)；数据与运行护栏见 `docs/运行护栏.md`。

## 数据与日常操作

新机器使用已有数据包或拷贝完整行情库。本仓库没有默认库从零建库脚本。
开发目录的切片库放 `data/quant_data/`，通达信库放 `data/tdx_db/`；宽表、池、名称仍在 `a/` / `us/`。
需要重建宽表时：

```powershell
python a/build.py --from-universe
python us/build.py --from-universe
```

日常更新可通过网页「数据管理」，也可执行：

```powershell
python a/update.py
python us/update.py
python scripts/tdx/tdx_update.py
```

只在主项目目录运行真实更新；工作树不共享数据库与凭证。
默认库与通达信库分别存储，不能混写。数据单位与复权约束见 [数据口径](数据口径.md)，
已知缺陷与事故记录见 [数据待办](数据待办.md)。

网页「形态匹配」支持数据库目标与上传 XLS 两种目标来源。日线、周线、月线及组合周期的实际可用性由市场与现有宽表决定。
成交额、均线偏离率、近因加权使用现有规则；跨周期量纲不一致时禁用成交额加权。
上传原表默认每行一根K线直接匹配日线库，任意周期无需改表或填写代码名称。量能形状加权自动选择成交量/总手/金额等最完整列，缺失位置忽略并降低权重。详见 [原表导入](原表导入.md)。数据库周期转换的「包含未完成K」默认关闭。

## 报告与外部接口

报告存放在根目录 `reports/a/`、`reports/us/`，可离线查看、导出图片或保存网页。
日线文件名保持 `YYYYMMDD_代码_名称.html`；其他周期后缀放在名称后，兼容报告管理器。

- [前端接口](frontend_api.md)：启动、代理、匹配、股票池和数据任务。
- [ETF 数据管道](ETF_PIPELINE.md)：`etf_cc` / `mark_cc` 的 Python 数据接口。
- `etf_data_api.py`、`config.py`、`trade_cal.py` 继续保留在根目录供外部导入。

报告管理器独立运行与升级：

```powershell
Set-Location report-manager
npm install
npm start
# 打包：npm run build
```

## 打包与清理

客户软件和数据包入口仍为 `python scripts/dev/build_client.py all`，具体步骤见 [打包发布指南](打包发布指南.md)。
软件源码按显式白名单复制，维护脚本和实验不会自动混入客户包。

缓存清理默认只预览：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\dev\clean_workspace.ps1
# 确认预览后清缓存
powershell -ExecutionPolicy Bypass -File scripts\dev\clean_workspace.ps1 -Apply
```

`-IncludeBuilds` / `-IncludeLogs` 分别选择构建产物 / 日志。行情库、报告、上传原件、断点与目录链接均被排除。

网页源文件统一放在 `web/templates/`、`web/static/`。运行产物统一放在 `runtime/`：
logs（日常日志）、semi_daily_data（上传原件）、.update_state（更新断点）、etf_weight_reports（历史产物）。
HTTP 的 `/static/` 地址、报告 URL 和原启动命令保持不变。

仅供个人研究；历史相似形态不代表未来走势重演。
