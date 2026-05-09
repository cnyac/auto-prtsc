# 股票池 & ETF 管理 — 前端设计对接文档

## 背景

形态复盘引擎启动器（launcher.py port 5002）已有 4 个面板采用 Material Design 3 暖陶土色系设计。现在需要新增第 5 个面板「选股建池」，包含股票池管理和 ETF 成分股提取两个功能。

## 设计系统摘要

从 launcher.py 内嵌 HTML 中提取的关键设计元素：

- **色板**：primary `#8f482f`（暖陶土），surface `#fcf9f6`（暖白纸色），surface-container `#f0edeb`，on-surface `#1c1c1a`
- **字体**：标题 STZhongsong/华文中宋，正文 STZhongsong/Times New Roman，数据 Times New Roman，代码系统等宽字体栈
- **组件**：`.card` 圆角 12px + border `#dac1ba`；`.btn-primary` 背景 primary 白色文字；`.btn-outline` 透明背景 primary 边框；`.market-seg` 圆角分段按钮
- **CSS 变量**：`--primary`, `--surface`, `--surface-container`, `--on-surface`, `--on-surface-variant`, `--outline-variant`, `--primary-container`, `--on-primary-container`
- **Tailwind CDN** 已加载（`cdn.tailwindcss.com`），可直接使用 Tailwind 类

## 面板 5：选股建池

### 功能 A：股票池管理

| API | 方法 | 说明 |
|-----|------|------|
| `/api/proxy/{A\|US}/api/pool` | GET | 返回 `{name, stocks:[{code,name,market?}]}` |
| `/api/proxy/{A\|US}/api/pool/add` | POST | Body: `{stocks:[{code,name,market}]}` → `{status,added[],skipped[],total}` |
| `/api/proxy/{A\|US}/api/pool/remove` | POST | Body: `{codes:[string]}` → `{status,removed[],total}` |
| `/api/proxy/{A\|US}/api/pool/search_all?q=` | GET | 全市场搜索，返回 `[{code,name}]` |

**交互需求**：
1. 显示当前池中股票数量 + 股票 chip 列表（code + name + 删除按钮）
2. 搜索输入框 + 下拉建议（搜索全市场，点击即添加到池）
3. 批量添加文本框（每行一个代码，一键批量添加）
4. 清空池按钮（带确认）
5. 市场切换（A股/美股，通过已有的 market-seg 组件）

### 功能 B：ETF 成分股提取

| API | 方法 | 说明 |
|-----|------|------|
| `/api/proxy/{A\|US}/api/etf/search?q=&market=A\|US` | GET | 搜索 ETF，返回 `[{code,name,category?}]` |
| `/api/proxy/{A\|US}/api/etf/constituents?code=&market=A\|US` | GET | 提取成分股，返回 `{etf_code, etf_name, market, stocks:[{code,name,weight,market}], total}` |
| `/api/proxy/{A\|US}/api/etf/import` | POST | Body: `{stocks, etf_code, etf_name, etf_market}` → `{status,added[],skipped[],pool_total}` |
| `/api/proxy/{A\|US}/api/etf/remove_by_source` | POST | Body: `{etf_code}` → `{status,removed[],pool_total}` |
| `/api/proxy/{A\|US}/api/etf/sources` | GET | 已导入记录，返回 `[{etf_code, etf_name, market, stock_count}]` |

**交互需求**：
1. ETF 搜索输入框 + 下拉建议 → 选中后显示 ETF 名称
2. 提取成分股按钮 → 展示成分股表格（code、name、weight、market，每行带 checkbox）
3. 全选/反选按钮 → 勾选导入到股票池
4. "一键批量导入全部" 按钮
5. 已导入记录列表（ETF code + name + 股票数量 + 删除按钮）
6. 批量 ETF 输入（每行一个代码，批量提取后在统一列表中勾选导入）
7. 美股 ETF 提示：仅返回前 10-25 大持仓

## 当前前端结构（需要扩展）

launcher.py 的 HTML_PAGE 结构：
```
TopNavBar (4 tab: 控制中心/形态匹配/数据管理/报告库)
  → 需新增第 5 个 tab：选股建池
Main Content
  panel-control    → 引擎启停
  panel-match      → 形态匹配
  panel-data       → 数据管理
  panel-reports    → 报告库
  → 需新增 panel-pool
BottomNavBar (引擎状态)
```

Tab 切换通过 JS 函数 `switchTab(name)` 实现，会显示对应 `panel-{name}` 并隐藏其他。

## 市场参数

所有代理 API 第一个路径段为市场代码：
- A 股：`/api/proxy/A/api/...`
- 美股：`/api/proxy/US/api/...`

前端维护全局变量 `poolMarket`，通过 market-seg 组件切换。
