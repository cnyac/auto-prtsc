"""端用户版打包 — Sonetto「匹配程序」分发产物（TDX_ONLY 客户模式）

两个独立产物（数据与代码分离，方便分别更新）：

  python scripts/dev/build_client.py software  →  dist/sonetto-client/ + dist/Sonetto匹配程序_v<YYYYMMDD>.zip
      文件夹 + 启动.bat + 嵌入式 Python + scripts/dev/requirements/client.txt 依赖 + 源码
      + .env（补缺链凭证：长桥/Tushare/聚美，作者从开发机预填，客户零配置）
      运行时（python + site-packages）缓存于 dist/_client_runtime/，
      缓存键 = scripts/dev/requirements/client.txt 内容 hash，未变时整目录复用不重装。

  python scripts/dev/build_client.py data      →  dist/sonetto-client-data/ + dist/Sonetto数据包_v<YYYYMMDD>.7z
      数据快照，客户解压到 <安装目录>/data/（= 启动.bat 设置的 SONETTO_DATA_DIR）：
        data/tdx_db/           A 股通达信库（宽表 + slices/index_slices/etf_slices + provenance）
                               ** 排除 tdx_db/us 与 tdx_db/quant_data/us（美股走 default 源，省 ~440MB）**
        data/quant_data/us/    美股 default 源切片 + manifest（排除 US_Universe.parquet，运行时不读）
        data/quant_data/*.json A 股 slice/index manifest（/api/stocks 目标搜索用，小文件）
        data/a/                A 股池 + Names json（TDX 宽表重建与目标搜索用，小文件，无宽表）
        data/us/               美股宽表 + 池 + Names + etf_cache
        data/data_ready.tag

  python scripts/dev/build_client.py all       →  依次 software + data

端用户运行方式：解压软件 zip → 解压数据 7z 到同目录 → 双击 启动.bat。
启动.bat 设 SONETTO_TDX_ONLY=1 + SONETTO_READONLY=1 + SONETTO_DATA_DIR=<安装目录>\\data。
"""
import argparse
import datetime as _dt
import glob
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BASE_DIR)
import config as _cfg
DIST_DIR = os.path.join(BASE_DIR, "dist")
RUNTIME_CACHE = os.path.join(DIST_DIR, "_client_runtime")   # python + site-packages 缓存
RUNTIME_HASH_FILE = os.path.join(RUNTIME_CACHE, ".hash")
CLIENT_DIR = os.path.join(DIST_DIR, "sonetto-client")        # 软件包 staging
DATA_STAGING = os.path.join(DIST_DIR, "sonetto-client-data") # 数据包 staging
DATA_DIR_IN_STAGING = os.path.join(DATA_STAGING, "data")     # 客户解压后实际位置
REQ_FILE = os.path.join(BASE_DIR, "scripts", "dev", "requirements", "client.txt")

PYTHON_EMBED_URL = "https://www.python.org/ftp/python/3.14.4/python-3.14.4-embed-amd64.zip"
GET_PIP_URL = "https://bootstrap.pypa.io/get-pip.py"

# ─────────────────────────── 代码复制清单（显式运行时白名单） ───────────────────────────
# 新增维护/实验脚本不会自动进入客户包。新增运行时模块时必须在这里显式登记，
# 缺失的登记文件会让打包立即失败，而不是静默产出不完整包。
ROOT_PY_INCLUDE = {
    "config.py", "launcher.py", "trade_cal.py",
}
SONETTO_PY_INCLUDE = {
    "__init__.py", "analog_forecast.py", "app_base.py", "engine.py",
    "error_messages.py", "etf_extractor.py", "fallback_fetchers.py",
    "jumei_fetchers.py", "launcher.py", "longbridge_fetchers.py",
    "mirror_membrane.py", "reporting.py", "slice_schema.py", "storage_io.py",
    "target_gap_fill.py", "tdx_fetchers.py", "update_state.py", "table_import.py",
}
A_PY_INCLUDE = {
    "app.py", "build.py", "etf_fetchers.py",
    "semi_daily_match.py", "update.py",
}
US_PY_INCLUDE = {"app.py", "build.py", "update.py"}
# scripts/ 例外用白名单：该目录绝大多数是一次性维护脚本，排除清单反而更长更脆
SCRIPTS_INCLUDE = {"tdx/tdx_update.py", "tdx/tdx_build.py",
                   "datasource/longbridge_oauth_register.py", "datasource/longbridge_oauth_setup.py"}  # 不带 tdx_backfill.py：数据包已含全量库

