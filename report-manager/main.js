const { app, BrowserWindow, ipcMain, dialog, Menu, shell } = require('electron');
const path = require('path');
const fs = require('fs');
const os = require('os');
const pyBackend = require('./python-backend');

let mainWindow;

// ── 单实例锁：防止两个 Sonetto 同时跑（会抢 5000/5001/5002 端口）────────────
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

// 主窗口当前模式："engine"（loadURL Flask）或 "reports"（loadFile Sonetto renderer）
let currentMode = 'engine';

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
  // 先显示 loading 页，后台 spawn Python + waitForReady
  loadLoadingUI();
}

function loadLoadingUI() {
  if (!mainWindow) return;
  currentMode = 'loading';
  mainWindow.loadFile(path.join(__dirname, 'renderer', 'loading.html'));
}

async function loadEngineUI() {
  if (!mainWindow) return;
  currentMode = 'engine';
  // 防御：launcher 若已退出（10 分钟超时 / 其他原因），切回时主动重启避免黑屏
  if (!pyBackend.isRunning()) {
    loadLoadingUI();
    sendLoadingMsg('Python 后端已退出，正在重启…');
    const startRes = await pyBackend.startPythonBackend();
    if (!startRes.ok) {
      sendLoadingErr(`Python 后端启动失败：<br><code>${startRes.error}</code>`);
      return;
    }
    sendLoadingMsg('等待引擎就绪…');
    const readyRes = await pyBackend.waitForLauncherReady(30000);
    if (!readyRes.ok) {
      sendLoadingErr(`引擎在 30 秒内未就绪：<code>${readyRes.error}</code>`);
      return;
    }
    currentMode = 'engine';
  }
  mainWindow.loadURL('http://127.0.0.1:5002');
}

async function loadReportsUI() {
  if (!mainWindow) return;
  currentMode = 'reports';
  // 进入报告库前自动扫描引擎报告目录，把新报告 ingest 到 "未分类" 分组
  try {
    const n = await autoIngestEngineReports();
    if (n > 0) console.log(`[autoIngest] ingested ${n} new engine reports`);
  } catch (e) {
    console.error('[autoIngest] failed:', e);
  }
  mainWindow.loadFile(path.join(__dirname, 'renderer', 'index.html'));
}

