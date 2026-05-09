"""
一键打包脚本 — 生成可分发的 形态复盘引擎.7z
输出: dist/形态复盘引擎/  →  dist/形态复盘引擎.7z
"""
import os, sys, shutil, subprocess, urllib.request, tempfile, zipfile, glob

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DIST_DIR = os.path.join(BASE_DIR, "dist")
OUT_DIR = os.path.join(DIST_DIR, "形态复盘引擎")
PYTHON_EMBED_URL = "https://www.python.org/ftp/python/3.14.4/python-3.14.4-embed-amd64.zip"
GET_PIP_URL = "https://bootstrap.pypa.io/get-pip.py"

# ── Step 1: 准备输出目录 ──
def step1_prepare():
    if os.path.exists(OUT_DIR):
        shutil.rmtree(OUT_DIR)
    os.makedirs(OUT_DIR)
    print(f"[1/7] 输出目录已准备: {OUT_DIR}")

# ── Step 2: 下载并配置嵌入式 Python ──
def step2_embed_python():
    py_dir = os.path.join(OUT_DIR, "python")
    if os.path.exists(py_dir):
        shutil.rmtree(py_dir)
    os.makedirs(py_dir)

    # 下载嵌入 Python
    zip_path = os.path.join(tempfile.gettempdir(), "python-embed.zip")
    if not os.path.exists(zip_path):
        print("  下载 Python 3.14.4 嵌入式版本 (~13MB)...")
        urllib.request.urlretrieve(PYTHON_EMBED_URL, zip_path)
    else:
        print("  使用已缓存的 Python 嵌入式包")

    with zipfile.ZipFile(zip_path, 'r') as zf:
        zf.extractall(py_dir)
    print(f"  Python 嵌入式解压到: {py_dir}")

    # 修改 python314._pth: 取消 import site 注释 + 添加 Lib/site-packages
    pth_file = os.path.join(py_dir, "python314._pth")
    with open(pth_file, "r") as f:
        content = f.read()
    content = content.replace("#import site", "import site")
    content += "\nLib/site-packages\n"
    with open(pth_file, "w") as f:
        f.write(content)
    print("  python314._pth 已配置")

    # 下载并安装 pip
    get_pip = os.path.join(tempfile.gettempdir(), "get-pip.py")
    if not os.path.exists(get_pip):
        urllib.request.urlretrieve(GET_PIP_URL, get_pip)
    print("  安装 pip...")
    subprocess.run([os.path.join(py_dir, "python.exe"), get_pip, "--no-warn-script-location"],
                   cwd=py_dir, check=True, capture_output=True)
    print("  pip 安装完成")

# ── Step 3: 安装依赖 ──
def step3_install_deps():
    py_dir = os.path.join(OUT_DIR, "python")
    req = os.path.join(BASE_DIR, "requirements.txt")
    print("  安装 Python 依赖...")
    subprocess.run([os.path.join(py_dir, "python.exe"), "-m", "pip", "install",
                    "-r", req, "--no-warn-script-location"],
                   cwd=py_dir, check=True)
    print("  依赖安装完成")

# ── Step 4: 复制源码 ──
def step4_copy_code():
    src_files = glob.glob(os.path.join(BASE_DIR, "*.py"))
    for f in src_files:
        name = os.path.basename(f)
        if name in ("build_package.py",):
            continue
        shutil.copy2(f, os.path.join(OUT_DIR, name))
    # 复制 .env.example (不含真实 token)
    env_example = os.path.join(BASE_DIR, ".env.example")
    if os.path.exists(env_example):
        shutil.copy2(env_example, os.path.join(OUT_DIR, ".env.example"))
    # 子目录
    for sub in ["a", "us"]:
        sub_src = os.path.join(BASE_DIR, sub)
        sub_dst = os.path.join(OUT_DIR, sub)
        if os.path.exists(sub_dst):
            shutil.rmtree(sub_dst)
        os.makedirs(sub_dst)
        for f in glob.glob(os.path.join(sub_src, "*.py")):
            shutil.copy2(f, sub_dst)
    # templates/
    _copy_dir(os.path.join(BASE_DIR, "templates"), os.path.join(OUT_DIR, "templates"))
    # engine.py + app_base.py + etf_extractor.py 在主目录
    for f in ["engine.py", "app_base.py", "etf_extractor.py", "pool_filter.py", "update_all.py"]:
        src = os.path.join(BASE_DIR, f)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(OUT_DIR, f))
    print(f"[4/7] 源码已复制")

