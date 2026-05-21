// Python 后端子进程生命周期管理（Sonetto 一统天下方案的核心）
//
// 职责：
//   1. spawn 嵌入式 Python 跑 launcher.py（封装态）或系统 python（dev 态）
//   2. 轮询 5002 端口就绪
//   3. 退出时 graceful: POST /api/stop/all → taskkill /T /F（清理 a/app.py、us/app.py 孙进程）

const { spawn, exec } = require('child_process');
const path = require('path');
const fs = require('fs');
const http = require('http');
const { app } = require('electron');

let pyProc = null;
let logStream = null;

// 封装态：__dirname = <install>/resources/app[.asar]，Python 在 <install>/resources/python-backend/
// dev 态：__dirname = report-manager/，Python 在项目根
function getPyRoot() {
  return app.isPackaged
    ? path.join(process.resourcesPath, 'python-backend')
    : path.join(__dirname, '..');
}

function getPyExe() {
  // 优先嵌入式 Python（封装态），否则回落系统 python（dev 态）
  const embedded = path.join(getPyRoot(), 'python', 'python.exe');
  if (fs.existsSync(embedded)) return embedded;
  return 'python';
}

// 持久化配置文件：%APPDATA%\Sonetto\config.json
function _getConfigPath() {
  return path.join(app.getPath('userData'), 'config.json');
}
function _readConfig() {
  try { return JSON.parse(fs.readFileSync(_getConfigPath(), 'utf8')); } catch (_) { return {}; }
}

function getDataDir() {
  // dev/测试 escape hatch：SONETTO_DATA_DIR_OVERRIDE 可指定任意目录
  if (process.env.SONETTO_DATA_DIR_OVERRIDE) return process.env.SONETTO_DATA_DIR_OVERRIDE;
  if (app.isPackaged) {
    // 优先读用户保存的配置；否则默认跟随安装目录（不限 C 盘）
    const cfg = _readConfig();
    return cfg.dataDir || path.join(getPyRoot(), 'data');
  }
  return getPyRoot();   // dev 态不变
}

// 保存用户选择的数据目录到持久化配置
function setDataDir(newPath) {
  const cfgPath = _getConfigPath();
  const cfg = _readConfig();
  cfg.dataDir = newPath;
  fs.mkdirSync(path.dirname(cfgPath), { recursive: true });
  fs.writeFileSync(cfgPath, JSON.stringify(cfg, null, 2), 'utf8');
}

function getUserDataDir() {
  // 客户配置 + 日志位置：%APPDATA%\Sonetto\
  return app.getPath('userData');
}

function getLogPath() {
  return path.join(getUserDataDir(), 'launcher.log');
}

function _openLogStream() {
  if (logStream && !logStream.destroyed) return logStream;
  const dir = getUserDataDir();
  fs.mkdirSync(dir, { recursive: true });
  logStream = fs.createWriteStream(getLogPath(), { flags: 'a' });
  logStream.write(`\n=== ${new Date().toISOString()} === Sonetto starting launcher\n`);
  return logStream;
}

