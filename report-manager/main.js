const { app, BrowserWindow, ipcMain, dialog, Menu, shell } = require('electron');
const path = require('path');
const fs = require('fs');
const os = require('os');

let mainWindow;

// ── 单实例锁：防止两个 Sonetto 同时跑 ────────────────────────────────────
const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
  return;
}
app.on('second-instance', () => {
  if (mainWindow) {
    if (mainWindow.isMinimized()) mainWindow.restore();
    mainWindow.show();
    mainWindow.focus();
  }
});

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 960,
    minHeight: 640,
    backgroundColor: '#000000',
    title: 'Sonetto',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  mainWindow.maximize();
  loadReportsUI();
}

async function loadReportsUI() {
  if (!mainWindow) return;
  // 进入报告库前自动扫描配置的报告来源目录，把新报告 ingest 到 "未分类" 分组
  try {
    const n = await autoIngestEngineReports();
    if (n > 0) console.log(`[autoIngest] ingested ${n} new engine reports`);
  } catch (e) {
    console.error('[autoIngest] failed:', e);
  }
  mainWindow.loadFile(path.join(__dirname, 'renderer', 'index.html'));
}

// 扫描 reports/a、reports/us 并兼容旧目录，将未收录报告加入未分类分组
function _nodeUid() {
  return Date.now().toString(36) + Math.random().toString(36).slice(2, 7);
}

// 报告文件名匹配：兼容 auto prtsc 老格式的形态匹配报告与 mark_cc 的标注报告
// 老格式：YYYYMMDD_代码_名称.html
// mark_cc 格式：mark_YYYYMMDD.html（A 股）与 mark_us_YYYYMMDD.html（美股）
//   —— 一页多只的合并报告，无独立代码/名称，按市场给固定占位。
//   两市场各出各的文件（asof 天然差一天），同日两份靠 filename 区分、互不覆盖。
// 两条正则并行匹配，互不影响；不认得的文件名返回 null（调用方据此跳过）。
const OLD_REPORT_PATTERN = /^(\d{8})_([^_]+)_(.+)\.html$/;
const MARK_REPORT_PATTERN = /^mark_(us_)?(\d{8})\.html$/;

function matchReportFilename(file) {
  let m = file.match(OLD_REPORT_PATTERN);
  if (m) {
    return { date: `${m[1].slice(0, 4)}-${m[1].slice(4, 6)}-${m[1].slice(6, 8)}`, code: m[2], name: m[3] };
  }
  m = file.match(MARK_REPORT_PATTERN);
  if (m) {
    const d = m[2];
    const isUs = Boolean(m[1]);
    return {
      date: `${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6, 8)}`,
      code: isUs ? 'MARK-US' : 'MARK',
      name: isUs ? '美股关键位置标注' : '关键位置标注',
    };
  }
  return null;
}

