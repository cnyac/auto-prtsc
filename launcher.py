import os, sys, json, signal, threading, time, webbrowser, subprocess, urllib.request, urllib.error, re

# UTF-8 兼容：嵌入式 Python 在中文路径 / 中文文件名下避免 GBK 报错
os.environ.setdefault("PYTHONUTF8", "1")

from flask import Flask, render_template, jsonify, request, Response, send_from_directory

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ── 路径常量与凭证加载（封装态：SONETTO_* 环境变量驱动；dev 态：回落项目根）──
import config as _cfg

# ── 数据完整性检查 ──
def _check_data_ready():
    """启动前检查关键数据文件是否存在"""
    # 打包版本：检查标记文件
    if os.path.exists(os.path.join(_cfg.DATA_DIR, "data_ready.tag")):
        return True, ""
    # 开发版本：检查关键数据文件
    missing = []
    for rel in [
        os.path.join(_cfg.QUANT_DATA, "A_Share_Universe.parquet"),
        os.path.join(_cfg.QUANT_DATA, "us", "US_Universe.parquet"),
        os.path.join(_cfg.A_DATA_DIR, "stock_pool_filtered.json"),
    ]:
        if not os.path.exists(rel):
            missing.append(os.path.relpath(rel, _cfg.DATA_DIR))
    if missing:
        return False, "缺少数据文件: " + ", ".join(missing)
    return True, ""

_data_ok, _data_msg = _check_data_ready()
if not _data_ok:
    print(f"[错误] {_data_msg}")
    print("请确认已完整解压数据包，或联系分发者获取数据。")

APPS = {
    "A": {"port": 5000, "script": os.path.join(BASE_DIR, "a", "app.py"), "label": "A股引擎"},
    "US": {"port": 5001, "script": os.path.join(BASE_DIR, "us", "app.py"), "label": "美股引擎"},
}

procs = {}
proc_lock = threading.Lock()
last_heartbeat = time.time()
heartbeat_lock = threading.Lock()
HEARTBEAT_TIMEOUT = 12
monitor_event = threading.Event()  # set时停止monitor
monitor_thread = None
monitor_lock = threading.Lock()

# 前端心跳 — 页面关闭后自动停止服务器
_frontend_last_seen = time.time()
_frontend_lock = threading.Lock()
FRONTEND_TIMEOUT = 600  # 前端每3秒ping一次，600秒(10分钟)无响应视为页面已关闭

def _frontend_monitor():
    while True:
        time.sleep(30)
        with _frontend_lock:
            elapsed = time.time() - _frontend_last_seen
        if elapsed > FRONTEND_TIMEOUT:
            print("\n[自动关闭] 前端页面已关闭超过10分钟，正在停止服务...")
            print("如需继续使用，请重新打开浏览器访问 http://127.0.0.1:5002")
            stop_app("A")
            stop_app("US")
            time.sleep(1)  # 给用户1秒看到提示
            os._exit(0)

# 封装态（SONETTO_NO_BROWSER=1）由 Sonetto 主进程的 before-quit 接管 graceful stop，
# launcher 不需要自杀逻辑——Sonetto 切到"报告管理"Tab 时引擎页面 webContents 卸载，
# 心跳停止，10 分钟后 launcher 自杀会导致切回 engine 时 loadURL 失败黑屏。
if not os.environ.get("SONETTO_NO_BROWSER"):
    _frontend_monitor_thread = threading.Thread(target=_frontend_monitor, daemon=True)
    _frontend_monitor_thread.start()

def _heartbeat_monitor():
    while not monitor_event.wait(timeout=5):
        with heartbeat_lock:
            elapsed = time.time() - last_heartbeat
        if elapsed > HEARTBEAT_TIMEOUT:
            stop_app("A")
            stop_app("US")
            os._exit(0)

