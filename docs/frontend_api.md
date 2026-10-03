# 前端与外部 HTTP 接口

当前实现：`sonetto/launcher.py`、`sonetto/app_base.py`；根 `launcher.py` 保留启动入口。
端口、路径和现有返回结构保持兼容。本文件不固定股票数量或库日期，请调用状态接口获取。

## 服务与代理

- 启动器：`127.0.0.1:5002`，页面、进程控制、数据任务和报告代理。
- A 股：`a/app.py`，5000；美股：`us/app.py`，5001。
- 代理：`/api/proxy/A/<path>`、`/api/proxy/US/<path>`，转发 GET / POST 与查询参数。
- 报告代理：`/api/proxy/report/<market>/<filename>`；报告列表：同前缀 `/list`。

## 启动器接口

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/`、`/static/<path:filename>` | 页面 / 资源 |
| GET | `/api/status` | 引擎运行状态，以及 readonly / tdx_only |
| GET / POST | `/api/start/<market>`、`/api/stop/<market>` | A / US / all 的启停 |
| GET / POST | `/api/proxy/<market>/<path:subpath>` | 转发市场请求 |
| GET | `/api/proxy/report/<market>/<filename>` | 报告 HTML |
| GET | `/api/proxy/report/<market>/list` | 报告文件列表 |
| GET | `/api/data/status` | A / US / ETF / TDX 本地数据状态 |
| GET | `/api/data/progress` | 当前任务进度；`prev=1` 查询上一次 |
| POST | `/api/data/update?market=A或US或ETF` | 启动相应更新 |
| GET | `/api/data/log` | 日志；`which=prev` 查询上一次 |
| POST | `/api/data/stop` | 停止默认库更新任务 |
| POST | `/api/tdx/update` | 通达信库更新 |
| GET | `/api/tdx/update/status`、`/api/tdx/update/log` | 通达信任务状态 / 日志 |
| POST | `/api/semi_daily/run` | 上传 XLS 匹配，multipart/form-data |
| GET | `/reports/a/<filename>`、`/reports/us/<filename>` | 上传匹配报告 |

READONLY 模式禁止全池更新，TDX_ONLY 客户版美股更新保留豁免。
旧 `/api/data/extend` 已删除，不再提供向前扩展默认库的接口。

## 市场应用接口

下表通过代理访问，或直接访问 5000 / 5001。

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/`、`/api/status` | 市场标识 / 数据概要 |
| GET | `/api/pool` | 当前股票池 |
| POST | `/api/pool/add`、`/api/pool/remove` | 编辑池 |
| GET | `/api/pool/search_all` | 池编辑的标的搜索 |
| GET | `/api/etf/search`、`/api/etf/constituents` | ETF 搜索 / 成分读取 |
| POST | `/api/etf/import`、`/api/etf/remove_by_source` | 按 ETF 来源维护池 |
| GET | `/api/etf/sources` | 已导入的 ETF 来源 |
| GET | `/api/stocks?q=<关键词>` | 匹配目标搜索 |
| POST | `/api/cache/clear` | 清缓存 |
| GET | `/api/cache/stats` | 缓存状态 |
| POST | `/api/run` | 匹配并生成 HTML 报告 |
| POST | `/api/mirror` | 鉴往结果包，保持外部契约 |
| GET | `/reports/<path:filename>` | 报告文件 |
| GET | `/api/data_freshness` | manifest 新鲜度，缺 manifest 返回 404 |

旧市场 `/api/build`、`/api/update`、`/api/job_status` 已删除；更新统一走启动器或命令行。

## 匹配请求

```json
{"code":"600519","min_len":9,"max_len":12,"data_source":"default",
 "frequency":"D","use_volume":false,"use_ma":false,"use_recency":false,
 "include_partial_week":false,"include_intraday":false}
```

长度要求 `2 ≤ min_len ≤ max_len ≤ 150`。数据源为 default / tdx。
周期 D / W / W2D / 3D2D / M / M2D；未知周期回落 D，M 需要已有月线宽表。
盘中拼接仅 A 股启用。W2D / 3D2D / M2D 的成交额加权因量纲不一致而禁用，响应含提示。

成功响应包含 `status`、`message`、`report`（file_name / url / match_count / target_name），
按实际情况附带 forecast、intraday、data_completion 和各类 warning / note。

`/api/mirror` 接受 code、min_len、max_len、data_source，返回
`{status:"ok", payload:{target,cases,meta}}`；无信号时 payload 为 null。
它不联网补目标、不生成报告、不返回历史标的身份或算法细节；`jianwang` 默认直接调用 5000。

上传 XLS 的现有字段与规则见 `a/semi_daily_match.py` 和前端表单；支持 D / W / 3D2D，
成交额加权不生效，未完成周K默认剔除。
