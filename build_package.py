"""一键打包脚本 — Sonetto 桌面分发产物

两个独立产物（数据与代码分离，方便分别更新）：

  python build_package.py software   →  dist/sonetto-software/
      软件本体目录：嵌入 Python + 依赖 + 源码 + templates + static
      产物给 electron-builder 通过 extraResources 打入 NSIS 安装包

  python build_package.py data       →  dist/Sonetto_数据包_v<YYYYMMDD>.7z
      数据快照：quant_data + a/*.parquet + us/*.parquet + names + etf_cache
      客户解压到 <安装目录>/resources/python-backend/data/

  python build_package.py all        →  依次执行 software + data
"""
import argparse
import datetime as _dt
import glob
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DIST_DIR = os.path.join(BASE_DIR, "dist")
SOFTWARE_DIR = os.path.join(DIST_DIR, "sonetto-software")  # 给 electron-builder extraResources 用
DATA_STAGING = os.path.join(DIST_DIR, "sonetto-data")      # 数据包 staging 目录
DATA_DIR_IN_STAGING = os.path.join(DATA_STAGING, "data")   # 客户解压时实际放置位置

PYTHON_EMBED_URL = "https://www.python.org/ftp/python/3.14.4/python-3.14.4-embed-amd64.zip"
GET_PIP_URL = "https://bootstrap.pypa.io/get-pip.py"

# 代码白名单：根目录哪些 .py 要进入软件包
ROOT_PY_INCLUDE = {
    "launcher.py", "config.py", "engine.py", "app_base.py",
    "etf_extractor.py", "pool_filter.py", "etf_weight_monitor.py",
    "trade_cal.py", "scheduler.py",   # scheduler 客户模式禁用但 import 链需要
    "error_messages.py",              # app_base.py 依赖
}
# 排除的根目录 .py（即使在 ROOT_PY_INCLUDE 外也确认不要）
ROOT_PY_EXCLUDE = {
    "build_package.py", "run_engine.py", "update_all.py", "gap_fill.py",
}
# 排除的子目录（整个不进软件包）
SUBDIR_EXCLUDE = {"cross_market", "scripts", "tests", ".claude", "dist", "node_modules"}

# 数据包要复制的相对路径模式（dev 项目根下的）→ 数据包内的目标
DATA_QUANT_SUBDIRS = ["slices", "index_slices", "us", "etf_weights"]
DATA_QUANT_FILES = [
    "slice_manifest.json", "index_slice_manifest.json",
    "A_Share_Universe.parquet",   # 引擎读
]
A_DATA_GLOBS = [
    "A_Share_Daily_Close_Wide*.parquet",
    "A_Share_Weekly_Close_Wide*.parquet",
    "A_Share_Daily_Amount_Wide*.parquet",
    "A_Share_Daily_Close_Wide_Names.json",
    "stock_pool*.json",
    "etf_sources.json",
]
US_DATA_GLOBS = [
    "US_Daily_Close_Wide*.parquet",
    "US_Weekly_Close_Wide*.parquet",
    "US_Daily_Close_Wide_Names.json",
    "stock_pool*.json",
    "etf_sources.json",
    "stock_list_*.json",
]


def _print_step(s):
    print(f"\n[BUILD] {s}")


def _rm(path):
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
    elif os.path.isfile(path):
        try: os.remove(path)
        except Exception: pass


def _copytree(src, dst, ignore=None):
    if not os.path.exists(src):
        return False
    _rm(dst)
    shutil.copytree(src, dst, ignore=ignore)
    return True


# ════════════ SOFTWARE BUILD ════════════════════════════════════════════════

def _prepare_software_dir():
    _print_step("[software/1] 准备输出目录")
    # Windows 文件锁可能导致 _rm 不立即完整成功；用 exist_ok + 内部清空兜底
    _rm(SOFTWARE_DIR)
    os.makedirs(SOFTWARE_DIR, exist_ok=True)
    # 清空已存在目录里的内容（保留目录本身避免 Windows 锁）
    for name in os.listdir(SOFTWARE_DIR):
        p = os.path.join(SOFTWARE_DIR, name)
        try:
            if os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
            else:
                os.remove(p)
        except Exception:
            pass


