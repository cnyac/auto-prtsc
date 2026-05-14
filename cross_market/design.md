# 跨市场形态匹配 — 设计文档

**分支：** `experimental/cross-market`
**状态：** 实验性，不用于生产
**最后更新：** 2026-05-12

---

## 一、目标与边界

### 目标
提供一个独立的 Web 服务（端口 5003），允许用户输入任意 A股或美股股票代码，在 **A股（~1125只）+ 美股（~866只）合并池**中进行纯价格形态匹配，探索跨市场相似案例。

### 不在范围内
- 成交量/成交额纬度匹配（永远禁用）
- 修改或替换稳定版任何功能
- 自动与 launcher.py 集成
- 任何数据写入操作（只读访问稳定版宽表）

---

## 二、架构概览

```
用户浏览器 (http://localhost:5003)
         │
         ▼
cross_market/app.py          Flask, port 5003
         │
         ├── GET  /           → 返回前端 HTML（内联，参考 launcher.py 风格）
         ├── GET  /api/search → 在 A股 + 美股两个 json 中搜索股票
         ├── POST /api/run    → 触发跨市场匹配
         ├── GET  /api/reports→ 列出 cross_market/报告/ 下的 HTML 文件
         └── GET  /report/<f> → 提供报告文件
                  │
                  ▼
         cross_market/engine_cross.py
                  │
         ┌────────┴────────┐
         │                 │
         ▼                 ▼
  engine.py 核心函数    engine.py 核心函数
  （A股宽表）            （美股宽表）
         │                 │
         └────────┬────────┘
                  ▼
          合并 Top-N，全局排序
                  ▼
          生成跨市场报告 HTML
```

### 关键设计决策：两表分别匹配，结果合并

**不**尝试把两个宽表合并成一个大矩阵（日期索引不对齐，NaN 问题复杂）。
而是：
1. 对 A股宽表跑一遍滑窗匹配，取 Top N_a
2. 对美股宽表跑一遍滑窗匹配，取 Top N_us
3. 合并两边结果，全局按相似度降序，取 Top 20
4. 每条结果附带市场标签

这样两个市场的日期轴完全独立，没有对齐问题。

---

## 三、目录结构

```
cross_market/
├── app.py              Flask 服务入口，端口 5003
├── engine_cross.py     跨市场匹配核心（薄包装层）
├── report_gen.py       跨市场报告 HTML 生成（复用 engine.py 模板逻辑）
├── design.md           本文件
└── 报告/               报告输出目录（不入 git，运行时自动创建）
```

只有这 4 个文件（不含报告目录）。不在 `cross_market/` 之外新建任何文件。

---

## 四、各文件职责

### `app.py`

```
端口：5003
路由：
  GET  /              前端 HTML（直接内联在 Python 字符串里，不用 templates/）
  GET  /api/search    ?q=关键词，在 A股+美股 stock_pool_filtered.json 中搜索
  POST /api/run       触发匹配，body: {code, market, length_min, length_max}
  GET  /api/reports   列出 cross_market/报告/ 下所有 .html 文件
  GET  /report/<f>    serve 报告文件
```

`market` 字段（"A" 或 "US"）决定从哪个宽表读取目标股票的数据序列，但匹配池始终是 A股 + 美股合并。

### `engine_cross.py`

核心函数签名：

```python
def run_cross_market_match(
    code: str,
    market: str,          # "A" 或 "US"，用于确定目标序列来源
    length_min: int,
    length_max: int,
    top_n: int = 20,
) -> list[dict]:
    """
    返回 Top N 匹配结果，每条格式：
    {
        "market": "A" | "US",
        "code": str,
        "name": str,
        "start_date": str,
        "end_date": str,
        "similarity": float,      # 0~100
        "is_self": bool,          # 是否为目标股票自身
        "close_prices": list,     # 匹配窗口收盘价序列（用于画图）
        "target_prices": list,    # 目标序列（用于对比画图）
    }
    """
```

