const { app, BrowserWindow, ipcMain, dialog } = require('electron');
const path = require('path');
const fs = require('fs');

let mainWindow;

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 960,
    minHeight: 640,
    backgroundColor: '#000000',
    title: '报告管理工具',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  mainWindow.loadFile(path.join(__dirname, 'renderer', 'index.html'));
  // 开发时取消注释以查看 DevTools:
  // mainWindow.webContents.openDevTools();
}

app.whenReady().then(createWindow);
app.on('window-all-closed', () => { if (process.platform !== 'darwin') app.quit(); });
app.on('activate', () => { if (BrowserWindow.getAllWindows().length === 0) createWindow(); });

// ── 目录文件 ───────────────────────────────────────────────────────────────
function getCatalogPath() {
  return path.join(app.getPath('userData'), 'report_catalog.json');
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
    title: '另存为',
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