# ─────────────────────────── 数据包清单 ───────────────────────────
TDX_QUANT_SUBDIRS = ["slices", "index_slices", "etf_slices",
                     "slices_weekly", "index_slices_weekly"]   # 排除 us/（美股走 default 源）
US_DATA_GLOBS = [
    "US_Daily_Close_Wide*.parquet",
    "US_Weekly_Close_Wide*.parquet",
    "US_Monthly_Close_Wide*.parquet",
    "US_Daily_Close_Wide_Names.json",
    "stock_pool*.json",
    "etf_sources.json",
]
# data/a/ 只带小文件（池 + Names；无宽表——A 股匹配走 tdx_db）：
#   stock_pool_filtered.json  自选池页面 / a/app.py pool_file / tdx_build 建宽表（全项目唯一股票池）
#   Names json                /api/stocks A 股目标搜索（default 路径）
A_SMALL_FILES = [
    "stock_pool_filtered.json",
    "A_Share_Daily_Close_Wide_Names.json", "etf_sources.json",
]
# data/quant_data/ 根小文件：A 目标搜索的 manifest 兜底（/api/stocks、指数名解析）
QUANT_ROOT_SMALL_FILES = ["slice_manifest.json", "index_slice_manifest.json"]

_IGNORE = shutil.ignore_patterns(
    "__pycache__", "*.log", "*.tmp", ".locks", "failed_dead_letters.txt")


def _print_step(s):
    print(f"\n[BUILD] {s}")


def _rm(path):
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
    elif os.path.isfile(path):
        try:
            os.remove(path)
        except Exception:
            pass


def _dir_size_mb(path):
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except Exception:
                pass
    return total / 1024 / 1024


def _download(url, dest, attempts=4):
    """带重试下载：本机代理偶发 SSL EOF，重试 + 奇数次尝试禁代理直连。"""
    last_err = None
    for i in range(attempts):
        no_proxy = (i % 2 == 1)
        try:
            if no_proxy:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            else:
                opener = urllib.request.build_opener()
            with opener.open(url, timeout=60) as resp, open(dest, "wb") as f:
                shutil.copyfileobj(resp, f)
            return
        except Exception as e:
            last_err = e
            print(f"  下载失败（尝试 {i+1}/{attempts}{'，直连' if no_proxy else '，走代理'}）: {str(e)[:80]}")
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"下载 {url} 失败：{last_err}")


# ════════════ 运行时缓存（embedded Python + 依赖） ════════════════════════════

def _runtime_hash():
    """缓存键：scripts/dev/requirements/client.txt 内容 + Python embed 版本"""
    h = hashlib.sha256()
    with open(REQ_FILE, "rb") as f:
        h.update(f.read())
    h.update(PYTHON_EMBED_URL.encode())
    return h.hexdigest()


def _build_runtime(py_dir):
    """首次构建：下载 embedded Python → _pth 改写 → pip → requirements-client → 瘦身"""
    _print_step("[runtime] 构建嵌入式 Python 运行时（需联网）")
    _rm(py_dir)
    os.makedirs(py_dir, exist_ok=True)

    zip_path = os.path.join(tempfile.gettempdir(), "python-embed.zip")
    if not os.path.exists(zip_path):
        print("  下载 python-embed (~13MB)...")
        _download(PYTHON_EMBED_URL, zip_path)
    else:
        print("  使用缓存的 python-embed.zip")
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(py_dir)

    # _pth：启用 site + Lib/site-packages + ..（上级 = 安装根，让 launcher.py/config.py 可 import）
    pth_file = os.path.join(py_dir, "python314._pth")
    with open(pth_file, "r", encoding="utf-8") as f:
        content = f.read()
    content = content.replace("#import site", "import site")
    if "Lib/site-packages" not in content:
        content += "\nLib/site-packages\n"
    if "..\n" not in content and "..\r\n" not in content:
        content += "..\n"
    with open(pth_file, "w", encoding="utf-8") as f:
        f.write(content)
    print("  python314._pth 已配置")

    get_pip = os.path.join(tempfile.gettempdir(), "get-pip.py")
    if not os.path.exists(get_pip):
        print("  下载 get-pip.py...")
        _download(GET_PIP_URL, get_pip)
    print("  安装 pip...")
    subprocess.run([os.path.join(py_dir, "python.exe"), get_pip, "--no-warn-script-location"],
                   cwd=py_dir, check=True, capture_output=True)

    target = os.path.join(py_dir, "Lib", "site-packages")
    env = os.environ.copy()
    env["PYTHONNOUSERSITE"] = "1"
    print("  装 setuptools + wheel...")
    subprocess.run([os.path.join(py_dir, "python.exe"), "-m", "pip", "install",
                    "setuptools", "wheel", "--target", target,
                    "--no-warn-script-location", "--no-cache-dir"],
                   cwd=py_dir, check=True, env=env)
    print("  装 scripts/dev/requirements/client.txt...")
    subprocess.run([os.path.join(py_dir, "python.exe"), "-m", "pip", "install",
                    "-r", REQ_FILE, "--target", target,
                    "--no-warn-script-location", "--no-cache-dir"],
                   cwd=py_dir, check=True, env=env)

    _slim_site_packages(target)