def _ensure_monitor():
    global monitor_thread
    with monitor_lock:
        if monitor_thread is None or not monitor_thread.is_alive():
            monitor_event.clear()
            with heartbeat_lock:
                global last_heartbeat
                last_heartbeat = time.time()
            monitor_thread = threading.Thread(target=_heartbeat_monitor, daemon=True)
            monitor_thread.start()

def _stop_monitor_if_idle():
    with proc_lock:
        any_running = any(p is not None and p.poll() is None for p in procs.values())
    if not any_running:
        monitor_event.set()

def start_app(market):
    info = APPS[market]
    with proc_lock:
        if market in procs and procs[market].poll() is None:
            return "already_running"
        env = os.environ.copy()
        env["LAUNCHER_MODE"] = "1"
        p = subprocess.Popen(
            [sys.executable, info["script"]],
            cwd=BASE_DIR,
            env=env,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0,
        )
        procs[market] = p
    _ensure_monitor()
    return "started"

def stop_app(market):
    with proc_lock:
        p = procs.pop(market, None)
        if p is None or p.poll() is not None:
            return "not_running"
        try:
            if sys.platform == "win32":
                p.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                p.terminate()
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
        except Exception:
            p.kill()
    _stop_monitor_if_idle()
    return "stopped"

def app_status():
    result = {"readonly": _cfg.READONLY}
    for mkt, info in APPS.items():
        p = procs.get(mkt)
        running = p is not None and p.poll() is None
        result[mkt] = {"port": info["port"], "label": info["label"], "running": running}
    return result

def _proxy_request(market, subpath, method='GET', data=None, query_string=b''):
    """代理请求到指定的市场应用"""
    info = APPS.get(market)
    if not info:
        return jsonify({"error": "unknown market"}), 400
    p = procs.get(market)
    if p is None or p.poll() is not None:
        return jsonify({"error": f"{info['label']} 未运行"}), 503
    url = f"http://127.0.0.1:{info['port']}/{subpath}"
    if query_string:
        url += '?' + query_string.decode('utf-8')
    req = urllib.request.Request(url, method=method, data=data)
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        resp = urllib.request.urlopen(req, timeout=120)
        return Response(resp.read(), status=resp.status, content_type=resp.headers.get("Content-Type", "application/json"))
    except urllib.error.HTTPError as e:
        return Response(e.read(), status=e.code, content_type="application/json")
    except urllib.error.URLError:
        return jsonify({"error": f"{info['label']} 连接失败"}), 502

# ========== 数据管理 (爬虫控制) ==========
DATA_SCRIPTS = {
    "A": os.path.join(BASE_DIR, "a", "build_universe.py"),
    "US": os.path.join(BASE_DIR, "us", "build_universe.py"),
}
UPDATE_SCRIPTS = {
    "A": os.path.join(BASE_DIR, "a", "update.py"),
    "US": os.path.join(BASE_DIR, "us", "update.py"),
}
_crawl_proc = None
_crawl_start_time = 0
_crawl_lock = threading.Lock()
_crawl_timeout_thread = None
CRAWL_LOG = os.path.join(BASE_DIR, "crawl_output.log")
CRAWL_MAX_RUNTIME = 7200  # 2小时超时

def _get_data_status(market="A"):
    """读取本地数据状态：切片数量、日期区间"""
    if market == "A":
        manifest_path = os.path.join(_cfg.QUANT_DATA, "slice_manifest.json")
        slices_dir = os.path.join(_cfg.QUANT_DATA, "slices")
    else:
        manifest_path = os.path.join(_cfg.QUANT_DATA, "us", "slice_manifest.json")
        slices_dir = os.path.join(_cfg.QUANT_DATA, "us", "slices")
    result = {"has_data": False, "stock_count": 0, "earliest_date": None, "latest_date": None}

    if not os.path.isdir(slices_dir):
        return result

    if os.path.exists(manifest_path):
        try:
            with open(manifest_path, encoding="utf-8") as f:
                manifest = json.load(f)
            if manifest:
                # 过滤掉_meta等非股票数据字段
                stock_data = {k: v for k, v in manifest.items() if k != "_meta" and isinstance(v, dict) and "earliest_date" in v}
                if stock_data:
                    vals = list(stock_data.values())
                    result["has_data"] = True
                    result["stock_count"] = len(stock_data)
                    result["earliest_date"] = min(v["earliest_date"] for v in vals)
                    result["latest_date"] = max(v["latest_date"] for v in vals)
                    return result
        except Exception:
            pass
    return result