async function startPythonBackend() {
  if (pyProc && pyProc.exitCode === null) {
    return { ok: true, alreadyRunning: true, pid: pyProc.pid };
  }

  const pyRoot = getPyRoot();
  const pyExe = getPyExe();
  const launcher = path.join(pyRoot, 'launcher.py');

  if (!fs.existsSync(launcher)) {
    return { ok: false, error: `launcher.py 缺失: ${launcher}` };
  }

  _openLogStream();

  const env = {
    ...process.env,
    LAUNCHER_MODE: '1',                  // 兼容现有 a/app.py、us/app.py 的 launcher 模式
    SONETTO_INSTALL_DIR: pyRoot,
    SONETTO_DATA_DIR: getDataDir(),
    SONETTO_READONLY: '1',               // 客户模式：禁用 scheduler + crawl 路由
    SONETTO_NO_BROWSER: '1',             // launcher.py 不要自己开浏览器，由 Sonetto 加载 BrowserWindow
    PYTHONUTF8: '1',                     // 中文路径下 pandas/pyarrow 编码兼容
    PYTHONIOENCODING: 'utf-8',
  };

  // Windows: CREATE_NEW_PROCESS_GROUP 让 taskkill /T 能正确遍历子孙进程
  const spawnOpts = {
    cwd: pyRoot,
    env,
    windowsHide: true,
    detached: false,
  };
  if (process.platform === 'win32') {
    spawnOpts.creationflags = 0x00000200; // CREATE_NEW_PROCESS_GROUP
  }

  pyProc = spawn(pyExe, [launcher], spawnOpts);

  // stdout / stderr → launcher.log（不直接 pipe 避免 EPIPE）
  pyProc.stdout.on('data', (d) => { try { logStream.write(d); } catch (_) {} });
  pyProc.stderr.on('data', (d) => { try { logStream.write(d); } catch (_) {} });

  pyProc.on('exit', (code, signal) => {
    try { logStream.write(`\n=== launcher exited code=${code} signal=${signal} ===\n`); } catch (_) {}
  });

  pyProc.on('error', (err) => {
    try { logStream.write(`\n=== launcher spawn error: ${err.message} ===\n`); } catch (_) {}
  });

  return { ok: true, pid: pyProc.pid };
}

// 轮询 5002 端口；200ms 间隔，默认 30s 超时
function waitForLauncherReady(timeoutMs = 30000) {
  return new Promise((resolve) => {
    const start = Date.now();
    const probe = () => {
      const req = http.get(
        { hostname: '127.0.0.1', port: 5002, path: '/api/status', timeout: 1000 },
        (res) => {
          res.on('data', () => {});
          res.on('end', () => {
            if (res.statusCode === 200) {
              resolve({ ok: true });
            } else if (Date.now() - start > timeoutMs) {
              resolve({ ok: false, error: `HTTP ${res.statusCode}` });
            } else {
              setTimeout(probe, 200);
            }
          });
        }
      );
      req.on('error', () => {
        if (Date.now() - start > timeoutMs) {
          resolve({ ok: false, error: 'timeout: launcher 未在 30s 内就绪' });
        } else {
          setTimeout(probe, 200);
        }
      });
      req.on('timeout', () => { req.destroy(); });
    };
    probe();
  });
}

// 应用退出清理：先 graceful，再 taskkill /T /F 干掉子孙
function stopPythonBackend() {
  return new Promise((resolve) => {
    if (!pyProc || pyProc.exitCode !== null) {
      resolve({ ok: true, alreadyStopped: true });
      return;
    }
    const pid = pyProc.pid;

    // 1. 请求 launcher 停止 A/US 子引擎
    try {
      const req = http.get(
        { hostname: '127.0.0.1', port: 5002, path: '/api/stop/A', timeout: 1000 },
        () => {}
      );
      req.on('error', () => {}); req.on('timeout', () => req.destroy());
      const req2 = http.get(
        { hostname: '127.0.0.1', port: 5002, path: '/api/stop/US', timeout: 1000 },
        () => {}
      );
      req2.on('error', () => {}); req2.on('timeout', () => req2.destroy());
    } catch (_) {}

    // 2. 1.5s 后强制 kill 整个进程树（Windows: taskkill /T /F）
    setTimeout(() => {
      if (process.platform === 'win32') {
        exec(`taskkill /T /F /PID ${pid}`, (err) => {
          try {
            if (err && logStream) logStream.write(`taskkill error: ${err.message}\n`);
          } catch (_) {}
          resolve({ ok: true });
        });
      } else {
        try { pyProc.kill('SIGKILL'); } catch (_) {}
        resolve({ ok: true });
      }
    }, 1500);
  });
}

function isRunning() {
  return !!(pyProc && pyProc.exitCode === null);
}

module.exports = {
  startPythonBackend,
  waitForLauncherReady,
  stopPythonBackend,
  isRunning,
  getPyRoot,
  getDataDir,
  setDataDir,
  getLogPath,
};