def _slim_site_packages(sp):
    """瘦身：删 tests / include / 源码格式。"""
    _print_step("[runtime] 瘦身依赖")
    if not os.path.isdir(sp):
        return
    DEL_DIRS = [
        "pyarrow/tests", "pyarrow/include", "pyarrow/src",
        "pandas/tests", "numpy/tests", "numpy/_core/tests",
        "numpy/random/tests", "numpy/distutils/tests", "numpy/typing/tests",
        "scipy/tests", "scipy/_lib/tests", "scipy/sparse/tests",
        "duckdb/tests", "duckdb-stubs",
    ]
    for rel in DEL_DIRS:
        d = os.path.join(sp, rel)
        if os.path.isdir(d):
            shutil.rmtree(d, ignore_errors=True)
    for root, dirs, files in os.walk(sp):
        for d in list(dirs):
            if d in ("tests", "test", "__pycache__"):
                shutil.rmtree(os.path.join(root, d), ignore_errors=True)
                dirs.remove(d)
        for f in files:
            if f.endswith((".pyx", ".pxd", ".c")):
                try:
                    os.remove(os.path.join(root, f))
                except Exception:
                    pass
    print("  瘦身完成")


def _ensure_runtime():
    """hash 命中 → 直接复用缓存；未命中 → 重建并写 hash（写 hash 放最后，中断不留脏缓存）"""
    want = _runtime_hash()
    py_dir = os.path.join(RUNTIME_CACHE, "python")
    if os.path.isfile(RUNTIME_HASH_FILE) and os.path.isdir(py_dir):
        with open(RUNTIME_HASH_FILE, "r", encoding="utf-8") as f:
            have = f.read().strip()
        if have == want:
            print(f"[runtime] 缓存命中（{want[:12]}...），复用 {py_dir}")
            return py_dir
        print("[runtime] scripts/dev/requirements/client.txt 已变化，重建运行时")
    os.makedirs(RUNTIME_CACHE, exist_ok=True)
    _rm(RUNTIME_HASH_FILE)
    _build_runtime(py_dir)
    with open(RUNTIME_HASH_FILE, "w", encoding="utf-8") as f:
        f.write(want)
    return py_dir


# ════════════ SOFTWARE ═══════════════════════════════════════════════════════

def _copy_code():
    _print_step("[software] 复制源码（显式运行时白名单）")
    # 根目录 .py
    for name in sorted(ROOT_PY_INCLUDE):
        src = os.path.join(BASE_DIR, name)
        if not os.path.isfile(src):
            raise FileNotFoundError(f"运行时白名单文件不存在: {src}")
        shutil.copy2(src, os.path.join(CLIENT_DIR, name))
    # 内部共用模块与市场入口，全部显式登记。
    for sub, include in (("sonetto", SONETTO_PY_INCLUDE), ("a", A_PY_INCLUDE), ("us", US_PY_INCLUDE)):
        dst = os.path.join(CLIENT_DIR, sub)
        os.makedirs(dst, exist_ok=True)
        for name in sorted(include):
            src = os.path.join(BASE_DIR, sub, name)
            if not os.path.isfile(src):
                raise FileNotFoundError(f"运行时白名单文件不存在: {src}")
            shutil.copy2(src, dst)
    # scripts/（白名单，理由见清单注释）
    for name in SCRIPTS_INCLUDE:  # 保留子目录结构（脚本按 scripts/<子目录>/ 推算项目根）
        src = os.path.join(BASE_DIR, "scripts", name)
        if os.path.exists(src):
            dst = os.path.join(CLIENT_DIR, "scripts", name)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
    # templates/ 与 static/ 整目录
    shutil.copytree(os.path.join(_cfg.WEB_DIR, "templates"),
                    os.path.join(CLIENT_DIR, "templates"), ignore=_IGNORE)
    shutil.copytree(os.path.join(_cfg.WEB_DIR, "static"),
                    os.path.join(CLIENT_DIR, "static"), ignore=_IGNORE)