def _get_crawl_status():
    with _crawl_lock:
        if _crawl_proc and _crawl_proc.poll() is None:
            return "running"
    return "idle"

def _read_crawl_log():
    if not os.path.exists(CRAWL_LOG):
        return ""
    with open(CRAWL_LOG, "r", encoding="utf-8", errors="replace") as f:
        return f.read()

def _start_crawl(args, header, script_path=None):
    """启动后台爬虫子进程"""
    global _crawl_proc, _crawl_start_time, _crawl_timeout_thread
    _crawl_start_time = time.time()
    script = script_path or DATA_SCRIPT
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    with open(CRAWL_LOG, "w", encoding="utf-8") as f:
        f.write(header + "\n")
    # DLQ不再自动删除，由自动过期机制处理（7天）
    proc = subprocess.Popen(
        [sys.executable, script] + args,
        cwd=BASE_DIR,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
        text=True,        # 文本模式 + 通用换行符（处理 tqdm 的 \r）
        bufsize=1,        # 行缓冲，实时输出
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0,
    )
    with _crawl_lock:
        _crawl_proc = proc

    def _reader():
        # text=True 模式用系统 locale 编码 (Windows 中文 = gbk)，输出转存为 UTF-8
        with open(CRAWL_LOG, "a", encoding="utf-8") as log_f:
            for line in proc.stdout:
                log_f.write(line)
                log_f.flush()
    threading.Thread(target=_reader, daemon=True).start()

    # 启动超时监控线程
    def _timeout_monitor():
        while True:
            time.sleep(60)  # 每分钟检查一次
            with _crawl_lock:
                if _crawl_proc is None or _crawl_proc.poll() is not None:
                    break  # 进程已结束
                elapsed = time.time() - _crawl_start_time
                if elapsed > CRAWL_MAX_RUNTIME:
                    print(f"\n[超时保护] 爬虫运行超过{CRAWL_MAX_RUNTIME/3600:.1f}小时，强制终止")
                    try:
                        if sys.platform == "win32":
                            _crawl_proc.send_signal(signal.CTRL_BREAK_EVENT)
                        else:
                            _crawl_proc.terminate()
                        _crawl_proc.wait(timeout=5)
                    except:
                        _crawl_proc.kill()

                    with open(CRAWL_LOG, "a", encoding="utf-8") as f:
                        f.write(f"\n⏱️ 超时终止：运行时间超过{CRAWL_MAX_RUNTIME/3600:.1f}小时\n")
                    break

    _crawl_timeout_thread = threading.Thread(target=_timeout_monitor, daemon=True)
    _crawl_timeout_thread.start()


