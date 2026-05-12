# 实验性分支：跨市场形态匹配

> **这不是稳定版。** 稳定版在 `master` 分支（tag: `v1.0-stable-baseline`）。

---

## 这个分支是什么

在稳定版"A股/美股分开匹配"的基础上，实验性地将两个市场的股票池合并，对同一个目标形态同时在 A股（~1125只）和美股（~866只）中搜索相似案例。

**实验目的：** 看看跨市场匹配结果是否有参考价值——结果可能是有用的，也可能是无意义的。两种结论都是有效的。

## 核心设计原则

- **零侵入稳定版**：`cross_market/` 之外没有任何文件被修改
- **独立端口 5003**：与稳定版（5000/5001/5002）完全独立，可同时运行
- **永不含成交量**：A股（手）和美股（股数）单位不可比，此维度永久禁用
- **只读数据**：复用稳定版已建好的宽表，不写入任何数据

## 如何启动

确保稳定版宽表已构建（`a/A_Share_Daily_Close_Wide.parquet` 和 `us/US_Daily_Close_Wide.parquet` 存在）：

```bash
python cross_market/app.py
# 浏览器打开 http://localhost:5003
```

稳定版正常启动方式不变：

```bash
python launcher.py
# 浏览器打开 http://localhost:5002
```

## 已知局限

1. **市场微观结构不同**：A股有涨跌停，美股没有。形状相似不等于成因相似。
2. **不含成交量**：量能维度永远不纳入计算。
3. **实验性结论**：尚无系统性回测验证，不作为投资依据。

详见 [`cross_market/design.md`](cross_market/design.md)。

## Git 结构

```
v1.0-stable-baseline (tag)  ←  稳定版快照，不可变锚点
          │
          └── experimental/cross-market (此分支)
                    └── cross_market/   ← 所有改动仅在此目录
```

回到稳定版：

```bash
git checkout v1.0-stable-baseline
# 或
git checkout master
```

## 实现状态

- [x] Git 结构（tag + 分支 + worktree）
- [x] CLAUDE.md（继承稳定版 + 实验版专属规则）
- [x] design.md（完整架构设计）
- [ ] `cross_market/engine_cross.py`
- [ ] `cross_market/app.py`
- [ ] `cross_market/report_gen.py`
- [ ] 端到端验证