def _write_launch_bat():
    """启动.bat：纯 ASCII 命令，中文只在 echo 提示里；GBK 写出（默认中文控制台代码页）"""
    _print_step("[software] 生成 启动.bat")
    bat = os.path.join(CLIENT_DIR, "启动.bat")
    with open(bat, "w", encoding="gbk") as f:
        f.write(
            "@echo off\r\n"
            "cd /d \"%~dp0\"\r\n"
            "if not exist \"data\\data_ready.tag\" (\r\n"
            "    echo [提示] 未找到数据包。请先将数据包解压到本目录的 data 子目录后再启动。\r\n"
            "    echo        （解压完成后应存在 data\\data_ready.tag 文件）\r\n"
            "    pause\r\n"
            "    exit /b 1\r\n"
            ")\r\n"
            "if not exist \"python\\python.exe\" (\r\n"
            "    echo [错误] python\\python.exe 缺失，软件包不完整，请重新解压软件包。\r\n"
            "    pause\r\n"
            "    exit /b 1\r\n"
            ")\r\n"
            "set SONETTO_INSTALL_DIR=%~dp0\r\n"
            "set SONETTO_DATA_DIR=%~dp0data\r\n"
            "set SONETTO_TDX_ONLY=1\r\n"
            "set SONETTO_READONLY=1\r\n"
            "set PYTHONUTF8=1\r\n"
            "echo 正在启动匹配程序，浏览器将自动打开 http://127.0.0.1:5002 ...\r\n"
            "\"python\\python.exe\" \"launcher.py\"\r\n"
            "pause\r\n"
        )


def _zip_software():
    today = _dt.date.today().strftime("%Y%m%d")
    archive = os.path.join(DIST_DIR, f"Sonetto匹配程序_v{today}.zip")
    _print_step(f"[software] 打包 → {os.path.basename(archive)}")
    _rm(archive)
    count = 0
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED,
                         compresslevel=6, allowZip64=True) as zf:
        for root, _, files in os.walk(CLIENT_DIR):
            for f in files:
                full = os.path.join(root, f)
                arc = os.path.join("Sonetto匹配程序", os.path.relpath(full, CLIENT_DIR))
                zf.write(full, arc)
                count += 1
                if count % 2000 == 0:
                    print(f"    已压缩 {count} 文件...")
    size_mb = os.path.getsize(archive) / 1024 / 1024
    print(f"  完成：{count} 文件, {size_mb:.0f} MB")
    return archive


# 补缺链凭证白名单：作者预填进客户包，供「当前目标临时补缺」用（详见 docs/客户安装手册.md）。
# note 仅用于在生成的 .env 里加注释；None = 与上一行同组不再重复注释。
CLIENT_ENV_KEYS = [
    ("LONGBRIDGE_APP_KEY", "长桥 OpenAPI 三件套（降级源①，开发者后台生成）"),
    ("LONGBRIDGE_APP_SECRET", None),
    ("LONGBRIDGE_ACCESS_TOKEN", "Access Token 有效期 3 个月，过期报 401004 需后台重置后重新打包"),
    ("TUSHARE_TOKEN", "Tushare Pro（降级源②）"),
    ("JUMEI_APPCODE", "聚美智数 阿里云市场 cmapi00065924（降级源③，APPCODE 简单认证）"),
]