def _embed_python():
    _print_step("[software/2] 下载并配置嵌入式 Python 3.14.4")
    py_dir = os.path.join(SOFTWARE_DIR, "python")
    os.makedirs(py_dir, exist_ok=True)

    zip_path = os.path.join(tempfile.gettempdir(), "python-embed.zip")
    if not os.path.exists(zip_path):
        print("  下载 python-embed (~13MB)...")
        urllib.request.urlretrieve(PYTHON_EMBED_URL, zip_path)
    else:
        print("  使用缓存的 python-embed.zip")

    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(py_dir)

    # _pth：启用 site，添加 ..（python-backend/ 父目录，让 launcher.py、config 等可 import）
    # + Lib/site-packages（第三方依赖）
    pth_file = os.path.join(py_dir, "python314._pth")
    with open(pth_file, "r", encoding="utf-8") as f:
        content = f.read()
    content = content.replace("#import site", "import site")
    if "Lib/site-packages" not in content:
        content += "\nLib/site-packages\n"
    if "..\n" not in content and "..\r\n" not in content:
        content += "..\n"   # 上一级目录 = python-backend/，含 launcher.py、config.py 等
    with open(pth_file, "w", encoding="utf-8") as f:
        f.write(content)
    print("  python314._pth 已配置（含 .. 让顶层 .py 可 import）")

    # 安装 pip
    get_pip = os.path.join(tempfile.gettempdir(), "get-pip.py")
    if not os.path.exists(get_pip):
        urllib.request.urlretrieve(GET_PIP_URL, get_pip)
    print("  安装 pip...")
    subprocess.run(
        [os.path.join(py_dir, "python.exe"), get_pip, "--no-warn-script-location"],
        cwd=py_dir, check=True, capture_output=True,
    )


def _install_deps():
    _print_step("[software/3] 安装 requirements.txt 依赖（到嵌入式 site-packages）")
    py_dir = os.path.join(SOFTWARE_DIR, "python")
    target = os.path.join(py_dir, "Lib", "site-packages")
    req = os.path.join(BASE_DIR, "requirements.txt")
    # PYTHONNOUSERSITE=1 + --target：强制装到嵌入式 site-packages，避免 pip
    # 看到用户全局 Python 已有依赖而跳过安装
    env = os.environ.copy()
    env["PYTHONNOUSERSITE"] = "1"
    # 1. 先装 setuptools + wheel（pip 构建 sdist 需要 setuptools.build_meta）
    print("  装 setuptools + wheel...")
    subprocess.run(
        [os.path.join(py_dir, "python.exe"), "-m", "pip", "install",
         "setuptools", "wheel", "--target", target,
         "--no-warn-script-location", "--no-cache-dir"],
        cwd=py_dir, check=True, env=env,
    )
    # 2. 装业务依赖
    print("  装 requirements.txt...")
    subprocess.run(
        [os.path.join(py_dir, "python.exe"), "-m", "pip", "install",
         "-r", req, "--target", target, "--no-warn-script-location",
         "--no-cache-dir"],
        cwd=py_dir, check=True, env=env,
    )


def _slim_deps():
    """瘦身 site-packages：删 tests / docs / 源码格式（不影响运行）"""
    _print_step("[software/3b] 瘦身依赖（删 tests、include、源码格式）")
    sp = os.path.join(SOFTWARE_DIR, "python", "Lib", "site-packages")
    if not os.path.isdir(sp):
        print("  site-packages 不存在，跳过")
        return

    # 按目录精确删除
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

    # 全包扫描：删 tests/ 子目录、.pyi 类型存根、.c 源码
    for root, dirs, files in os.walk(sp):
        for d in list(dirs):
            if d in ("tests", "test", "__pycache__"):
                shutil.rmtree(os.path.join(root, d), ignore_errors=True)
                dirs.remove(d)
        for f in files:
            if f.endswith((".pyx", ".pxd", ".c")) and "site-packages" in root:
                try: os.remove(os.path.join(root, f))
                except Exception: pass

    print("  瘦身完成")