内部逻辑：
1. 调用 `engine.py` 中现有的归一化和距离计算函数（`from engine import ...`）
2. 分别对 A股宽表和美股宽表做滑窗匹配
3. 合并结果，按 similarity 降序，取 top_n
4. 标注 `is_self`（code 和 market 都匹配目标才算自匹配）

**`use_volume` 锁定为 False，不接受参数覆盖。**

### `report_gen.py`

生成跨市场报告 HTML。参考 `engine.py` 中现有的报告模板，主要差异：
- 页面顶部醒目标注"实验性 · 跨市场匹配 · 不含成交量"
- 每个匹配卡片左上角显示 `[A股]` 或 `[美股]` 标签
- 自匹配条目加"目标股票"标注

---

## 五、数据流

```
用户请求: code=000001, market=A, length_min=9, length_max=12
         │
         ▼
从 a/A_Share_Daily_Close_Wide.parquet 读取 000001 列
取最后 length_max 行作为目标序列
         │
         ├──────────────────────────────────────┐
         ▼                                      ▼
读 a/A_Share_Daily_Close_Wide.parquet     读 us/US_Daily_Close_Wide.parquet
对所有列滑窗匹配（~1125只）               对所有列滑窗匹配（~866只）
Min-Max 归一化，纯价格距离                Min-Max 归一化，纯价格距离
取 Top 30（预留合并余量）                 取 Top 30（预留合并余量）
         │                                      │
         └──────────────┬───────────────────────┘
                        ▼
               合并，全局按 similarity 降序
               取 Top 20，生成报告 HTML
```

---

## 六、前端设计

前端是一个简单的单页 HTML，直接内联在 `app.py` 中（不需要 templates/ 目录）。

页面元素：
1. 顶部标题 + "实验性 · 跨市场匹配 · 不含成交量" 警示条
2. 股票搜索框（支持 A股代码/名称 和 美股 ticker）
3. 形态长度滑块（min/max，默认 9/12，上限 60）
4. 运行按钮
5. 报告列表（点击在新标签页打开）

风格参考 launcher.py 的主控面板，保持视觉一致性。

---

## 七、已知局限（必须在前端和报告中告知用户）

1. **市场微观结构不同**：A股有涨跌停（±10%/±20%），美股没有。同样的形状在两个市场背后的成因可能完全不同。
2. **不含成交量**：跨市场量能不可比，本实验版永远不纳入成交量维度。
3. **不含均线偏离率**（默认关闭）：均线周期的含义在不同市场的制度背景下可比性存疑。
4. **日期轴独立**：A股和美股分别在各自的交易日历上匹配，结果中的日期是各自市场的交易日，不可直接跨市场对比时间点。
5. **结论可信度未知**：此功能尚未经过系统性回测验证，请勿将跨市场匹配结果作为投资依据。

---

## 八、实现顺序建议

```
Step 1: 写 engine_cross.py
        → verify: 单元测试，用 000001 跑一次，确认返回包含 A股和美股结果

Step 2: 写 app.py（路由 + 内联前端）
        → verify: python cross_market/app.py 启动，浏览器能访问 localhost:5003

Step 3: 写 report_gen.py
        → verify: 能生成 HTML，在浏览器中打开显示正常，市场标签可见

Step 4: 端到端验证
        → verify: 完成标准 9.7 节全部 6 条
```

---

## 九、与稳定版的关系

| 维度 | 稳定版（master） | 实验版（此分支） |
|------|-----------------|----------------|
| 端口 | 5000 / 5001 / 5002 | 5003 |
| 匹配池 | A股或美股，分开 | A股 + 美股，合并 |
| 成交量 | 可选 | 永远禁用 |
| 数据源 | 读写 quant_data/ | 只读宽表 |
| 入口 | python launcher.py | python cross_market/app.py |
| 代码依赖 | 独立 | import engine.py 的函数 |
| 合并回主线 | N/A | 须用户明确决策 |
