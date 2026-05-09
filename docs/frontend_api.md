# 形态复盘引擎 · 前端对接文档

## 架构概览

三个 Flask 后端，一个总启动器：

```
launcher.py (port 5002)        ← 负责启动/停止 A股和美股引擎，数据管理
    ├── 代理 /api/proxy/A/<path>  →  A股引擎 (port 5000)
    └── 代理 /api/proxy/US/<path> → 美股引擎 (port 5001)

a/app.py (port 5000)           ← A股形态匹配引擎
us/app.py (port 5001)          ← 美股形态匹配引擎
```

## 前端需要实现的 3 个面板

### 面板 1：引擎控制区

启动/停止 A 股和美股的后端引擎进程。

**API（launcher.py）：**

| 端点 | 方法 | 说明 |
|------|------|------|
| `/api/status` | GET | 返回 `{A: {running, port, label}, US: {running, port, label}}` |
| `/api/start/A` 或 `/api/start/US` 或 `/api/start/all` | POST | 启动引擎 |
| `/api/stop/A` 或 `/api/stop/US` 或 `/api/stop/all` | POST | 停止引擎 |

### 面板 2：形态匹配运算区

通过启动器的代理 API 转发到实际引擎。

**API（launcher.py 代理）：**

| 端点 | 方法 | 说明 |
|------|------|------|
| `/api/proxy/<market>/api/stocks?q=<搜索词>` | GET | 股票搜索，返回 `[{code, name}]` |
| `/api/proxy/<market>/api/run` | POST | 运行匹配。Body: `{code, min_len, max_len}` |
| `/api/proxy/report/<market>/<filename>` | GET | 获取 HTML 报告 |

**`/api/run` 响应示例：**
```json
{
  "status": "ok",
  "message": "报告生成完毕，共 20 条匹配。",
  "report": {
    "file_name": "20260506_600519_贵州茅台.html",
    "match_count": 20
  }
}
```

功能需求：市场切换（A/US）、股票搜索带下拉建议、长度滑块（min 5~30, max 5~30, 联动）、运行按钮、加载动画、报告链接。

### 面板 3：数据管理区

A 股和美股分开显示各自数据状态，各有独立操作。

**API（launcher.py）：**

| 端点 | 方法 | 说明 |
|------|------|------|
| `/api/data/status` | GET | 返回 `{A: {stock_count, earliest_date, latest_date}, US: {...}}` |
| `/api/data/progress` | GET | 爬虫进度 `{phase, progress_pct, current, total, errors}` |
| `/api/data/extend` | POST | Body: `{extend_to: "20100101", market: "A"}` |
| `/api/data/update?market=A|US` | POST | 增量更新 |
| `/api/data/log` | GET | 爬虫日志全文 |
| `/api/data/stop` | POST | 停止爬虫 |

### app_base.py（A股/美股引擎后端）API

这些通过 launcher.py 的 `/api/proxy/<market>/` 前缀访问。

| 端点 | 请求 | 响应 | 用途 |
|------|------|------|------|
| `/api/pool` | GET | `{name, stocks:[{code,name}]}` | 当前股票池 |
| `/api/run` | POST | `{status, message, report}` | 运行匹配 |
| `/api/build` | POST | `{status, message}` | 全量建库 |
| `/api/update` | POST | `{status, message}` | 增量更新 |

## 关键数据

- **A 股过滤池**：`a/stock_pool_filtered.json` — **1125 只**
- **美股过滤池**：`us/stock_pool_filtered.json` — **866 只**
- **A 股宽表**：3963 交易日 × 1125 列，2010-01-04 ~ 今
- **美股宽表**：4109 交易日 × 866 列，2010-01-04 ~ 今

## 文件清单（给前端 AI）

```
项目根目录/
├── launcher.py          # 主启动器，所有 API + 当前前端（需重做）
├── app_base.py          # A股/美股引擎共享后端 API
├── a/app.py             # A股引擎配置
├── us/app.py            # 美股引擎配置
├── engine.py            # 核心算法入参/出参
└── docs/frontend_api.md # 本文档
```
