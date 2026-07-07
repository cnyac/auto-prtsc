# Sonetto — GitHub 自动更新设计文档

> **状态：已废弃（2026-07-06）**——该设计从未实施，且随 v2.0 报告管理器与匹配程序拆分、分发方式改为 zip+数据包（见 `docs/打包发布指南.md`），本设计不再适用。以下内容仅作存档保留。

> **状态：** 设计阶段（v1.3 实施）
> **创建日期：** 2026-05-13
> **作者：** chenc + Claude

## 1. 背景与目标

当前 v1.2 通过手动下载 `.exe` 安装包升级。希望在 v1.3 引入自动更新机制：
- 软件启动时检查 GitHub Releases 是否有新版本
- 后台下载差量包
- 提示用户重启完成升级
- 沿用 v1.2 的「覆盖安装、栏目数据保留」机制

## 2. 技术选型

### 推荐方案：`electron-updater` + GitHub Releases Provider

| 维度 | 选择 | 理由 |
|------|------|------|
| 更新框架 | `electron-updater` ^6.x | 与 electron-builder 同生态，开箱即用 |
| Provider | `github` | 无需自建 CDN/服务器，配合 GitHub Actions 自动发版 |
| 协议 | HTTPS over github.com | 全程加密，依赖 GitHub TLS |
| 校验 | sha512（latest.yml 内嵌） | electron-builder 自动生成 |
| 差量 | block-map 增量包 | 减少带宽，但需保留旧版 .exe 在 release 中 |

### 替代方案（不推荐）

- **自建 generic provider：** 维护成本高，需自管 S3/CDN
- **第三方更新框架（Squirrel.Windows）：** 配置复杂，与 electron-builder 集成需额外胶水
- **手动检查 + 弹窗下载：** 用户体验差，本质是把 v1.2 流程套个壳

## 3. 实施清单（v1.3）

### 3.1 依赖

```bash
cd report-manager && npm i electron-updater
```

### 3.2 `package.json` build 块新增 publish

```json
{
  "build": {
    "publish": {
      "provider": "github",
      "owner": "chenchang20010509",
      "repo": "auto-prtsc",
      "releaseType": "release"
    }
  }
}
```

### 3.3 `main.js` 接入

```js
const { autoUpdater } = require('electron-updater');

autoUpdater.autoDownload = true;
autoUpdater.autoInstallOnAppQuit = true;
autoUpdater.logger = require('electron-log');

app.whenReady().then(() => {
  // ...existing init...
  setTimeout(() => autoUpdater.checkForUpdates(), 30 * 1000);
});

autoUpdater.on('update-available', info => {
  mainWindow.webContents.send('updater:available', info);
});
autoUpdater.on('update-downloaded', info => {
  mainWindow.webContents.send('updater:downloaded', info);
});
autoUpdater.on('error', err => {
  mainWindow.webContents.send('updater:error', err.message);
});
```

### 3.4 渲染层 UI

- 菜单「帮助 → 检查更新」手动触发 `autoUpdater.checkForUpdates()`
- 右下角浮窗：显示「发现新版本 vX.X.X，正在后台下载...」 + 进度条
- 下载完成弹窗：「v1.3.0 已就绪，重启应用即可升级」 + 「立即重启 / 稍后」按钮
- 「稍后」走 `autoInstallOnAppQuit = true`，下次正常退出时自动安装

### 3.5 GitHub Actions 发版流程

`.github/workflows/release.yml`：

```yaml
name: Release
on:
  push:
    tags: ['v*.*.*']
jobs:
  release:
    runs-on: windows-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
        with: { node-version: 20 }
      - run: cd report-manager && npm ci && npm run build
        env:
          GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}
      - uses: softprops/action-gh-release@v2
        with:
          files: |
            C:\Users\runneradmin\Desktop\Sonetto-build\*.exe
            C:\Users\runneradmin\Desktop\Sonetto-build\latest.yml
            C:\Users\runneradmin\Desktop\Sonetto-build\*.blockmap
```

注：构建产物路径在 windows-latest runner 上会变，需要调整 `directories.output` 为相对路径（如 `dist/`）。

## 4. Windows 未签名应用的现实问题

⚠️ **这是本设计最大的痛点。**

### 4.1 SmartScreen 警告

未签名的 `.exe` 文件在 Windows 上会被 SmartScreen 拦截，显示「Windows 已保护你的电脑」蓝色警告。用户必须点击「更多信息 → 仍要运行」。

这影响：
- 首次安装：用户必须手动确认
- 自动更新：下载的新版 `.exe` 同样会触发警告
- 极端情况：某些企业策略可能直接静默拦截

### 4.2 三种应对方案

| 方案 | 成本 | 用户体验 |
|------|------|----------|
| **A. 接受警告** | 0 | 每次升级用户需手动「仍要运行」一次 |
| **B. OV 代码签名证书** | ~$200/年（DigiCert/Sectigo） | 警告减少但仍可能出现 |
| **C. EV 代码签名证书** | ~$400/年 + 硬件 USB token | 完全跳过 SmartScreen |

对于个人研究工具，**推荐方案 A**：在用户手册和发版说明中明确告知，用户首次安装和首次升级时点击「仍要运行」即可，后续 SmartScreen 会记忆该应用为可信。

### 4.3 实施时的额外措施

- 发版前用 VirusTotal 扫描 `.exe`，避免误报
- 发版说明中提供 sha256 校验和（GitHub Release 页面）
- 在用户手册中加入「SmartScreen 警告处理」章节

## 5. 与 v1.2 的兼容性

- v1.2 用户必须手动下载 v1.3 安装包升级一次（v1.2 没有 autoUpdater，无法自我升级）
- 一旦升到 v1.3+，后续版本走自动更新
- v1.3 的安装包必须保留 v1.2 的覆盖安装逻辑（保留 userData）

## 6. 未实施清单（实施时按此打勾）

- [ ] 加 `electron-updater` 依赖
- [ ] `package.json` 配置 `publish` provider
- [ ] `main.js` 接入 `autoUpdater` 事件
- [ ] `preload.js` 加 `updater` IPC bridge
- [ ] `renderer/index.html` 加更新浮窗 UI + 菜单项
- [ ] `.github/workflows/release.yml` 自动发版
- [ ] 用户手册「自动更新」章节
- [ ] 用户手册「SmartScreen 警告处理」章节
- [ ] 决定签名方案（A/B/C）

## 7. 回滚方案

若自动更新机制出现问题：
- 用户可在「帮助 → 检查更新」面板取消勾选「启用自动更新」
- 通过设置 `autoUpdater.autoDownload = false` + 仅手动触发，实现「半自动」模式
- 极端情况：发布 v1.3.1 修复 autoUpdater 逻辑，用户手动下载即可