async function autoIngestEngineReports() {
  const catalogPath = getCatalogPath();
  let catalog;

  if (fs.existsSync(catalogPath)) {
    try {
      catalog = JSON.parse(fs.readFileSync(catalogPath, 'utf-8'));
    } catch (e) {
      console.error('[autoIngest] catalog parse failed:', e);
      return 0;
    }
  } else {
    // catalog 不存在时主动创建默认结构（含 4 个内置分组 + 待 push 的 "未分类"）
    // renderer 加载时会读到这个文件，与 renderer/index.html 的 getDefaultCatalog() 同结构
    const DEFAULT_CATS = ['日报', '周报', '月报', '年报'];
    catalog = {
      version: 4,
      categories: DEFAULT_CATS.map((name, i) => ({
        id: _nodeUid(), name, order: i, groupId: null,
      })),
      categoryGroups: [],
      sourceFolders: [],
      reports: {},
      notes: {},
    };
  }

  catalog.categories = catalog.categories || [];
  catalog.reports = catalog.reports || {};
  catalog.categoryGroups = catalog.categoryGroups || [];
  catalog.notes = catalog.notes || {};

  // 找/建 "未分类" category
  let unsorted = catalog.categories.find(c => c.name === '未分类');
  if (!unsorted) {
    const maxOrder = catalog.categories.reduce((m, c) => Math.max(m, c.order || 0), -1);
    unsorted = { id: _nodeUid(), name: '未分类', order: maxOrder + 1, groupId: null };
    catalog.categories.push(unsorted);
  }

  // 从用户配置的项目根或 reports 根发现报告目录
  const sourceRoot = getReportSourceDir();
  if (!sourceRoot) return 0;   // 未配置来源目录：静默跳过
  const dirs = reportSourceDirectories(sourceRoot);
  const existingFilenames = new Set(
    Object.values(catalog.reports).map(r => r.filename)
  );

  const reportsDir = getReportsDir();
  fs.mkdirSync(reportsDir, { recursive: true });

  let ingested = 0;
  for (const dir of dirs) {
    if (!fs.existsSync(dir)) continue;
    let entries = [];
    try { entries = fs.readdirSync(dir); } catch (_) { continue; }
    for (const file of entries) {
      const meta = matchReportFilename(file);
      if (!meta) continue;
      if (existingFilenames.has(file)) continue;

      const sourcePath = path.join(dir, file);
      let stat;
      try { stat = fs.statSync(sourcePath); } catch (_) { continue; }

      const id = _nodeUid();
      // 用原始文件名作 managedPath（对用户更可读），已通过 existingFilenames 去重确保不冲突
      const safeFile = file.replace(/[<>:"/\\|?*\x00-\x1f]/g, '_');
      const managedPath = path.join(reportsDir, safeFile);
      try {
        fs.copyFileSync(sourcePath, managedPath);
      } catch (e) {
        console.error('[autoIngest] copy failed', file, e.message);
        continue;
      }

      catalog.reports[id] = {
        id,
        filename: file,
        sourcePath,
        managedPath,
        categoryIds: [unsorted.id],
        date: meta.date,
        code: meta.code,
        name: meta.name,
        importedAt: new Date().toISOString(),
        sourceMtime: stat.mtimeMs,
        edits: { deletedMatchIndices: [], deletedAnnotationIds: [] },
        syncStatus: 'synced',
      };
      existingFilenames.add(file);
      ingested++;
    }
  }

  // catalog 不存在或有新报告时都持久化
  const needSave = ingested > 0 || !fs.existsSync(catalogPath);
  if (needSave) {
    catalog.version = catalog.version || 4;
    fs.writeFileSync(catalogPath, JSON.stringify(catalog, null, 2), 'utf-8');
  }
  return ingested;
}

// ── 持久化配置：%APPDATA%\Sonetto\config.json ─────────────────────────────
function _getConfigPath() {
  return path.join(app.getPath('userData'), 'config.json');
}
function _readConfig() {
  try { return JSON.parse(fs.readFileSync(_getConfigPath(), 'utf8')); } catch (_) { return {}; }
}
function _writeConfig(cfg) {
  const cfgPath = _getConfigPath();
  fs.mkdirSync(path.dirname(cfgPath), { recursive: true });
  fs.writeFileSync(cfgPath, JSON.stringify(cfg, null, 2), 'utf8');
}

// 新布局和旧安装共存；真实路径去重，避免兼容 junction 被重复扫描。
// 旧目录支持服务 2026-10-04 前客户包，全部迁移后可撤掉。
function reportSourceDirectories(sourceRoot) {
  const candidates = [
    path.join(sourceRoot, 'reports', 'a'), path.join(sourceRoot, 'reports', 'us'),
    path.join(sourceRoot, 'a'), path.join(sourceRoot, 'us'),
    path.join(sourceRoot, 'a', '报告'), path.join(sourceRoot, 'us', '报告'),
  ];
  const seen = new Set();
  return candidates.filter(dir => {
    try {
      const identity = fs.realpathSync(dir).toLowerCase();
      if (seen.has(identity) || !fs.statSync(dir).isDirectory()) return false;
      seen.add(identity);
      return true;
    } catch (_) { return false; }
  });
}

// 来源可为匹配程序根目录或其 reports 目录；已有项目根配置不用重设。
function getReportSourceDir() {
  const cfg = _readConfig();
  return cfg.reportSourceDir || null;
}
function setReportSourceDir(newPath) {
  const cfg = _readConfig();
  cfg.reportSourceDir = newPath;
  _writeConfig(cfg);
}

// 弹目录选择框，用户确认后写入配置；供菜单与 IPC 共用
async function chooseReportSourceDir() {
  const result = await dialog.showOpenDialog(mainWindow, {
    properties: ['openDirectory'],
    title: '选择项目根目录或 reports 文件夹（内含 a/us 报告）',
  });
  if (result.canceled || !result.filePaths.length) return { canceled: true };
  const chosen = result.filePaths[0];
  setReportSourceDir(chosen);
  return { canceled: false, reportSourceDir: chosen };
}

// ── 中文菜单 ───────────────────────────────────────────────────────────────
function buildMenu() {
  const template = [
    {
      label: '文件',
      submenu: [
        {
          label: '导入报告文件',
          accelerator: 'CmdOrCtrl+O',
          click: () => mainWindow.webContents.send('menu:importFiles'),
        },
        {
          label: '从来源文件夹导入',
          accelerator: 'CmdOrCtrl+Shift+O',
          click: () => mainWindow.webContents.send('menu:importFromFolders'),
        },
        { type: 'separator' },
        {
          label: '导出报告包 (.rpkg)',
          accelerator: 'CmdOrCtrl+E',
          click: () => mainWindow.webContents.send('menu:exportPackage'),
        },
        {
          label: '导入报告包 (.rpkg)',
          accelerator: 'CmdOrCtrl+I',
          click: () => mainWindow.webContents.send('menu:importPackage'),
        },
        { type: 'separator' },
        {
          label: '设置报告来源文件夹…',
          click: async () => {
            const r = await chooseReportSourceDir();
            if (r.canceled) return;
            dialog.showMessageBox(mainWindow, {
              type: 'info',
              title: '设置报告来源文件夹',
              message: '已设置报告来源文件夹',
              detail: r.reportSourceDir,
              buttons: ['确定'],
            });
          },
        },
        { type: 'separator' },
        { label: '退出', accelerator: 'CmdOrCtrl+Q', click: () => app.quit() },
      ],
    },
    {
      label: '编辑',
      submenu: [
        { label: '撤销', accelerator: 'CmdOrCtrl+Z', role: 'undo' },
        { label: '重做', accelerator: 'CmdOrCtrl+Y', role: 'redo' },
        { type: 'separator' },
        { label: '剪切', accelerator: 'CmdOrCtrl+X', role: 'cut' },
        { label: '复制', accelerator: 'CmdOrCtrl+C', role: 'copy' },
        { label: '粘贴', accelerator: 'CmdOrCtrl+V', role: 'paste' },
        { label: '全选', accelerator: 'CmdOrCtrl+A', role: 'selectAll' },
      ],
    },
    {
      label: '视图',
      submenu: [
        { label: '重新加载', accelerator: 'CmdOrCtrl+R', role: 'reload' },
        { label: '强制重新加载', accelerator: 'CmdOrCtrl+Shift+R', role: 'forceReload' },
        { label: '开发者工具', accelerator: 'F12', role: 'toggleDevTools' },
        { type: 'separator' },
        { label: '实际大小', accelerator: 'CmdOrCtrl+0', role: 'resetZoom' },
        { label: '放大', accelerator: 'CmdOrCtrl+Plus', role: 'zoomIn' },
        { label: '缩小', accelerator: 'CmdOrCtrl+-', role: 'zoomOut' },
        { type: 'separator' },
        { label: '全屏', accelerator: 'F11', role: 'togglefullscreen' },
      ],
    },
    {
      label: '窗口',
      submenu: [
        { label: '最小化', accelerator: 'CmdOrCtrl+M', role: 'minimize' },
        { label: '关闭', accelerator: 'CmdOrCtrl+W', role: 'close' },
      ],
    },
    {
      label: '帮助',
      submenu: [
        { label: '用户手册', accelerator: 'F1', click: () => openUserManual() },
        { label: '关于', click: () => showAbout() },
      ],
    },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

function openUserManual() {
  const manualPath = path.join(__dirname, '用户手册.html');
  if (!fs.existsSync(manualPath)) {
    dialog.showMessageBox(mainWindow, {
      type: 'warning',
      title: '用户手册',
      message: '未找到用户手册文件',
      detail: manualPath,
      buttons: ['确定'],
    });
    return;
  }
  const helpWin = new BrowserWindow({
    width: 980,
    height: 760,
    parent: mainWindow,
    backgroundColor: '#f5f6fa',
    title: '用户手册 — Sonetto',
    autoHideMenuBar: true,
  });
  helpWin.loadFile(manualPath);
}

function showAbout() {
  dialog.showMessageBox(mainWindow, {
    type: 'info',
    title: '关于',
    message: 'Sonetto',
    detail: `版本 ${app.getVersion()}\n\n报告管理桌面工具。\n仅供个人研究使用。`,
    buttons: ['确定'],
  });
}

// ── 自动迁移老 userData 到 %APPDATA%\Sonetto\ ───────────────────────────
// 历史候选目录：
//   - "报告管理工具"  → 来自打包安装的老版本（productName 字段）
//   - "report-manager" → 来自 dev 模式 npm start（顶层 name 字段，productName
//                        在 build 内嵌套未生效）
// 幂等：只要新目录已经存在 report_catalog.json，就什么都不做。
// 资产白名单：只迁移业务数据，不复制 Electron runtime cache。
// 成功后整目录删除老 AppData，避免占用磁盘 / 让用户看到两份。
const LEGACY_DIR_CANDIDATES = ['报告管理工具', 'report-manager'];
const MIGRATE_ASSETS = ['report_catalog.json', 'reports'];

function migrateLegacyUserDataIfNeeded() {
  try {
    const newDir = app.getPath('userData');
    const newCatalog = path.join(newDir, 'report_catalog.json');
    // 幂等：新目录已有实质性报告数据则跳过（空 catalog 不算，可能是首次启动自动创建的）
    if (fs.existsSync(newCatalog)) {
      try {
        const existing = JSON.parse(fs.readFileSync(newCatalog, 'utf8'));
        if (Object.keys(existing.reports || {}).length > 0) return;
      } catch (_) { return; }
    }

    const appData = app.getPath('appData');
    for (const candidate of LEGACY_DIR_CANDIDATES) {
      const legacyDir = path.join(appData, candidate);
      const legacyCatalog = path.join(legacyDir, 'report_catalog.json');
      if (!fs.existsSync(legacyCatalog)) continue;

      // 找到一个有效的老数据目录，开始迁移
      fs.mkdirSync(newDir, { recursive: true });
      for (const asset of MIGRATE_ASSETS) {
        const src = path.join(legacyDir, asset);
        if (!fs.existsSync(src)) continue;
        const dst = path.join(newDir, asset);
        fs.cpSync(src, dst, { recursive: true, force: false, errorOnExist: false });
      }
      // 顺手把 catalog 的 .bak.json 备份也带过去
      try {
        for (const f of fs.readdirSync(legacyDir)) {
          if (f.endsWith('.bak.json')) {
            fs.copyFileSync(path.join(legacyDir, f), path.join(newDir, f));
          }
        }
      } catch (_) {}

      // 迁移后：更新 catalog 内 managedPath，旧目录前缀 → 新目录（物理文件已复制）
      const newReportsDir = path.join(newDir, 'reports');
      if (fs.existsSync(newCatalog)) {
        try {
          const cat = JSON.parse(fs.readFileSync(newCatalog, 'utf8'));
          let changed = false;
          for (const r of Object.values(cat.reports || {})) {
            if (r.managedPath) {
              const updated = path.join(newReportsDir, path.basename(r.managedPath));
              if (r.managedPath !== updated) { r.managedPath = updated; changed = true; }
            }
          }
          if (changed) {
            fs.writeFileSync(newCatalog, JSON.stringify(cat, null, 2), 'utf8');
            console.log('[Sonetto] updated managedPath entries in migrated catalog');
          }
        } catch (e) {
          console.error('[Sonetto] update managedPath failed:', e);
        }
      }

      console.log('[Sonetto] migrated user data from', legacyDir, '→', newDir);

      // 迁移确认成功（新目录已有 catalog）后，整目录删除老 AppData
      if (fs.existsSync(newCatalog)) {
        try {
          fs.rmSync(legacyDir, { recursive: true, force: true });
          console.log('[Sonetto] removed legacy dir', legacyDir);
        } catch (e) {
          console.error('[Sonetto] remove legacy dir failed:', e);
        }
      }
      return;  // 只迁移找到的第一个候选，不继续
    }
  } catch (e) {
    console.error('[Sonetto] migrate legacy user data failed:', e);
  }
}

app.whenReady().then(() => {
  migrateLegacyUserDataIfNeeded();
  createWindow();
  buildMenu();
});
app.on('window-all-closed', () => { if (process.platform !== 'darwin') app.quit(); });
app.on('activate', () => { if (BrowserWindow.getAllWindows().length === 0) createWindow(); });

// ── 目录文件 ───────────────────────────────────────────────────────────────
function getCatalogPath() {
  return path.join(app.getPath('userData'), 'report_catalog.json');
}

// v1.3+ 报告本地备份目录：%APPDATA%\Sonetto\reports\
function getReportsDir() {
  const dir = path.join(app.getPath('userData'), 'reports');
  if (!fs.existsSync(dir)) {
    try { fs.mkdirSync(dir, { recursive: true }); } catch (e) { console.error('mkdir reports failed', e); }
  }
  return dir;
}

function getManagedPath(reportId) {
  return path.join(getReportsDir(), reportId + '.html');
}

// ── IPC: 目录读写 ───────────────────────────────────────────────────────────
ipcMain.handle('catalog:read', async () => {
  const p = getCatalogPath();
  if (!fs.existsSync(p)) return null;
  try { return JSON.parse(fs.readFileSync(p, 'utf-8')); }
  catch { return null; }
});

ipcMain.handle('catalog:write', async (_e, data) => {
  try {
    fs.writeFileSync(getCatalogPath(), JSON.stringify(data, null, 2), 'utf-8');
    return { ok: true };
  } catch (e) {
    return { ok: false, error: e.message };
  }
});

// ── IPC: 对话框 ──────────────────────────────────────────────────────────────
ipcMain.handle('dialog:openFolder', async () => {
  const result = await dialog.showOpenDialog(mainWindow, {
    properties: ['openDirectory'],
    title: '选择报告文件夹',
  });
  return result.canceled ? null : result.filePaths[0];
});

ipcMain.handle('dialog:openFiles', async () => {
  const result = await dialog.showOpenDialog(mainWindow, {
    properties: ['openFile', 'multiSelections'],
    title: '选择报告文件',
    filters: [{ name: 'HTML 报告', extensions: ['html'] }],
  });
  return result.canceled ? [] : result.filePaths;
});

ipcMain.handle('dialog:saveFile', async (_e, defaultName, content) => {
  const result = await dialog.showSaveDialog(mainWindow, {
    defaultPath: defaultName,
    filters: [{ name: 'HTML 文件', extensions: ['html'] }],
    title: '导出 HTML',
  });
  if (result.canceled || !result.filePath) return { ok: false };
  try {
    fs.writeFileSync(result.filePath, content, 'utf-8');
    return { ok: true, filePath: result.filePath };
  } catch (e) {
    return { ok: false, error: e.message };
  }
});

// ── IPC: 文件系统 ─────────────────────────────────────────────────────────────
ipcMain.handle('fs:scanFolder', async (_e, folderPath) => {
  if (!fs.existsSync(folderPath)) return { ok: false, error: '路径不存在', files: [] };
  try {
    const files = fs.readdirSync(folderPath)
      .map(filename => ({ filename, meta: matchReportFilename(filename) }))
      .filter(({ meta }) => meta)
      .map(({ filename, meta }) => {
        const fullPath = path.join(folderPath, filename);
        const stat = fs.statSync(fullPath);
        return {
          filename,
          path: fullPath,
          date: meta.date,
          code: meta.code,
          name: meta.name,
          mtime: stat.mtimeMs,
        };
      })
      .sort((a, b) => b.date.localeCompare(a.date));
    return { ok: true, files };
  } catch (e) {
    return { ok: false, error: e.message, files: [] };
  }
});

ipcMain.handle('fs:readFile', async (_e, filePath) => {
  if (!fs.existsSync(filePath)) return { ok: false, error: '文件不存在' };
  try {
    return { ok: true, content: fs.readFileSync(filePath, 'utf-8') };
  } catch (e) {
    return { ok: false, error: e.message };
  }
});

ipcMain.handle('fs:writeFile', async (_e, filePath, content) => {
  try {
    fs.writeFileSync(filePath, content, 'utf-8');
    return { ok: true };
  } catch (e) {
    return { ok: false, error: e.message };
  }
});

ipcMain.handle('fs:getMtime', async (_e, filePath) => {
  if (!fs.existsSync(filePath)) return null;
  try { return fs.statSync(filePath).mtimeMs; }
  catch { return null; }
});

ipcMain.handle('fs:exists', async (_e, filePath) => {
  return fs.existsSync(filePath);
});

ipcMain.handle('fs:deleteFile', async (_e, filePath) => {
  if (!fs.existsSync(filePath)) return { ok: true, alreadyGone: true };
  try {
    fs.unlinkSync(filePath);
    return { ok: true };
  } catch (e) {
    return { ok: false, error: e.message };
  }
});

// ── IPC: v1.3 本地备份 ─────────────────────────────────────────────────────
// 把源文件复制到 %APPDATA%\Sonetto\reports\{reportId}.html
ipcMain.handle('fs:copyToManaged', async (_e, srcPath, reportId) => {
  if (!srcPath || !reportId) return { ok: false, error: '参数缺失' };
  if (!fs.existsSync(srcPath)) return { ok: false, error: '源文件不存在' };
  try {
    const dest = getManagedPath(reportId);
    fs.copyFileSync(srcPath, dest);
    return { ok: true, managedPath: dest };
  } catch (e) {
    return { ok: false, error: e.message };
  }
});

// 删除本地备份文件
ipcMain.handle('fs:deleteManaged', async (_e, reportId) => {
  if (!reportId) return { ok: false, error: '缺少 reportId' };
  const p = getManagedPath(reportId);
  if (!fs.existsSync(p)) return { ok: true, alreadyGone: true };
  try {
    fs.unlinkSync(p);
    return { ok: true };
  } catch (e) {
    return { ok: false, error: e.message };
  }
});

// 取得 reports 目录路径（UI 显示用）
ipcMain.handle('fs:reportsDir', async () => getReportsDir());

// 在 Explorer 中打开 reports 目录
ipcMain.handle('fs:openReportsDir', async () => {
  const dir = getReportsDir();
  if (!fs.existsSync(dir)) {
    try { fs.mkdirSync(dir, { recursive: true }); } catch (_) {}
  }
  shell.openPath(dir);
  return dir;
});

// ── IPC: v1.3 导出 / 导入 .rpkg ────────────────────────────────────────────
// 弹保存对话框
ipcMain.handle('dialog:savePackage', async (_e, defaultName) => {
  const result = await dialog.showSaveDialog(mainWindow, {
    defaultPath: defaultName,
    filters: [{ name: '报告包', extensions: ['rpkg'] }],
    title: '导出报告包',
  });
  if (result.canceled || !result.filePath) return null;
  return result.filePath;
});

// 弹打开对话框
ipcMain.handle('dialog:openPackage', async () => {
  const result = await dialog.showOpenDialog(mainWindow, {
    properties: ['openFile'],
    filters: [{ name: '报告包', extensions: ['rpkg'] }],
    title: '导入报告包',
  });
  return result.canceled ? null : result.filePaths[0];
});

// 导出：把 manifest + reports 目录 zip 成 .rpkg
// v1.3.1：加超时、详细日志、进度回报
// v2.1.1：archiver v8 是 ESM-only，其 dynamic import 跨 asar.unpacked 解析在
//   Electron 22（Node 16）的 ESM loader 下失效（ERR_MODULE_NOT_FOUND，导出在
//   打包版全平台失败）。改用 archiver v7（CommonJS）+ require —— Electron 的
//   require 是 asar-aware 的，纯 JS 模块直接从 asar 内加载，无需 asarUnpack。
ipcMain.handle('pkg:export', async (event, targetPath, manifest) => {
  const send = (channel, payload) => { try { event.sender.send(channel, payload); } catch{} };
  let archiver;
  try { archiver = require('archiver'); }
  catch (e) {
    console.error('[pkg:export] require(archiver) failed:', e);
    return { ok: false, error: 'archiver 模块加载失败：' + e.message };
  }
  if (typeof archiver !== 'function') {
    return { ok: false, error: 'archiver 不可用（版本不兼容）' };
  }

  return new Promise((resolve) => {
    let finished = false;
    const finish = (result) => { if (!finished) { finished = true; clearTimeout(timer); resolve(result); } };

    // 60 秒超时保险
    const timer = setTimeout(() => {
      console.error('[pkg:export] 60s timeout');
      finish({ ok: false, error: '导出超时（60秒）。请检查 console 错误。' });
    }, 60000);

    try {
      const reportsDir = getReportsDir();
      // 预扫描可写文件
      const existing = (manifest.reports || []).filter(r => fs.existsSync(path.join(reportsDir, r.id + '.html')));
      const total = existing.length;
      console.log(`[pkg:export] target=${targetPath}, manifest.reports=${(manifest.reports||[]).length}, existing=${total}`);

      const output = fs.createWriteStream(targetPath);
      output.on('error', (err) => { console.error('[pkg:export] output error:', err); finish({ ok: false, error: 'output: ' + err.message }); });
      output.on('close', () => {
        console.log('[pkg:export] output closed, archive bytes:', archive.pointer());
        finish({ ok: true, size: archive.pointer(), included: total });
      });

      const archive = archiver('zip', { zlib: { level: 9 } });
      archive.on('error', (err) => { console.error('[pkg:export] archive error:', err); finish({ ok: false, error: 'archive: ' + err.message }); });
      archive.on('warning', (err) => {
        console.warn('[pkg:export] archive warning:', err);
        if (err.code !== 'ENOENT') finish({ ok: false, error: 'warning: ' + err.message });
      });
      archive.on('progress', (p) => {
        send('pkg:exportProgress', {
          processed: p.entries && p.entries.processed || 0,
          total: total + 1,    // +1 for manifest
        });
      });

      archive.pipe(output);
      archive.append(JSON.stringify(manifest, null, 2), { name: 'manifest.json' });
      for (const r of existing) {
        archive.file(path.join(reportsDir, r.id + '.html'), { name: 'reports/' + r.id + '.html' });
      }
      archive.finalize();
    } catch (e) {
      console.error('[pkg:export] sync error:', e);
      finish({ ok: false, error: e.message });
    }
  });
});

// 解压 .rpkg 到临时目录，返回 { manifest, tmpDir }
ipcMain.handle('pkg:import', async (_e, sourcePath) => {
  const yauzl = require('yauzl');
  return new Promise((resolve) => {
    if (!fs.existsSync(sourcePath)) { resolve({ ok: false, error: '文件不存在' }); return; }
    const tmpDir = path.join(os.tmpdir(), 'rpkg-' + Date.now() + '-' + Math.floor(Math.random()*1e6));
    fs.mkdirSync(path.join(tmpDir, 'reports'), { recursive: true });
    yauzl.open(sourcePath, { lazyEntries: true }, (err, zip) => {
      if (err) { resolve({ ok: false, error: err.message }); return; }
      let manifest = null;
      zip.on('error', (e) => resolve({ ok: false, error: e.message }));
      zip.on('end', () => {
        if (!manifest) { resolve({ ok: false, error: '包内未找到 manifest.json' }); return; }
        resolve({ ok: true, manifest, tmpDir });
      });
      zip.readEntry();
      zip.on('entry', (entry) => {
        if (/\/$/.test(entry.fileName)) { zip.readEntry(); return; }
        // 安全：拒绝 path traversal
        if (entry.fileName.includes('..')) { zip.readEntry(); return; }
        zip.openReadStream(entry, (e, rs) => {
          if (e) { zip.readEntry(); return; }
          const dest = path.join(tmpDir, entry.fileName);
          fs.mkdirSync(path.dirname(dest), { recursive: true });
          const ws = fs.createWriteStream(dest);
          rs.pipe(ws);
          ws.on('close', () => {
            if (entry.fileName === 'manifest.json') {
              try { manifest = JSON.parse(fs.readFileSync(dest, 'utf-8')); } catch (e) { manifest = null; }
            }
            zip.readEntry();
          });
        });
      });
    });
  });
});

// 把临时目录里的某个 reports/{id}.html 应用到管理目录（重命名/拷贝）
ipcMain.handle('pkg:applyReport', async (_e, tmpDir, oldId, newId) => {
  const src = path.join(tmpDir, 'reports', oldId + '.html');
  if (!fs.existsSync(src)) return { ok: false, error: '临时文件不存在' };
  try {
    const dest = getManagedPath(newId);
    fs.copyFileSync(src, dest);
    return { ok: true, managedPath: dest };
  } catch (e) {
    return { ok: false, error: e.message };
  }
});

// 备份当前 catalog 到 .bak.json（用于覆盖导入前安全网）
ipcMain.handle('catalog:backup', async () => {
  const src = getCatalogPath();
  if (!fs.existsSync(src)) return { ok: true, alreadyEmpty: true };
  const ts = new Date().toISOString().replace(/[:.]/g, '-');
  const dest = src.replace(/\.json$/, `.${ts}.bak.json`);
  try {
    fs.copyFileSync(src, dest);
    return { ok: true, backupPath: dest };
  } catch (e) {
    return { ok: false, error: e.message };
  }
});

// 清理导入临时目录
ipcMain.handle('pkg:cleanup', async (_e, tmpDir) => {
  if (!tmpDir) return;
  try { fs.rmSync(tmpDir, { recursive: true, force: true }); } catch{}
});

// ── IPC: 报告来源目录配置 ───────────────────────────────────────────────
ipcMain.handle('config:getReportSourceDir', async () => getReportSourceDir());
ipcMain.handle('config:chooseReportSourceDir', async () => chooseReportSourceDir());