# ── Step 5: 复制数据 ──
def step5_copy_data():
    # A股数据
    _copy_dir("quant_data", os.path.join(OUT_DIR, "quant_data"))
    # 美股数据 (quant_data/us)
    us_src = os.path.join(BASE_DIR, "quant_data", "us")
    us_dst = os.path.join(OUT_DIR, "quant_data", "us")
    _copy_dir(us_src, us_dst)
    # 池配置
    for pool_file in glob.glob(os.path.join(BASE_DIR, "a", "stock_pool*.json")):
        shutil.copy2(pool_file, os.path.join(OUT_DIR, "a"))
    for pool_file in glob.glob(os.path.join(BASE_DIR, "us", "stock_pool*.json")):
        shutil.copy2(pool_file, os.path.join(OUT_DIR, "us"))
    # 股票列表 (美股)
    for f in glob.glob(os.path.join(BASE_DIR, "us", "stock_list_*.json")):
        shutil.copy2(f, os.path.join(OUT_DIR, "us"))
    # 名称文件
    for f in glob.glob(os.path.join(BASE_DIR, "a", "*_Names.json")):
        shutil.copy2(f, os.path.join(OUT_DIR, "a"))
    for f in glob.glob(os.path.join(BASE_DIR, "us", "*_Names.json")):
        shutil.copy2(f, os.path.join(OUT_DIR, "us"))
    # ETF sources + cache
    for f in glob.glob(os.path.join(BASE_DIR, "a", "etf_sources.json")):
        shutil.copy2(f, os.path.join(OUT_DIR, "a"))
    for f in glob.glob(os.path.join(BASE_DIR, "us", "etf_sources.json")):
        shutil.copy2(f, os.path.join(OUT_DIR, "us"))
    _copy_dir(os.path.join(BASE_DIR, "a", "etf_cache"), os.path.join(OUT_DIR, "a", "etf_cache"))
    _copy_dir(os.path.join(BASE_DIR, "us", "etf_cache"), os.path.join(OUT_DIR, "us", "etf_cache"))
    # Wide parquet
    for f in glob.glob(os.path.join(BASE_DIR, "a", "*_Wide*.parquet")):
        shutil.copy2(f, os.path.join(OUT_DIR, "a"))
    for f in glob.glob(os.path.join(BASE_DIR, "us", "*_Wide*.parquet")):
        shutil.copy2(f, os.path.join(OUT_DIR, "us"))
    # 字体
    _copy_dir(os.path.join(BASE_DIR, "static"), os.path.join(OUT_DIR, "static"))
    # 报告目录 (空)
    os.makedirs(os.path.join(OUT_DIR, "a", "报告"), exist_ok=True)
    os.makedirs(os.path.join(OUT_DIR, "us", "报告"), exist_ok=True)
    # 数据就绪标记
    with open(os.path.join(OUT_DIR, "data_ready.tag"), "w") as f:
        f.write("1")
    # 清理死信队列
    for dlq in glob.glob(os.path.join(OUT_DIR, "quant_data", "**", "failed_dead_letters.txt"), recursive=True):
        os.remove(dlq)
    # 清理日志
    for log in glob.glob(os.path.join(OUT_DIR, "*.log")):
        os.remove(log)
    # 清理 __pycache__
    for pyc in glob.glob(os.path.join(OUT_DIR, "**", "__pycache__"), recursive=True):
        shutil.rmtree(pyc)
    print(f"[5/7] 数据已复制")

def _copy_dir(src, dst):
    if not os.path.exists(src):
        return
    if os.path.exists(dst):
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.log", "failed_dead_letters.txt",
                                                            "报告", "*.html", ".claude"))

# ── Step 6: 生成启动器.bat ──
def step6_create_launcher():
    bat = os.path.join(OUT_DIR, "启动器.bat")
    with open(bat, "w", encoding="gbk") as f:
        f.write(r"""@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist "data_ready.tag" (
    echo [错误] 数据包未就绪，请确认压缩包已完整解压。
    pause
    exit /b 1
)
if not exist "python\python.exe" (
    echo [错误] Python 运行时缺失，请确认压缩包已完整解压。
    pause
    exit /b 1
)
echo 正在启动形态复盘引擎...
start "" "python\python.exe" "launcher.py"
""")
    print(f"[6/7] 启动器.bat 已生成")

# ── Step 7: 压缩为 .7z ──
def step7_archive():
    archive = os.path.join(DIST_DIR, "形态复盘引擎.7z")
    if os.path.exists(archive):
        os.remove(archive)
    # 尝试找 7z.exe
    seven_zip = None
    for path in [
        r"C:\Program Files\7-Zip\7z.exe",
        r"C:\Program Files (x86)\7-Zip\7z.exe",
        os.path.expandvars(r"%ProgramFiles%\7-Zip\7z.exe"),
    ]:
        if os.path.exists(path):
            seven_zip = path
            break
    if seven_zip:
        subprocess.run([seven_zip, "a", "-mx=9", "-mmt=on", archive, os.path.join(DIST_DIR, "形态复盘引擎", "*")],
                       cwd=DIST_DIR, check=True)
        size = os.path.getsize(archive)
        print(f"[7/7] 已打包: {archive} ({size/1024/1024:.0f} MB)")
    else:
        print("[7/7] 未找到 7-Zip, 跳过压缩。手动压缩 dist/形态复盘引擎/ 目录即可。")
        print(f"  输出目录: {OUT_DIR}")

if __name__ == "__main__":
    os.chdir(BASE_DIR)
    print("=" * 60)
    print("形态复盘引擎 — 一键打包")
    print("=" * 60)
    step1_prepare()
    step2_embed_python()
    step3_install_deps()
    step4_copy_code()
    step5_copy_data()
    step6_create_launcher()
    try:
        step7_archive()
    except Exception as e:
        print(f"[7/7] 压缩失败: {e}")
        print(f"  手动压缩 dist/形态复盘引擎/ 目录即可。")
    print("\n完成! 可分发的文件位于: " + DIST_DIR)