def _copy_code():
    _print_step("[software/4] 复制源码")
    # 根目录 .py：白名单
    for f in glob.glob(os.path.join(BASE_DIR, "*.py")):
        name = os.path.basename(f)
        if name in ROOT_PY_EXCLUDE:
            continue
        if name not in ROOT_PY_INCLUDE:
            continue
        shutil.copy2(f, os.path.join(SOFTWARE_DIR, name))
    # .env.example
    env_example = os.path.join(BASE_DIR, ".env.example")
    if os.path.exists(env_example):
        shutil.copy2(env_example, os.path.join(SOFTWARE_DIR, ".env.example"))
    # a/, us/ 下的 .py 子目录（只代码，不数据）
    for sub in ("a", "us"):
        sub_src = os.path.join(BASE_DIR, sub)
        sub_dst = os.path.join(SOFTWARE_DIR, sub)
        os.makedirs(sub_dst, exist_ok=True)
        for f in glob.glob(os.path.join(sub_src, "*.py")):
            shutil.copy2(f, sub_dst)
        # __init__.py（如有）
        for f in glob.glob(os.path.join(sub_src, "__init__.py")):
            shutil.copy2(f, sub_dst)
    # templates/, static/
    _copytree(os.path.join(BASE_DIR, "templates"), os.path.join(SOFTWARE_DIR, "templates"))
    _copytree(os.path.join(BASE_DIR, "static"),    os.path.join(SOFTWARE_DIR, "static"))


def _drop_dev_launcher_fallback():
    """生成 dev fallback 启动器.bat（客户实际通过 Sonetto.exe 启动；这个仅用于诊断）"""
    bat = os.path.join(SOFTWARE_DIR, "_dev_启动器.bat")
    with open(bat, "w", encoding="gbk") as f:
        f.write(
            "@echo off\n"
            "chcp 65001 >nul\n"
            "cd /d \"%~dp0\"\n"
            "if not exist \"data\\data_ready.tag\" (\n"
            "    echo [错误] data\\data_ready.tag 缺失。请确认数据包已解压到此目录的 data\\ 子目录。\n"
            "    pause\n"
            "    exit /b 1\n"
            ")\n"
            "if not exist \"python\\python.exe\" (\n"
            "    echo [错误] python\\python.exe 缺失。\n"
            "    pause\n"
            "    exit /b 1\n"
            ")\n"
            "set SONETTO_INSTALL_DIR=%~dp0\n"
            "set SONETTO_DATA_DIR=%~dp0data\n"
            "set SONETTO_READONLY=1\n"
            "set PYTHONUTF8=1\n"
            "echo 启动 launcher.py（dev 诊断模式，正常使用请通过 Sonetto.exe）...\n"
            "\"python\\python.exe\" \"launcher.py\"\n"
            "pause\n"
        )


def build_software():
    """build software 目录（不打包，由 electron-builder extraResources 收）"""
    _prepare_software_dir()
    _embed_python()
    _install_deps()
    _slim_deps()
    _copy_code()
    _drop_dev_launcher_fallback()
    # 清理 __pycache__
    for pyc in glob.glob(os.path.join(SOFTWARE_DIR, "**", "__pycache__"), recursive=True):
        shutil.rmtree(pyc, ignore_errors=True)
    size = _dir_size_mb(SOFTWARE_DIR)
    print(f"\n[BUILD] software 完成：{SOFTWARE_DIR} ({size:.0f} MB)")
    print("       下一步：cd report-manager && npm run build")


# ════════════ DATA BUILD ════════════════════════════════════════════════════

def _prepare_data_dir():
    _print_step("[data/1] 准备 staging 目录")
    _rm(DATA_STAGING)
    os.makedirs(DATA_DIR_IN_STAGING)
    os.makedirs(os.path.join(DATA_DIR_IN_STAGING, "quant_data"))
    os.makedirs(os.path.join(DATA_DIR_IN_STAGING, "a"))
    os.makedirs(os.path.join(DATA_DIR_IN_STAGING, "us"))