// 后台扫描 <PY_ROOT>/a/报告/ 与 /us/报告/，把没收录的报告 ingest 到 catalog "未分类" 分组
function _nodeUid() {
  return Date.now().toString(36) + Math.random().toString(36).slice(2, 7);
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

  // 扫描引擎报告目录
  const pyRoot = pyBackend.getPyRoot();
  const dirs = [path.join(pyRoot, 'a', '报告'), path.join(pyRoot, 'us', '报告')];
  const pattern = /^(\d{8})_([^_]+)_(.+)\.html$/;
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
      const m = file.match(pattern);
      if (!m) continue;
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
        date: `${m[1].slice(0, 4)}-${m[1].slice(4, 6)}-${m[1].slice(6, 8)}`,
        code: m[2],
        name: m[3],
        importedAt: new Date().toISOString(),
        sourceMtime: stat.mtimeMs,
        edits: { deletedMatchIndices: [] },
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

function loadOnboardingUI() {
  if (!mainWindow) return;
  currentMode = 'onboarding';
  mainWindow.loadFile(path.join(__dirname, 'renderer', 'onboarding.html'));
}

// ── 首启检测 ─────────────────────────────────────────────────────────────
// 封装态：检查 <data>/data_ready.tag 与 %APPDATA%/Sonetto/.env 中 TUSHARE_TOKEN
// dev 态：默认跳过（开发者已知数据/凭证齐全）；可设 SONETTO_FORCE_ONBOARDING=1 强测
function checkSetup() {
  const force = process.env.SONETTO_FORCE_ONBOARDING === '1';
  if (!app.isPackaged && !force) {
    return { dataReady: true, hasToken: true, forced: false };
  }
  const dataDir = pyBackend.getDataDir();
  const dataReady = fs.existsSync(path.join(dataDir, 'data_ready.tag'));
  const envPath = path.join(app.getPath('userData'), '.env');
  let hasToken = false;
  if (fs.existsSync(envPath)) {
    try {
      const content = fs.readFileSync(envPath, 'utf8');
      hasToken = /^\s*TUSHARE_TOKEN=\S+/m.test(content);
    } catch (_) {}
  }
  return { dataReady, hasToken, dataDir, envPath, forced: force };
}

// loading 页 IPC：主进程发送进度文案
function sendLoadingMsg(text) {
  if (mainWindow && currentMode === 'loading') {
    mainWindow.webContents.send('loading:msg', text);
  }
}
function sendLoadingErr(html) {
  if (mainWindow && currentMode === 'loading') {
    mainWindow.webContents.send('loading:err', html);
  }
}

async function bootBackendAndShowEngine(skipCheck = false) {
  // 首启检测：data + token 任一缺失就走 onboarding，**不**启动 Python
  // skipCheck=true：用户从 onboarding 点过"开始使用"，按钮启用本身已经隐含状态
  // 都 ok，不再二次检查（避免 dev force 模式下死循环）
  if (!skipCheck) {
    const setup = checkSetup();
    if (!setup.dataReady || !setup.hasToken) {
      loadOnboardingUI();
      return;
    }
  }
  // 正常启动 backend
  loadLoadingUI();
  sendLoadingMsg('正在启动 Python 服务…');
  const startRes = await pyBackend.startPythonBackend();
  if (!startRes.ok) {
    sendLoadingErr(
      `Python 后端启动失败：<br><code>${startRes.error}</code><br><br>` +
      `日志：<code>${pyBackend.getLogPath()}</code>`
    );
    return;
  }
  sendLoadingMsg('等待引擎就绪…');
  const readyRes = await pyBackend.waitForLauncherReady(30000);
  if (!readyRes.ok) {
    sendLoadingErr(
      `引擎在 30 秒内未就绪：<code>${readyRes.error}</code><br><br>` +
      `日志：<code>${pyBackend.getLogPath()}</code>`
    );
    return;
  }
  await loadEngineUI();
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
        { label: '形态匹配', accelerator: 'CmdOrCtrl+1', click: () => loadEngineUI() },
        { label: '报告管理', accelerator: 'CmdOrCtrl+2', click: () => loadReportsUI() },
        { label: '凭证配置', accelerator: 'CmdOrCtrl+,', click: () => loadOnboardingUI() },
        { type: 'separator' },
        { label: '重新加载', accelerator: 'CmdOrCtrl+R', role: 'reload' },
        { label: '强制重新加载', accelerator: 'CmdOrCtrl+Shift+R', role: 'forceReload' },
        { label: '开发者工具', accelerator: 'F12', role: 'toggleDevTools' },
        { type: 'separator' },
        { label: '实际大小', accelerator: 'CmdOrCtrl+0', role: 'resetZoom' },
        { label: '放大', accelerator: 'CmdOrCtrl+Plus', role: 'zoomIn' },
        { label: '缩小', accelerator: 'CmdOrCtrl+-', role: 'zoomOut' },
        { type: 'separator' },
        { label: '全屏', accelerator: 'F11', role: 'togglefullscreen' },
        { type: 'separator' },
        { label: '查看后端日志', click: () => {
          const p = pyBackend.getLogPath();
          if (fs.existsSync(p)) shell.openPath(p);
        }},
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
    detail: `版本 ${app.getVersion()}\n\n形态复盘引擎 + 报告管理一体化桌面工具。\n仅供个人研究使用。`,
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
  bootBackendAndShowEngine();   // 后台 spawn Python + wait ready，完成后切到引擎
});
app.on('window-all-closed', () => { if (process.platform !== 'darwin') app.quit(); });
app.on('activate', () => { if (BrowserWindow.getAllWindows().length === 0) createWindow(); });