def _parse_crawl_progress():
    """解析爬虫日志为结构化进度数据"""
    crawl_running = _get_crawl_status() == "running"
    if not os.path.exists(CRAWL_LOG):
        if crawl_running:
            return {"phase": "starting", "phase_label": "正在启动...", "progress_pct": 0,
                    "current": 0, "total": 0, "errors": [], "warnings": 0}
        return {"phase": "idle", "phase_label": "空闲", "progress_pct": 0,
                "current": 0, "total": 0, "errors": [], "warnings": 0}
    raw = _read_crawl_log()
    lines = raw.split("\n")
    result = {"phase": "idle", "phase_label": "空闲", "progress_pct": 0,
              "current": 0, "total": 0, "errors": [], "warnings": 0}
    # 如果进程正在运行但尚未匹配到任何阶段阶段，标记为 "starting"
    if crawl_running:
        result["phase"] = "starting"
        result["phase_label"] = "正在启动..."
    phase_map = {
        "正在启动": ("starting", "正在启动..."),
        "正在拉取全市场基础快照": ("snapshot", "正在拉取股票快照..."),
        "正在校验本地切片": ("validating", "正在校验已有切片..."),
        "向后扩展模式": ("extending", "正在向后扩展数据..."),
        "日前更新模式": ("updating", "正在更新缺口数据..."),
        "正在从 universe 切片提取增量数据": ("updating", "正在从切片提取增量..."),
        "切片未覆盖": ("updating", "正在从网络拉取缺失数据..."),
        "从 akshare 拉取": ("updating", "正在从网络拉取缺失数据..."),
        "正在合并所有数据切片": ("merging", "正在合并数据 (DuckDB)..."),
        # New update.py / multi-source update keywords
        "快照更新切片": ("updating", "正在多数据源快照更新..."),
        "尝试 akshare": ("updating", "正在获取行情快照..."),
        "尝试 efinance": ("updating", "正在获取行情快照..."),
        "尝试 baostock": ("updating", "正在逐股查询数据..."),
        "baostock: 查询": ("updating", "正在逐股查询数据..."),
        "快照写入": ("updating", "正在写入切片数据..."),
        "合并切片到 Universe": ("merging", "正在合并数据 (DuckDB)..."),
        "Universe 已更新": ("merging", "正在合并数据..."),
        "从切片重建宽表": ("merging", "正在重建宽表..."),
        "宽表已保存": ("done", "宽表已重建"),
        "增量更新完成": ("done", "增量更新完成"),
        "宽表已更新": ("done", "宽表已更新"),
        "Universe 已保存至": ("done", "合并完成"),
        "Update complete": ("done", "更新完成"),
        "Rebuilding wide table": ("merging", "正在重建宽表..."),
        "Batch downloading": ("updating", "正在批量下载美股数据..."),
        "已手动停止": ("stopped", "已手动停止"),
        "⏱️ 超时终止": ("timeout", "运行超时"),
        "目标范围已全部覆盖": ("done", "全部覆盖完成"),
        "所有股票已覆盖目标日期": ("done", "全部覆盖完成"),
        "所有股票已是最新": ("done", "已是最新"),
        "所有切片已就绪": ("done", "数据已就绪"),
        "数据已是最新": ("done", "数据已是最新"),
        "❌ 错误：所有数据源均失败": ("failed", "数据源全部失败"),
    }
    # 只匹配带 desc 前缀的 tqdm（来自 _crawl_batch），忽略 akshare 内部噪声
    crawl_tqdm_re = re.compile(r'(?:Extending|Updating|Fetching):\s*\d+%\|.*?\|\s*(\d+)/(\d+)\s')
    # 退路：匹配任何 tqdm 但只取 total >= 500 的（真实全市场爬取）
    any_tqdm_re = re.compile(r'(\d+)%\|.*?\|\s*(\d+)/(\d+)\s')
    # update.py 进度格式: "  进度: X/Y (成功 F, 失败 G)"
    update_progress_re = re.compile(r'进度:\s*(\d+)/(\d+)')
    # baostock 逐股查询进度: "    500/5455"
    baostock_progress_re = re.compile(r'^\s*(\d+)/(\d+)\s*$')
    error_re = re.compile(r'\bERROR\b|\bCRITICAL\b', re.I)
    warn_re = re.compile(r'\bWARNING\b', re.I)
    last_pct, last_cur, last_tot = None, None, None
    errors, warnings, total_from_log = [], 0, 0

    for line in lines:
        for kw, (pid, pl) in phase_map.items():
            if kw in line:
                result["phase"] = pid
                result["phase_label"] = pl

        # 优先匹配带 desc 前缀的爬虫 tqdm
        m = crawl_tqdm_re.search(line)
        if m:
            last_cur, last_tot = int(m.group(1)), int(m.group(2))
            # 从下行或之前的 any_tqdm 拿百分比；没有就推算
            last_pct = last_pct  # keep previous
        else:
            # 退路：匹配无前缀 tqdm 但只接受 total >= 500（排除 akshare 内部 58 条那种噪声）
            m2 = any_tqdm_re.search(line)
            if m2:
                pct, cur, tot = int(m2.group(1)), int(m2.group(2)), int(m2.group(3))
                if tot >= 500:
                    last_pct, last_cur, last_tot = pct, cur, tot

        # 匹配 baostock 进度: "    500/5455"
        m3 = baostock_progress_re.search(line.strip())
        if m3:
            cur, tot = int(m3.group(1)), int(m3.group(2))
            if tot >= 500:
                last_cur, last_tot = cur, tot
                last_pct = min(100, round(cur / tot * 100))
        # 匹配 update.py 进度: "  进度: X/Y"
        m4 = update_progress_re.search(line)
        if m4:
            cur, tot = int(m4.group(1)), int(m4.group(2))
            last_cur, last_tot = cur, tot
            last_pct = min(100, round(cur / tot * 100))

        for pat in [r'共计\s*(\d+)\s*只', r'需扩展\s*(\d+)', r'待抓取\s*(\d+)', r'总计\s*(\d+)\s*\|',
                    r'查询\s*(\d+)\s*只存量切片', r'获取\s*(\d+)\s*只']:
            sm = re.search(pat, line)
            if sm:
                total_from_log = int(sm.group(1))
        if error_re.search(line):
            errors.append(line.strip())
        if warn_re.search(line):
            warnings += 1

    if last_pct is not None:
        result.update(progress_pct=last_pct, current=last_cur, total=last_tot)
    elif last_cur is not None and last_tot is not None and last_tot > 0:
        result.update(progress_pct=min(100, round(last_cur / last_tot * 100)), current=last_cur, total=last_tot)
    # 如果 tqdm 没给 total，从日志消息补
    if total_from_log > 0 and result["total"] == 0:
        result["total"] = total_from_log
    # 如果 crawl 已停但 current=0，用实际股票数
    if result["current"] == 0 and result["total"] > 0 and result.get("phase") in ("stopped", "done"):
        actual = _get_data_status()
        if actual["has_data"]:
            result["current"] = actual["stock_count"]
            result["progress_pct"] = min(100, round(actual["stock_count"] / result["total"] * 100))
    result["errors"] = errors[-10:]
    result["warnings"] = warnings

    # ETA 计算
    elapsed = time.time() - _crawl_start_time if _crawl_start_time else 0
    result["elapsed_seconds"] = int(elapsed)
    cur = result["current"]
    tot = result["total"]
    if cur > 0 and tot > 0 and elapsed > 5 and result["phase"] not in ("done", "stopped", "failed", "idle"):
        eta_sec = int(elapsed / cur * (tot - cur))
        result["eta_seconds"] = eta_sec
    else:
        result["eta_seconds"] = 0

    # 如果进程已退出但阶段还是 starting/snapshot/validating，说明中途崩溃了
    if not crawl_running and result["phase"] in ("starting", "snapshot", "validating", "extending", "updating", "merging"):
        has_traceback = any("Traceback" in line or "Error" in line for line in lines)
        if has_traceback:
            result["phase"] = "failed"
            result["phase_label"] = "运行失败"
            result["progress_pct"] = 0
        elif result["phase"] == "starting":
            result["phase"] = "failed"
            result["phase_label"] = "启动失败"

    return result