def _copy_data_files():
    _print_step("[data/2] 复制 quant_data + a/parquet + us/parquet")
    qd_src = os.path.join(BASE_DIR, "quant_data")
    qd_dst = os.path.join(DATA_DIR_IN_STAGING, "quant_data")
    ignore = shutil.ignore_patterns(
        "__pycache__", "*.log", "failed_dead_letters.txt",
        ".locks", "*.tmp",
    )

    # quant_data/ 子目录与文件
    for sub in DATA_QUANT_SUBDIRS:
        src = os.path.join(qd_src, sub)
        if not os.path.exists(src):
            continue
        dst = os.path.join(qd_dst, sub)
        shutil.copytree(src, dst, ignore=ignore)
    for f in DATA_QUANT_FILES:
        src = os.path.join(qd_src, f)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(qd_dst, f))

    # a/ 数据文件
    a_dst = os.path.join(DATA_DIR_IN_STAGING, "a")
    for pattern in A_DATA_GLOBS:
        for f in glob.glob(os.path.join(BASE_DIR, "a", pattern)):
            shutil.copy2(f, a_dst)
    a_etf_cache = os.path.join(BASE_DIR, "a", "etf_cache")
    if os.path.isdir(a_etf_cache):
        shutil.copytree(a_etf_cache, os.path.join(a_dst, "etf_cache"))

    # us/ 数据文件
    us_dst = os.path.join(DATA_DIR_IN_STAGING, "us")
    for pattern in US_DATA_GLOBS:
        for f in glob.glob(os.path.join(BASE_DIR, "us", pattern)):
            shutil.copy2(f, us_dst)
    us_etf_cache = os.path.join(BASE_DIR, "us", "etf_cache")
    if os.path.isdir(us_etf_cache):
        shutil.copytree(us_etf_cache, os.path.join(us_dst, "etf_cache"))


def _write_data_ready_tag():
    _print_step("[data/3] 写入 data_ready.tag")
    tag = os.path.join(DATA_DIR_IN_STAGING, "data_ready.tag")
    today = _dt.date.today().strftime("%Y%m%d")
    with open(tag, "w", encoding="utf-8") as f:
        f.write(f"{today}\n")


def _archive_data():
    _print_step("[data/4] 打包压缩")
    today = _dt.date.today().strftime("%Y%m%d")

    # 优先 7-Zip（压缩率高、速度快）
    seven_zip = None
    for p in [
        r"C:\Program Files\7-Zip\7z.exe",
        r"C:\Program Files (x86)\7-Zip\7z.exe",
        os.path.expandvars(r"%ProgramFiles%\7-Zip\7z.exe"),
    ]:
        if os.path.exists(p):
            seven_zip = p
            break

    if seven_zip:
        archive = os.path.join(DIST_DIR, f"Sonetto_数据包_v{today}.7z")
        _rm(archive)
        print(f"  使用 7-Zip 压缩 → {os.path.basename(archive)}")
        subprocess.run(
            [seven_zip, "a", "-mx=9", "-mmt=on", archive,
             os.path.join(DATA_STAGING, "data")],
            cwd=DATA_STAGING, check=True,
        )
        size_mb = os.path.getsize(archive) / 1024 / 1024
        print(f"\n[BUILD] data 完成：{archive} ({size_mb:.0f} MB)")
        return

    # Fallback: 内置 zipfile（pure Python，allowZip64 支持 >2GB）
    archive = os.path.join(DIST_DIR, f"Sonetto_数据包_v{today}.zip")
    _rm(archive)
    print(f"  未找到 7-Zip，使用 Python zipfile fallback → {os.path.basename(archive)}")
    print("  （压缩率比 7-Zip 低 ~30%，强烈建议装 7-Zip 后重跑）")
    import zipfile
    file_count = 0
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as zf:
        for root, _, files in os.walk(DATA_STAGING):
            for f in files:
                full = os.path.join(root, f)
                arc = os.path.relpath(full, DATA_STAGING)
                zf.write(full, arc)
                file_count += 1
                if file_count % 500 == 0:
                    print(f"    已压缩 {file_count} 文件...")
    size_mb = os.path.getsize(archive) / 1024 / 1024
    print(f"\n[BUILD] data 完成：{archive} ({size_mb:.0f} MB, {file_count} files)")


def build_data():
    _prepare_data_dir()
    _copy_data_files()
    _write_data_ready_tag()
    _archive_data()


# ════════════ helpers ══════════════════════════════════════════════════════

def _dir_size_mb(path):
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try: total += os.path.getsize(os.path.join(root, f))
            except Exception: pass
    return total / 1024 / 1024


# ════════════ CLI ════════════════════════════════════════════════════════════

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("target", choices=["software", "data", "all"],
                   help="software=代码包(给 electron-builder)  data=数据7z  all=两者")
    args = p.parse_args()

    os.chdir(BASE_DIR)
    os.makedirs(DIST_DIR, exist_ok=True)
    print("=" * 64)
    print(f"Sonetto 打包 — target={args.target}")
    print("=" * 64)

    if args.target in ("software", "all"):
        build_software()
    if args.target in ("data", "all"):
        build_data()

    print("\n完成。产物位于:", DIST_DIR)