// 退出时 graceful stop Python 子进程及其孙进程
let isQuitting = false;
app.on('before-quit', async (e) => {
  if (isQuitting) return;
  isQuitting = true;
  e.preventDefault();
  try {
    await pyBackend.stopPythonBackend();
  } catch (_) {}
  app.exit(0);
});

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
    const pattern = /^(\d{8})_([^_]+)_(.+)\.html$/;
    const files = fs.readdirSync(folderPath)
      .filter(f => pattern.test(f))
      .map(filename => {
        const m = filename.match(pattern);
        const fullPath = path.join(folderPath, filename);
        const stat = fs.statSync(fullPath);
        return {
          filename,
          path: fullPath,
          date: `${m[1].slice(0,4)}-${m[1].slice(4,6)}-${m[1].slice(6,8)}`,
          code: m[2],
          name: m[3],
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
// v1.3.1：加超时、详细日志、进度回报；archiver 必须 asarUnpack 才能正常加载
ipcMain.handle('pkg:export', async (event, targetPath, manifest) => {
  const send = (channel, payload) => { try { event.sender.send(channel, payload); } catch{} };
  // archiver v8 是 ESM-only，无 default export；使用具名导出 ZipArchive
  let ZipArchive;
  try { ZipArchive = (await import('archiver')).ZipArchive; }
  catch (e) {
    console.error('[pkg:export] import(archiver) failed:', e);
    return { ok: false, error: 'archiver 模块加载失败：' + e.message };
  }
  if (typeof ZipArchive !== 'function') {
    return { ok: false, error: 'archiver ZipArchive 不可用（版本不兼容）' };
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

      const archive = new ZipArchive({ zlib: { level: 9 } });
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

// ── IPC: 模式切换（引擎 ↔ 报告管理 ↔ 凭证配置）──────────────────────────
ipcMain.handle('mode:switchToReports', async () => { await loadReportsUI(); return { ok: true }; });
ipcMain.handle('mode:switchToEngine', async () => { await loadEngineUI(); return { ok: true }; });
ipcMain.handle('mode:switchToOnboarding', async () => { loadOnboardingUI(); return { ok: true }; });
ipcMain.handle('mode:current', async () => currentMode);

// ── IPC: 后端状态查询 ──────────────────────────────────────────────────
ipcMain.handle('backend:logPath', async () => pyBackend.getLogPath());
ipcMain.handle('backend:openLog', async () => {
  const p = pyBackend.getLogPath();
  if (fs.existsSync(p)) shell.openPath(p);
});
ipcMain.handle('backend:isRunning', async () => pyBackend.isRunning());

// ── IPC: 首启向导 ───────────────────────────────────────────────────────
ipcMain.handle('setup:status', async () => checkSetup());

ipcMain.handle('setup:openDataDir', async () => {
  const dir = pyBackend.getDataDir();
  fs.mkdirSync(dir, { recursive: true });
  shell.openPath(dir);
  return dir;
});

ipcMain.handle('setup:chooseDataDir', async () => {
  const result = await dialog.showOpenDialog(mainWindow, {
    title: '选择数据目录',
    properties: ['openDirectory', 'createDirectory'],
    defaultPath: pyBackend.getDataDir(),
  });
  if (result.canceled || !result.filePaths.length) return { canceled: true };
  const chosen = result.filePaths[0];
  pyBackend.setDataDir(chosen);
  return { canceled: false, dataDir: chosen };
});

ipcMain.handle('setup:saveToken', async (_e, payload) => {
  // payload: { tushare, xfinlink?, fmp? }
  const envDir = app.getPath('userData');
  fs.mkdirSync(envDir, { recursive: true });
  const envPath = path.join(envDir, '.env');

  // 保留 .env 中已有的其他键（如未来扩展），只覆盖三个 token
  const existing = {};
  if (fs.existsSync(envPath)) {
    try {
      for (const line of fs.readFileSync(envPath, 'utf8').split(/\r?\n/)) {
        const m = line.match(/^\s*([A-Z0-9_]+)=(.*)$/);
        if (m) existing[m[1]] = m[2];
      }
    } catch (_) {}
  }
  if (payload && typeof payload.tushare === 'string')
    existing.TUSHARE_TOKEN = payload.tushare.trim();
  if (payload && typeof payload.xfinlink === 'string' && payload.xfinlink.trim())
    existing.XFINLINK_API_KEY = payload.xfinlink.trim();
  if (payload && typeof payload.fmp === 'string' && payload.fmp.trim())
    existing.FMP_API_KEY = payload.fmp.trim();

  const body = Object.entries(existing).map(([k, v]) => `${k}=${v}`).join('\n') + '\n';
  try {
    fs.writeFileSync(envPath, body, 'utf8');
    return { ok: true, envPath };
  } catch (e) {
    return { ok: false, error: e.message };
  }
});

// 用户在 onboarding 点"开始使用"（按钮启用即代表两步已 OK）
ipcMain.handle('setup:complete', async () => {
  bootBackendAndShowEngine(true);   // skipCheck：避免 dev force 模式死循环
  return { ok: true };
});