app = Flask(__name__)

@app.route("/")
def index():
    return render_template('index.html')

@app.route("/api/ping")
def api_ping():
    with _frontend_lock:
        global _frontend_last_seen
        _frontend_last_seen = time.time()
    return jsonify({"pong": True})

@app.route("/api/status")
def api_status():
    with heartbeat_lock:
        global last_heartbeat
        last_heartbeat = time.time()
    return jsonify(app_status())

@app.route("/api/start/<market>", methods=["GET", "POST"])
def api_start(market):
    if market == "all":
        start_app("A")
        start_app("US")
    elif market in APPS:
        start_app(market)
    else:
        return jsonify({"error": "unknown market"}), 400
    return jsonify(app_status())

@app.route("/api/stop/<market>", methods=["GET", "POST"])
def api_stop(market):
    if market == "all":
        stop_app("A")
        stop_app("US")
    elif market in APPS:
        stop_app(market)
    else:
        return jsonify({"error": "unknown market"}), 400
    return jsonify(app_status())

@app.route("/api/proxy/<market>/<path:subpath>", methods=["GET", "POST"])
def api_proxy(market, subpath):
    data = request.get_data() if request.method == "POST" else None
    qs = request.query_string
    return _proxy_request(market, subpath, request.method, data, query_string=qs)