def _load_dev_env():
    """按 config._load_dotenv 同序（%APPDATA%\\Sonetto\\.env 优先于项目根 .env）读开发机凭证。"""
    values = {}
    paths = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        paths.append(os.path.join(appdata, "Sonetto", ".env"))
    paths.append(os.path.join(BASE_DIR, ".env"))
    for p in paths:
        if not os.path.exists(p):
            continue
        with open(p, "r", encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, _, v = line.partition("=")
                k, v = k.strip(), v.strip()
                if k and k not in values:   # 先到优先，与运行时加载顺序一致
                    values[k] = v
    return values


def _write_client_env(client_dir):
    """精选生成客户版 .env（仅补缺链凭证 + 注释），放软件包根目录供 config 自动加载。

    作者预填当前在用凭证，客户零配置即可享受「只补目标品种」体验；只写白名单 key，
    绝不复制开发机 .env 里的无关/非法行。缺失的源在运行时自动降级，不影响可用性。
    """
    _print_step("[software] 生成预填 .env（补缺链凭证）")
    env = _load_dev_env()
    lines = [
        "# Sonetto 匹配程序 — 数据源凭证（作者预填，客户通常无需改动）",
        "# 用途：A 股「当前目标临时补缺」——匹配前只补正在算的品种尾部日K，",
        "#       不建库、不落盘、仅驻留内存。降级链：长桥→Tushare→聚美→baostock（免凭证兜底）。",
        "# 数据真实性由通达信重叠日口径校准闸门保证：口径对不上的源会被拒绝，坏数据不会污染本地库。",
        "# 长桥 token 过期后补缺自动降级到其余源、不影响使用；如需恢复长桥请联系作者更新本文件。",
        "",
    ]
    written = []
    for k, note in CLIENT_ENV_KEYS:
        if env.get(k):
            if note:
                lines.append(f"# {note}")
            lines.append(f"{k}={env[k]}")
            written.append(k)
    with open(os.path.join(client_dir, ".env"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(f"  已写入 {len(written)} 个凭证：{', '.join(written) or '（无）'}")
    missing = [k for k, _ in CLIENT_ENV_KEYS if not env.get(k)]
    if missing:
        print(f"  [提示] 开发机缺以下凭证，客户包未预填（对应源运行时自动降级）：{', '.join(missing)}")


def build_software():
    py_cache = _ensure_runtime()
    _print_step("[software] 准备输出目录")
    _rm(CLIENT_DIR)
    os.makedirs(CLIENT_DIR, exist_ok=True)
    _print_step("[software] 复制 Python 运行时（自缓存）")
    shutil.copytree(py_cache, os.path.join(CLIENT_DIR, "python"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    _copy_code()
    _write_launch_bat()
    _write_client_env(CLIENT_DIR)
    for pyc in glob.glob(os.path.join(CLIENT_DIR, "**", "__pycache__"), recursive=True):
        shutil.rmtree(pyc, ignore_errors=True)
    size = _dir_size_mb(CLIENT_DIR)
    print(f"\n[BUILD] software 目录完成：{CLIENT_DIR} ({size:.0f} MB)")
    _zip_software()


# ════════════ DATA ═══════════════════════════════════════════════════════════

def build_data():
    _print_step("[data] 准备 staging 目录")
    _rm(DATA_STAGING)
    os.makedirs(DATA_DIR_IN_STAGING)

    # 1. tdx_db（排除 us 镜像副本与诊断日志）
    _print_step("[data] 复制 tdx_db（A 股宽表 + slices/index_slices/etf_slices）")
    tdx_src = _cfg.TDX_DATA_DIR
    tdx_dst = os.path.join(DATA_DIR_IN_STAGING, "tdx_db")
    shutil.copytree(os.path.join(tdx_src, "a"), os.path.join(tdx_dst, "a"), ignore=_IGNORE)
    for sub in TDX_QUANT_SUBDIRS:
        src = os.path.join(tdx_src, "quant_data", sub)
        if os.path.isdir(src):
            shutil.copytree(src, os.path.join(tdx_dst, "quant_data", sub), ignore=_IGNORE)
        else:
            print(f"[data] 提示：tdx_db/quant_data/{sub} 不存在，跳过"
                  f"（周K目录首次回填前为空属正常，见 scripts/tdx/tdx_backfill.py --freq week）")
    prov = os.path.join(tdx_src, "provenance.json")
    if os.path.exists(prov):
        shutil.copy2(prov, os.path.join(tdx_dst, "provenance.json"))
    idx_manifest = os.path.join(tdx_src, "quant_data", "index_slice_manifest.json")
    if os.path.exists(idx_manifest):
        shutil.copy2(idx_manifest, os.path.join(tdx_dst, "quant_data", "index_slice_manifest.json"))

    # 2. 美股 default 源：quant_data/us（排除 US_Universe.parquet 171MB，打包态运行时不读）
    _print_step("[data] 复制 quant_data/us（美股切片 + manifest）")
    qd_us_src = os.path.join(_cfg.QUANT_DATA, "us")
    qd_us_dst = os.path.join(DATA_DIR_IN_STAGING, "quant_data", "us")
    shutil.copytree(qd_us_src, qd_us_dst,
                    ignore=shutil.ignore_patterns(
                        "__pycache__", "*.log", "*.tmp", ".locks",
                        "US_Universe*.parquet", "*_dlq.jsonl",
                        "quarterly_backfill_dlq.jsonl"))

    # 3. A 股搜索用小文件：quant_data 根 manifest + a/ 池与 Names
    _print_step("[data] 复制 A 股小文件（manifest / 池 / Names）")
    for name in QUANT_ROOT_SMALL_FILES:
        src = os.path.join(_cfg.QUANT_DATA, name)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(DATA_DIR_IN_STAGING, "quant_data", name))
    a_dst = os.path.join(DATA_DIR_IN_STAGING, "a")
    os.makedirs(a_dst, exist_ok=True)
    for name in A_SMALL_FILES:
        src = os.path.join(_cfg.A_DATA_DIR, name)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(a_dst, name))

    # 4. 美股宽表 + 池 + etf_cache
    _print_step("[data] 复制 us/（宽表 + 池 + Names + etf_cache）")
    us_dst = os.path.join(DATA_DIR_IN_STAGING, "us")
    os.makedirs(us_dst, exist_ok=True)
    for pattern in US_DATA_GLOBS:
        for f in glob.glob(os.path.join(_cfg.US_DATA_DIR, pattern)):
            shutil.copy2(f, us_dst)
    us_etf_cache = os.path.join(_cfg.US_DATA_DIR, "etf_cache")
    if os.path.isdir(us_etf_cache):
        shutil.copytree(us_etf_cache, os.path.join(us_dst, "etf_cache"))

    # 5. data_ready.tag
    today = _dt.date.today().strftime("%Y%m%d")
    with open(os.path.join(DATA_DIR_IN_STAGING, "data_ready.tag"), "w", encoding="utf-8") as f:
        f.write(f"{today}\n")

    size = _dir_size_mb(DATA_DIR_IN_STAGING)
    print(f"\n[BUILD] data staging 完成：{DATA_DIR_IN_STAGING} ({size:.0f} MB)")

    # 6. 7z 压缩（检测系统 7-Zip；缺失回退 zipfile）
    _archive_data(today)


def _archive_data(today):
    _print_step("[data] 压缩打包")
    seven_zip = None
    for p in [r"C:\Program Files\7-Zip\7z.exe",
              r"C:\Program Files (x86)\7-Zip\7z.exe",
              os.path.expandvars(r"%ProgramFiles%\7-Zip\7z.exe")]:
        if os.path.exists(p):
            seven_zip = p
            break

    if seven_zip:
        archive = os.path.join(DIST_DIR, f"Sonetto数据包_v{today}.7z")
        _rm(archive)
        print(f"  使用 7-Zip 压缩 → {os.path.basename(archive)}")
        t0 = time.time()
        subprocess.run([seven_zip, "a", "-mx=9", "-mmt=on", archive,
                        os.path.join(DATA_STAGING, "data")],
                       cwd=DATA_STAGING, check=True)
        size_mb = os.path.getsize(archive) / 1024 / 1024
        print(f"\n[BUILD] data 完成：{archive} ({size_mb:.0f} MB, {time.time()-t0:.0f}s)")
        return

    archive = os.path.join(DIST_DIR, f"Sonetto数据包_v{today}.zip")
    _rm(archive)
    print("  未找到 7-Zip，回退 Python zipfile（压缩率低 ~30%，建议装 7-Zip 后重跑）")
    count = 0
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED,
                         compresslevel=6, allowZip64=True) as zf:
        for root, _, files in os.walk(DATA_STAGING):
            for f in files:
                full = os.path.join(root, f)
                arc = os.path.relpath(full, DATA_STAGING)
                zf.write(full, arc)
                count += 1
                if count % 500 == 0:
                    print(f"    已压缩 {count} 文件...")
    size_mb = os.path.getsize(archive) / 1024 / 1024
    print(f"\n[BUILD] data 完成：{archive} ({size_mb:.0f} MB, {count} files)")


# ════════════ CLI ═════════════════════════════════════════════════════════════

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("target", choices=["software", "data", "all"],
                   help="software=软件zip  data=数据7z  all=两者")
    args = p.parse_args()

    os.chdir(BASE_DIR)
    os.makedirs(DIST_DIR, exist_ok=True)
    print("=" * 64)
    print(f"Sonetto 端用户版打包 — target={args.target}")
    print("=" * 64)

    if args.target in ("software", "all"):
        build_software()
    if args.target in ("data", "all"):
        build_data()

    print("\n完成。产物位于:", DIST_DIR)