@app.route("/api/proxy/report/<market>/<filename>")
def proxy_report(market, filename):
    info = APPS.get(market)
    if not info:
        return "Not found", 404
    report_dir = os.path.join(os.path.dirname(info["script"]), "报告")
    fp = os.path.join(report_dir, filename)
    if not os.path.exists(fp):
        return "Not found", 404
    with open(fp, "rb") as f:
        return Response(f.read(), content_type="text/html")

@app.route("/api/data/status")
def api_data_status():
    data_a = _get_data_status("A")
    data_us = _get_data_status("US")
    data_a["crawl_status"] = _get_crawl_status()
    return jsonify({"A": data_a, "US": data_us})

@app.route("/api/data/progress")
def api_data_progress():
    return jsonify(_parse_crawl_progress())

@app.route("/api/data/extend", methods=["POST"])
def api_data_extend():
    global _crawl_proc
    if _cfg.READONLY:
        return jsonify({"error": "客户版数据为静态快照，不支持在线扩展"}), 403
    data = request.get_json() or {}
    extend_to = data.get("extend_to", "").strip()
    import re
    if not re.match(r"^\d{8}$", extend_to):
        return jsonify({"error": "日期格式错误，请输入 YYYYMMDD"}), 400
    with _crawl_lock:
        if _crawl_proc and _crawl_proc.poll() is None:
            return jsonify({"error": "已有爬虫在运行"}), 409
    market = data.get("market", "A")
    if market not in DATA_SCRIPTS:
        return jsonify({"error": f"不支持的市场: {market}"}), 400
    script = DATA_SCRIPTS[market]
    _start_crawl(["--extend-to", extend_to], f"启动 {market} 向后扩展 → {extend_to}", script_path=script)
    return jsonify({"status": "started", "message": f"已开始 {market} 向后扩展到 {extend_to}"})

@app.route("/api/data/update", methods=["POST"])
def api_data_update():
    if _cfg.READONLY:
        return jsonify({"error": "客户版数据为静态快照，不支持全市场更新"}), 403
    market = request.args.get("market", "A")
    with _crawl_lock:
        if _crawl_proc and _crawl_proc.poll() is None:
            return jsonify({"error": "已有爬虫在运行"}), 409
    # DLQ不再自动删除，由自动过期机制处理（7天）
    if market not in UPDATE_SCRIPTS:
        return jsonify({"error": f"不支持的市场: {market}"}), 400
    script = UPDATE_SCRIPTS[market]
    _start_crawl([], f"启动 {market} 增量更新", script_path=script)
    return jsonify({"status": "started", "message": f"已开始更新 {market} 缺口数据"})

@app.route("/api/data/log")
def api_data_log():
    return jsonify({"log": _read_crawl_log(), "crawl_status": _get_crawl_status()})

@app.route("/api/proxy/report/<market>/list")
def proxy_report_list(market):
    """返回指定市场的报告文件列表"""
    info = APPS.get(market)
    if not info:
        return jsonify({"error": "unknown market"}), 400
    report_dir = os.path.join(os.path.dirname(info["script"]), "报告")
    if not os.path.isdir(report_dir):
        return jsonify([])
    files = []
    for fn in os.listdir(report_dir):
        fp = os.path.join(report_dir, fn)
        if os.path.isfile(fp) and fn.endswith(".html"):
            stat = os.stat(fp)
            files.append({
                "file_name": fn,
                "size": stat.st_size,
                "mtime": stat.st_mtime,
                "market": market,
            })
    files.sort(key=lambda x: x["mtime"], reverse=True)
    return jsonify(files)

@app.route("/static/<path:filename>")
def serve_static(filename):
    return send_from_directory(os.path.join(BASE_DIR, "static"), filename)

@app.route("/api/data/stop", methods=["POST"])
def api_data_stop():
    global _crawl_proc
    with _crawl_lock:
        if _crawl_proc is None or _crawl_proc.poll() is not None:
            return jsonify({"error": "没有运行中的爬虫"}), 400
        try:
            if sys.platform == "win32":
                _crawl_proc.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                _crawl_proc.terminate()
            try:
                _crawl_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                _crawl_proc.kill()
        except Exception:
            _crawl_proc.kill()
        _crawl_proc = None
    with open(CRAWL_LOG, "a", encoding="utf-8") as f:
        f.write("\n--- 已手动停止 ---\n")
    return jsonify({"status": "stopped"})

# ========== 通达信库更新 ==========
TDX_UPDATE_SCRIPT = os.path.join(BASE_DIR, "scripts", "tdx_update.py")
_tdx_lock = threading.Lock()
_tdx_state = {"running": False, "exit_code": None, "started_at": None, "tail": []}
_TDX_TAIL_MAX = 200

def _run_tdx_update():
    """后台线程：跑 scripts/tdx_update.py，捕获输出尾部与退出码。锁在 finally 释放。"""
    global _tdx_state
    try:
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"  # 子进程按 UTF-8 输出中文，避免 GBK 控制台编码下的乱码/解码异常
        proc = subprocess.Popen(
            [sys.executable, TDX_UPDATE_SCRIPT],
            cwd=BASE_DIR,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0,
        )
        for raw_line in proc.stdout:
            line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
            with _tdx_lock:
                _tdx_state["tail"].append(line)
                if len(_tdx_state["tail"]) > _TDX_TAIL_MAX:
                    _tdx_state["tail"] = _tdx_state["tail"][-_TDX_TAIL_MAX:]
        proc.wait()
        with _tdx_lock:
            _tdx_state["exit_code"] = proc.returncode
    except Exception as e:
        with _tdx_lock:
            _tdx_state["tail"].append(f"[launcher] 启动异常：{e}")
            _tdx_state["exit_code"] = -1
    finally:
        with _tdx_lock:
            _tdx_state["running"] = False

@app.route("/api/tdx/update", methods=["POST"])
def api_tdx_update():
    if not os.path.exists(TDX_UPDATE_SCRIPT):
        return jsonify({"status": "error", "message": "更新脚本不存在：scripts/tdx_update.py 尚未就绪"}), 404
    with _tdx_lock:
        if _tdx_state["running"]:
            return jsonify({"status": "error", "message": "通达信库更新任务进行中，请等待完成后再试"}), 409
        _tdx_state["running"] = True
        _tdx_state["exit_code"] = None
        _tdx_state["started_at"] = time.time()
        _tdx_state["tail"] = []
    threading.Thread(target=_run_tdx_update, daemon=True).start()
    return jsonify({"status": "started", "message": "通达信库更新已启动", "estimated_time": "5-20分钟"})

@app.route("/api/tdx/update/status")
def api_tdx_update_status():
    with _tdx_lock:
        return jsonify({
            "running": _tdx_state["running"],
            "exit_code": _tdx_state["exit_code"],
            "started_at": _tdx_state["started_at"],
            "tail": list(_tdx_state["tail"][-50:]),
        })


# ========== 日内数据匹配 ==========
SEMI_DAILY_DIR = os.path.join(BASE_DIR, "semi_daily_data")

@app.route("/api/semi_daily/run", methods=["POST"])
def api_semi_daily_run():
    """日内数据形态匹配接口"""
    try:
        # 检查是否有上传的文件
        if 'file' not in request.files:
            return jsonify({"error": "请上传 XLS 文件"}), 400

        file = request.files['file']
        if file.filename == '':
            return jsonify({"error": "未选择文件"}), 400

        # 验证文件类型
        if not file.filename.lower().endswith(('.xls', '.xlsx')):
            return jsonify({"error": "仅支持 XLS/XLSX 格式"}), 400

        # 保存文件到 semi_daily_data 目录
        os.makedirs(SEMI_DAILY_DIR, exist_ok=True)
        xls_path = os.path.join(SEMI_DAILY_DIR, file.filename)
        file.save(xls_path)

        # 获取表单参数
        target_code = request.form.get('code', '').strip()
        target_name = request.form.get('name', '').strip()
        min_len = int(request.form.get('min_len', 9))
        max_len = int(request.form.get('max_len', 12))
        use_volume = request.form.get('use_volume') == 'true'
        use_ma = request.form.get('use_ma') == 'true'
        market = request.form.get('market', 'A').strip().upper()
        frequency = request.form.get('frequency', 'D').strip().upper()

        if market not in ('A', 'US'):
            return jsonify({"error": f"market 参数必须为 A 或 US (收到: {market})"}), 400
        if frequency not in ('D', 'W'):
            frequency = 'D'

        if not target_code:
            return jsonify({"error": "请提供股票代码"}), 400

        # 参数验证
        if min_len < 2 or max_len > 150 or min_len > max_len:
            return jsonify({"error": "形态长度必须在 2-150 之间，且 min_len <= max_len"}), 400

        # 调用匹配模块
        from a.semi_daily_match import run_semi_daily_match
        result = run_semi_daily_match(
            xls_path=xls_path,
            target_code=target_code,
            target_name=target_name,
            length_range=(min_len, max_len),
            use_volume=use_volume,
            use_ma=use_ma,
            market=market,
            frequency=frequency,
        )

        if result["status"] == "ok":
            response = {
                "status": "ok",
                "message": result.get("message", ""),
                "match_count": result.get("match_count", 0),
            }
            if result.get("report_path"):
                # 生成相对路径用于前端访问（按 market 分流）
                report_name = os.path.basename(result["report_path"])
                segment = "us" if market == "US" else "a"
                response["report_url"] = f"/reports/{segment}/{report_name}"
            return jsonify(response)
        else:
            return jsonify({"error": result.get("message", "匹配失败")}), 500

    except Exception as e:
        return jsonify({"error": f"匹配异常：{str(e)}"}), 500


@app.route("/reports/a/<filename>")
def serve_semi_daily_report(filename):
    """A 股日内匹配报告"""
    report_dir = os.path.join(BASE_DIR, "a", "报告")
    return send_from_directory(report_dir, filename)


@app.route("/reports/us/<filename>")
def serve_semi_daily_report_us(filename):
    """美股日内匹配报告"""
    report_dir = os.path.join(BASE_DIR, "us", "报告")
    return send_from_directory(report_dir, filename)

if __name__ == "__main__":
    # 客户模式（SONETTO_READONLY=1）不启动 scheduler（全市场 17:00/09:00 定时更新）
    if not _cfg.READONLY:
        from scheduler import start_scheduler
        threading.Thread(target=start_scheduler, daemon=True).start()
    # 封装态由 Sonetto 加载 BrowserWindow；dev 态自动开浏览器
    if not os.environ.get("SONETTO_NO_BROWSER"):
        threading.Timer(1.5, lambda: webbrowser.open("http://127.0.0.1:5002")).start()
    app.run(host="127.0.0.1", port=5002, debug=False, threaded=True)
