import os, sys, json, signal, threading, time, webbrowser, subprocess, urllib.request, urllib.error, re, ast, datetime

# UTF-8 兼容：嵌入式 Python 在中文路径 / 中文文件名下避免 GBK 报错
os.environ.setdefault("PYTHONUTF8", "1")

from flask import Flask, render_template, jsonify, request, Response, send_from_directory

# ── 路径常量与凭证加载（封装态：SONETTO_* 环境变量驱动；dev 态：回落项目根）──
import config as _cfg

BASE_DIR = _cfg.ROOT
from sonetto import update_state as _ustate

# ── 数据完整性检查 ──
def _check_data_ready():
    """启动前检查关键数据文件是否存在"""
    # 打包版本：检查标记文件
    if os.path.exists(os.path.join(_cfg.DATA_DIR, "data_ready.tag")):
        return True, ""
    # 开发版本：检查关键数据文件
    missing = []
    for rel in [
        os.path.join(_cfg.A_DATA_DIR, "A_Share_Daily_Close_Wide.parquet"),
        os.path.join(_cfg.US_DATA_DIR, "US_Daily_Close_Wide.parquet"),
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

# 看门狗自动退出逻辑已移除（2026-07）：曾经的前端 10 分钟无心跳自杀 +
# /api/status 12 秒无心跳自杀，会在长耗时任务（如通达信库全量更新，可能
# 超过 10 分钟且未必持续轮询 /api/status）运行期间把 launcher 误杀，
# 导致子进程更新中断。现在 launcher 只在 Ctrl+C 或关闭控制台窗口时退出。
# /api/status 端点保留（前端轮询引擎状态用）；/api/ping 心跳已无用，2026-09 连同前端轮询一起删除。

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
    return "stopped"

def app_status():
    result = {"readonly": _cfg.READONLY, "tdx_only": _cfg.TDX_ONLY}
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
        # 形态匹配可能超过 2 分钟（美股 30~40 根 + 均线偏离率实测 116s），单独放宽
        resp = urllib.request.urlopen(req, timeout=300 if subpath == "api/run" else 120)
        return Response(resp.read(), status=resp.status, content_type=resp.headers.get("Content-Type", "application/json"))
    except urllib.error.HTTPError as e:
        return Response(e.read(), status=e.code, content_type="application/json")
    except urllib.error.URLError:
        return jsonify({"error": f"{info['label']} 连接失败"}), 502

# ========== 数据管理 (爬虫控制) ==========
UPDATE_SCRIPTS = {
    "A": os.path.join(BASE_DIR, "a", "update.py"),
    "US": os.path.join(BASE_DIR, "us", "update.py"),
    "ETF": os.path.join(BASE_DIR, "a", "etf_update.py"),
}
# market -> update_state job 名（约定见 update_state.py / docs/运行护栏.md）
UPDATE_JOB_NAMES = {"A": "a_catchup", "US": "us_daily", "ETF": "a_etf"}
_crawl_proc = None
_crawl_start_time = 0
_crawl_lock = threading.Lock()
_crawl_timeout_thread = None
_crawl_job = None  # 当前/上一次 _crawl_proc 对应的 update_state job 名（None=无 checkpoint，纯正则）
LOG_DIR = _cfg.LOG_DIR
os.makedirs(LOG_DIR, exist_ok=True)
CRAWL_LOG = os.path.join(LOG_DIR, "crawl_output.log")
CRAWL_LOG_PREV = os.path.join(LOG_DIR, "crawl_output.prev.log")
CRAWL_MAX_RUNTIME = 7200  # 2小时超时

def _get_data_status(market="A"):
    """读取本地数据状态：切片数量、日期区间"""
    if market == "A":
        manifest_path = os.path.join(_cfg.QUANT_DATA, "slice_manifest.json")
        slices_dir = os.path.join(_cfg.QUANT_DATA, "slices")
    elif market == "ETF":
        manifest_path = os.path.join(_cfg.QUANT_DATA, "etf_slice_manifest.json")
        slices_dir = os.path.join(_cfg.QUANT_DATA, "etf_slices")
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
                    # 用中位数反映"库主体"最新日期，避免被少数匹配补缺票（尾部已到昨天）拉高显示；
                    # latest_date 为 YYYYMMDD 定宽字符串，字典序即时间序
                    lds = sorted(v["latest_date"] for v in vals)
                    result["latest_date"] = lds[len(lds) // 2]
                    return result
        except Exception:
            pass
    return result

_tdx_status_cache = {"mtime": None, "result": None}

def _get_tdx_status():
    """通达信库状态：切片数量 + 宽表日期区间（按宽表 mtime 缓存，冷读 ~1s）"""
    result = {"has_data": False, "stock_count": 0, "earliest_date": None, "latest_date": None}
    slices_dir = os.path.join(_cfg.DATA_DIR, "tdx_db", "quant_data", "slices")
    wide_path = os.path.join(_cfg.DATA_DIR, "tdx_db", "a", "A_Share_Daily_Close_Wide.parquet")
    if not os.path.isdir(slices_dir) or not os.path.exists(wide_path):
        return result
    try:
        mtime = os.path.getmtime(wide_path)
        if _tdx_status_cache["mtime"] == mtime and _tdx_status_cache["result"]:
            return dict(_tdx_status_cache["result"])
        import pandas as pd
        idx = pd.to_datetime(pd.read_parquet(wide_path, columns=[]).index)
        result["has_data"] = True
        result["stock_count"] = sum(1 for f in os.listdir(slices_dir) if f.endswith(".parquet"))
        result["earliest_date"] = idx.min().strftime("%Y%m%d")
        result["latest_date"] = idx.max().strftime("%Y%m%d")
        _tdx_status_cache["mtime"] = mtime
        _tdx_status_cache["result"] = dict(result)
    except Exception:
        pass
    return result

def _get_crawl_status():
    with _crawl_lock:
        if _crawl_proc and _crawl_proc.poll() is None:
            return "running"
    return "idle"

def _read_crawl_log(path=None):
    path = path or CRAWL_LOG
    if not os.path.exists(path):
        return ""
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return f.read()

def _start_crawl(args, header, script_path, job=None):
    """启动后台爬虫子进程"""
    global _crawl_proc, _crawl_start_time, _crawl_timeout_thread, _crawl_job
    _crawl_job = job
    _crawl_start_time = time.time()
    script = script_path
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    # 轮转日志：覆盖前先把上一次记录转存，供前端"查看上次日志"
    try:
        if os.path.exists(CRAWL_LOG):
            if os.path.exists(CRAWL_LOG_PREV):
                os.remove(CRAWL_LOG_PREV)
            os.replace(CRAWL_LOG, CRAWL_LOG_PREV)
    except Exception:
        pass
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


def _job_process_alive(job):
    """job 对应的进程当前是否仍在本 launcher 进程内存中被追踪为"运行中"。"""
    if job == "tdx_update":
        return _tdx_state.get("running", False)
    with _crawl_lock:
        return _crawl_job == job and _crawl_proc is not None and _crawl_proc.poll() is None


_WARN_RE = re.compile(r'\bWARNING\b', re.I)


def _count_log_warnings(job, prev=False):
    """从 job 对应的运行日志里数 WARNING 行数，供 state 路径补 warnings 计数。

    state 文件本身不记录"警告"（只有 done/skip/fail 计数与 failed 明细），
    但子进程 stdout 始终会被 _start_crawl 转存到 CRAWL_LOG（与旧的正则路径读的是
    同一份日志），所以走 state 路径时仍可以从这份日志里数 WARNING 行——语义与
    legacy 路径完全一致，不是另造一个指标。

    只有已知会写 CRAWL_LOG 的 job（UPDATE_JOB_NAMES 的值，即经 _start_crawl 启动
    的 job）才有对应日志；其余 job（如尚未接入 update_state 的 tdx_update，日志在
    TDX_UPDATE_LOG）返回 0，不瞎猜日志路径。"""
    if job not in UPDATE_JOB_NAMES.values():
        return 0
    path = CRAWL_LOG_PREV if prev else CRAWL_LOG
    if not os.path.exists(path):
        return 0
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
    except Exception:
        return 0
    return len(_WARN_RE.findall(content))


def _progress_from_state(job, prev=False):
    """优先读 update_state 的结构化进度；读不到 / 损坏 / 解析异常一律返回 None，
    调用方据此回落到旧的日志正则解析（`_parse_crawl_progress_legacy`）。绝不抛异常。

    prev=True 读取 <job>.prev.json（上一次被新一轮运行覆盖前的终态，见 update_state.py
    UpdateState.__init__ 的转存逻辑），用于前端"查看上次更新结果"——即使新一轮已经开始
    覆盖了当前 state 文件，仍能看到上一次真正跑完/失败时的快照。"""
    try:
        state = _ustate.read_state(job, prev=prev)
    except Exception:
        state = None
    if not state:
        return None
    try:
        status = state.get("status", "running")
        # prev 快照是已被取代的历史记录，不应参照"当前"进程是否存活来判定中断——
        # 那只对当前 state 文件有意义；prev 快照本身 status=="running" 就已经说明
        # 那一轮没有走到 finish()，直接判定为中断即可
        proc_alive = False if prev else _job_process_alive(job)
        interrupted = status == "running" and not proc_alive
        current = int(state.get("current", 0) or 0)
        total = int(state.get("total", 0) or 0)
        counts = state.get("counts", {}) or {}
        pct = min(100, round(current / total * 100)) if total else 0

        if interrupted:
            phase, phase_label = "interrupted", "上次更新异常中断（进程已退出，未正常收尾，可重新发起）"
        elif status == "done":
            phase, phase_label = "done", (state.get("message") or "更新完成")
        elif status == "failed":
            phase, phase_label = "failed", (state.get("message") or "更新失败")
        else:
            phase, phase_label = "updating", (state.get("phase") or "正在更新...")

        elapsed = 0
        try:
            started_at = state.get("started_at")
            updated_at = state.get("updated_at")
            if started_at:
                t0 = datetime.datetime.fromisoformat(started_at)
                t1 = datetime.datetime.fromisoformat(updated_at) if updated_at else datetime.datetime.now()
                elapsed = max(0, int((t1 - t0).total_seconds()))
        except Exception:
            elapsed = 0

        failed_list = state.get("failed") or []
        errors = [f"{it.get('code','?')}: {it.get('reason','')}" for it in failed_list[-10:]]

        return {
            "phase": phase, "phase_label": phase_label, "progress_pct": pct,
            "current": current, "total": total,
            "errors": errors, "warnings": _count_log_warnings(job, prev=prev),
            "counts": counts,
            "eta_seconds": int(state.get("eta_sec", 0) or 0),
            "elapsed_seconds": elapsed,
            "job": job, "source": "state_prev" if prev else "state", "interrupted": interrupted,
        }
    except Exception:
        return None


def _parse_crawl_progress(prev=False):
    """优先用 update_state（结构化 checkpoint）读取当前/上一次 crawl job 的进度；
    job 未知或状态文件不存在/损坏时，回落到旧的日志正则解析（`_parse_crawl_progress_legacy`，
    仅在 prev=False 时可用——正则路径没有独立的"上一次"概念）。
    未接入 checkpoint 的路径（job 为 None）永远走正则。"""
    job = _crawl_job
    if job:
        state_result = _progress_from_state(job, prev=prev)
        if state_result is not None:
            return state_result
    if prev:
        # job 未知，或该 job 从未产生过 state/prev 快照——没有可展示的"上一次"
        return {"phase": "idle", "phase_label": "无上一次记录", "progress_pct": 0,
                "current": 0, "total": 0, "errors": [], "warnings": 0,
                "eta_seconds": 0, "elapsed_seconds": 0}
    return _parse_crawl_progress_legacy()


def _parse_crawl_progress_legacy():
    """解析爬虫日志为结构化进度数据（正则兜底路径，字段契约与 _parse_crawl_progress 一致）"""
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
        "快照写入": ("updating", "正在写入切片数据..."),
        "从切片重建宽表": ("merging", "正在重建宽表..."),
        "宽表已保存": ("done", "宽表已重建"),
        "已手动停止": ("stopped", "已手动停止"),
        "⏱️ 超时终止": ("timeout", "运行超时"),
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



app = Flask(__name__, template_folder=os.path.join(_cfg.WEB_DIR, "templates"),
            static_folder=os.path.join(_cfg.WEB_DIR, "static"))

@app.route("/")
def index():
    return render_template('index.html', tdx_only=_cfg.TDX_ONLY)

@app.route("/api/status")
def api_status():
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

def _copy_file_to_clipboard(file_path):
    """将本地文件以文件对象（CF_HDROP）写入系统剪贴板，可直接 Ctrl+V 发送或粘贴。"""
    abs_path = os.path.normpath(os.path.abspath(file_path))
    if sys.platform != "win32":
        raise RuntimeError("当前系统暂不支持复制文件到剪贴板")
    import ctypes
    import struct
    kernel32 = ctypes.windll.kernel32
    user32 = ctypes.windll.user32
    kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.restype = ctypes.c_int
    kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
    kernel32.GlobalFree.restype = ctypes.c_void_p
    user32.OpenClipboard.argtypes = [ctypes.c_void_p]
    user32.OpenClipboard.restype = ctypes.c_int
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = ctypes.c_int
    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = ctypes.c_int

    # DROPFILES 头 (20 字节, fWide=1) + UTF-16LE 路径 + 双空字符结尾
    payload = struct.pack("<IiiII", 20, 0, 0, 0, 1) + abs_path.encode("utf-16-le") + b"\x00\x00\x00\x00"
    GMEM_MOVEABLE = 0x0002
    GMEM_ZEROINIT = 0x0040
    CF_HDROP = 15
    hglobal = kernel32.GlobalAlloc(GMEM_MOVEABLE | GMEM_ZEROINIT, len(payload))
    if not hglobal:
        raise RuntimeError("内存分配失败")
    ptr = kernel32.GlobalLock(hglobal)
    if not ptr:
        kernel32.GlobalFree(hglobal)
        raise RuntimeError("内存锁定失败")
    try:
        ctypes.memmove(ptr, payload, len(payload))
    finally:
        kernel32.GlobalUnlock(hglobal)
    if not user32.OpenClipboard(None):
        kernel32.GlobalFree(hglobal)
        raise RuntimeError("无法打开系统剪贴板，请稍后重试")
    try:
        user32.EmptyClipboard()
        if not user32.SetClipboardData(CF_HDROP, hglobal):
            kernel32.GlobalFree(hglobal)
            raise RuntimeError("写入剪贴板失败")
    finally:
        user32.CloseClipboard()


def _reveal_file_in_folder(file_path):
    """在系统文件管理器中打开报告所在目录并选中该文件。"""
    abs_path = os.path.normpath(os.path.abspath(file_path))
    if sys.platform == "win32":
        subprocess.Popen(["explorer", f"/select,{abs_path}"])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", abs_path])
    else:
        subprocess.Popen(["xdg-open", os.path.dirname(abs_path)])


@app.route("/api/proxy/report/<market>/<filename>")
def proxy_report(market, filename):
    info = APPS.get(market)
    if not info:
        return "Not found", 404
    fp = _cfg.find_report_path(market, filename)
    if fp is None:
        return "Not found", 404
    with open(fp, "rb") as f:
        return Response(f.read(), content_type="text/html")


@app.route("/api/report/copy", methods=["POST"])
def api_report_copy():
    """将指定报告文件复制到系统剪贴板（可直接 Ctrl+V 发送文件）。"""
    data = request.get_json(silent=True) or {}
    market = str(data.get("market", "")).strip().upper()
    filename = str(data.get("filename", "")).strip()
    if market not in APPS:
        return jsonify({"status": "error", "message": "未知市场"}), 400
    fp = _cfg.find_report_path(market, filename)
    if fp is None:
        return jsonify({"status": "error", "message": "报告文件不存在"}), 404
    try:
        _copy_file_to_clipboard(fp)
        return jsonify({"status": "ok", "message": "已复制报告文件，可直接 Ctrl+V 粘贴发送", "path": fp})
    except Exception as e:
        return jsonify({"status": "error", "message": f"复制失败：{str(e)}"}), 500


@app.route("/api/report/reveal", methods=["POST"])
def api_report_reveal():
    """在系统文件夹中打开并高亮选中指定报告文件。"""
    data = request.get_json(silent=True) or {}
    market = str(data.get("market", "")).strip().upper()
    filename = str(data.get("filename", "")).strip()
    if market not in APPS:
        return jsonify({"status": "error", "message": "未知市场"}), 400
    fp = _cfg.find_report_path(market, filename)
    if fp is None:
        return jsonify({"status": "error", "message": "报告文件不存在"}), 404
    try:
        _reveal_file_in_folder(fp)
        return jsonify({"status": "ok", "message": "已在文件夹中定位报告", "path": fp})
    except Exception as e:
        return jsonify({"status": "error", "message": f"打开文件夹失败：{str(e)}"}), 500

@app.route("/api/data/status")
def api_data_status():
    data_a = _get_data_status("A")
    data_us = _get_data_status("US")
    data_etf = _get_data_status("ETF")
    data_a["crawl_status"] = _get_crawl_status()
    return jsonify({"A": data_a, "US": data_us, "ETF": data_etf, "TDX": _get_tdx_status()})

@app.route("/api/data/progress")
def api_data_progress():
    prev = request.args.get("prev") == "1"
    return jsonify(_parse_crawl_progress(prev=prev))

@app.route("/api/data/update", methods=["POST"])
def api_data_update():
    market = request.args.get("market", "A")
    # 端用户版（TDX_ONLY）豁免：美股增量更新走 yfinance，与 Tushare 全市场链路无关，应保持可用。
    # A 股在 TDX_ONLY 下走通达信库；ETF（a/etf_update.py）以 Tushare 为主源（akshare 兜底，见
    # a/etf_fetchers.py fetch_range_multi），与 A 股同属必须封死的 Tushare 链路，不豁免。
    if _cfg.READONLY and not (_cfg.TDX_ONLY and market == "US"):
        return jsonify({"error": "客户版数据为静态快照，不支持全市场更新"}), 403
    with _crawl_lock:
        if _crawl_proc and _crawl_proc.poll() is None:
            return jsonify({"error": "已有爬虫在运行"}), 409
    # DLQ不再自动删除，由自动过期机制处理（7天）
    if market not in UPDATE_SCRIPTS:
        return jsonify({"error": f"不支持的市场: {market}"}), 400
    script = UPDATE_SCRIPTS[market]
    # A股缺口可能横跨多个交易日，plain daily 只抓当天填不了缺口 → 用 --catch-up 按日全市场快照补齐；
    # 美股 us/update.py、ETF a/etf_update.py 均无 --catch-up 参数，保持 plain 增量
    extra = ["--catch-up"] if market == "A" else []
    job = UPDATE_JOB_NAMES.get(market)
    _start_crawl(extra, f"启动 {market} 增量更新", script_path=script, job=job)
    return jsonify({"status": "started", "message": f"已开始更新 {market} 缺口数据"})

@app.route("/api/data/log")
def api_data_log():
    which = request.args.get("which", "current")
    path = CRAWL_LOG_PREV if which == "prev" else CRAWL_LOG
    return jsonify({"log": _read_crawl_log(path), "crawl_status": _get_crawl_status()})

@app.route("/api/proxy/report/<market>/list")
def proxy_report_list(market):
    """返回指定市场的报告文件列表"""
    info = APPS.get(market)
    if not info:
        return jsonify({"error": "unknown market"}), 400
    files, seen = [], set()
    for report_dir in _cfg.report_directories(market):
        if not os.path.isdir(report_dir):
            continue
        for fn in os.listdir(report_dir):
            fp = os.path.join(report_dir, fn)
            if fn not in seen and os.path.isfile(fp) and fn.endswith(".html"):
                stat = os.stat(fp)
                files.append({"file_name": fn, "size": stat.st_size, "mtime": stat.st_mtime, "market": market})
                seen.add(fn)
    files.sort(key=lambda x: x["mtime"], reverse=True)
    return jsonify(files)

@app.route("/static/<path:filename>")
def serve_static(filename):
    return send_from_directory(os.path.join(_cfg.WEB_DIR, "static"), filename)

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
TDX_UPDATE_SCRIPT = os.path.join(BASE_DIR, "scripts", "tdx", "tdx_update.py")
TDX_UPDATE_LOG = os.path.join(LOG_DIR, "tdx_update.log")
TDX_UPDATE_LOG_PREV = os.path.join(LOG_DIR, "tdx_update.prev.log")
_tdx_lock = threading.Lock()
_tdx_state = {"running": False, "exit_code": None, "started_at": None, "tail": []}
_TDX_TAIL_MAX = 200

# scripts/tdx/tdx_update.py 默认串行跑的 6 个 kind（TDX_ONLY 端用户版会在日志里打印跳过 us 的提示，解析时据此剔除）
TDX_KIND_ORDER = ["stock", "index", "etf", "us", "stock_weekly", "index_weekly"]
TDX_KIND_LABELS = {
    "stock": "A股个股", "index": "A股指数", "etf": "A股ETF",
    "us": "美股同步", "stock_weekly": "A股个股周K", "index_weekly": "A股指数周K",
}
_TDX_KIND_START_RE = re.compile(r'^\[TDX增量\]\s*kind=(\S+)\s*标的=(\d+)\s*输出=')
_TDX_PROGRESS_RE = re.compile(r'^\s*(\d+)/(\d+)\s+(\{.*\})\s+([\d.]+)/s\s+eta=([\d.]+)min\s*$')
_TDX_KIND_DONE_RE = re.compile(r'^\[(\S+)\]\s*完成\s*(\{.*\})\s*耗时=([\d.]+)s')
_TDX_BUILD_RE = re.compile(r'^=+\s*重建宽表\s*=+')
_TDX_ALL_DONE_RE = re.compile(r'^\[全部完成\]\s*耗时=([\d.]+)s\s*汇总=(.+)$')
_TDX_SKIP_US_MARK = 'TDX_ONLY 模式：跳过美股镜像同步'
_TDX_ERROR_MARK_RE = re.compile(r'^\[错误\]')


def _parse_tdx_progress(tail):
    """把 scripts/tdx/tdx_update.py 的输出行解析为结构化进度（当前 kind / 进度 / 已完成 kind / 是否在建宽表）。
    纯字符串匹配，任何一行解析失败都不影响其余行，永不抛异常。"""
    kinds = list(TDX_KIND_ORDER)
    current_kind = None
    current = {"cur": 0, "total": 0, "rate": 0.0, "eta_min": 0.0, "counts": {}}
    completed = []
    building = False
    final_summary = None
    errors = []

    for line in tail:
        try:
            if _TDX_SKIP_US_MARK in line and "us" in kinds:
                kinds.remove("us")
                continue
            m = _TDX_KIND_START_RE.match(line)
            if m:
                current_kind = m.group(1)
                current = {"cur": 0, "total": int(m.group(2)), "rate": 0.0, "eta_min": 0.0, "counts": {}}
                continue
            m = _TDX_PROGRESS_RE.match(line)
            if m and current_kind:
                try:
                    counts = ast.literal_eval(m.group(3))
                except Exception:
                    counts = {}
                current.update(cur=int(m.group(1)), total=int(m.group(2)),
                                rate=float(m.group(4)), eta_min=float(m.group(5)), counts=counts)
                continue
            m = _TDX_KIND_DONE_RE.match(line)
            if m and m.group(1) in TDX_KIND_ORDER:
                try:
                    counts = ast.literal_eval(m.group(2))
                except Exception:
                    counts = {}
                completed.append({"kind": m.group(1), "counts": counts, "elapsed_sec": float(m.group(3))})
                continue
            if _TDX_BUILD_RE.match(line):
                building = True
                continue
            m = _TDX_ALL_DONE_RE.match(line)
            if m:
                final_summary = {"total_elapsed_sec": float(m.group(1)), "summary_path": m.group(2).strip()}
                continue
            if _TDX_ERROR_MARK_RE.match(line):
                errors.append(line.strip())
        except Exception:
            continue

    total_kinds = len(kinds)
    completed_kinds_set = {c["kind"] for c in completed}
    kind_index = None
    if current_kind and current_kind in kinds:
        kind_index = kinds.index(current_kind) + 1
    elif completed:
        last_done = completed[-1]["kind"]
        if last_done in kinds:
            kind_index = kinds.index(last_done) + 1

    kind_pct = min(100, round(current["cur"] / current["total"] * 100)) if current["total"] else 0
    overall_pct = 0
    if total_kinds:
        base = len(completed_kinds_set)
        frac = (current["cur"] / current["total"]) if (current_kind and current["total"] and current_kind not in completed_kinds_set) else 0
        overall_pct = min(100, round((base + frac) / total_kinds * 100))
    if final_summary:
        overall_pct = 100

    return {
        "kind": current_kind,
        "kind_label": TDX_KIND_LABELS.get(current_kind, current_kind or ""),
        "kind_index": kind_index,
        "kind_total_num": total_kinds,
        "current": current["cur"], "total": current["total"],
        "kind_progress_pct": kind_pct,
        "overall_progress_pct": overall_pct,
        "rate": current["rate"], "eta_min": current["eta_min"],
        "counts": current["counts"],
        "completed_kinds": completed,
        "building": building,
        "final_summary": final_summary,
        "errors": errors[-10:],
    }


def _run_tdx_update():
    """后台线程：跑 scripts/tdx/tdx_update.py，捕获输出尾部与退出码，并落盘到 tdx_update.log（锁在 finally 释放）。"""
    global _tdx_state
    # 轮转日志：本次开始前把上一次记录转存，供前端"上次日志"查看；launcher 重启后内存 tail 会丢失，
    # 但落盘的日志跨重启仍可读
    try:
        if os.path.exists(TDX_UPDATE_LOG):
            if os.path.exists(TDX_UPDATE_LOG_PREV):
                os.remove(TDX_UPDATE_LOG_PREV)
            os.replace(TDX_UPDATE_LOG, TDX_UPDATE_LOG_PREV)
    except Exception:
        pass
    log_f = None
    try:
        log_f = open(TDX_UPDATE_LOG, "w", encoding="utf-8")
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
            try:
                log_f.write(line + "\n")
                log_f.flush()
            except Exception:
                pass
        proc.wait()
        with _tdx_lock:
            _tdx_state["exit_code"] = proc.returncode
    except Exception as e:
        with _tdx_lock:
            _tdx_state["tail"].append(f"[launcher] 启动异常：{e}")
            _tdx_state["exit_code"] = -1
        if log_f:
            try:
                log_f.write(f"[launcher] 启动异常：{e}\n")
            except Exception:
                pass
    finally:
        if log_f:
            try:
                log_f.close()
            except Exception:
                pass
        with _tdx_lock:
            _tdx_state["running"] = False

@app.route("/api/tdx/update", methods=["POST"])
def api_tdx_update():
    if not os.path.exists(TDX_UPDATE_SCRIPT):
        return jsonify({"status": "error", "message": "更新脚本不存在：scripts/tdx/tdx_update.py 尚未就绪"}), 404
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
        tail_snapshot = list(_tdx_state["tail"])
        running = _tdx_state["running"]
        exit_code = _tdx_state["exit_code"]
        started_at = _tdx_state["started_at"]
    try:
        progress = _parse_tdx_progress(tail_snapshot)
    except Exception:
        progress = None
    # 契约读取侧：tdx_update job 名预留给未来的 update_state 写入方；当前脚本尚未接入，
    # read_state 恒返回 None，此调用只是提前把读取侧准备好（见 docs/运行护栏.md job 命名约定）
    state_progress = _progress_from_state("tdx_update")
    return jsonify({
        "running": running,
        "exit_code": exit_code,
        "started_at": started_at,
        "tail": tail_snapshot[-50:],
        "progress": progress,
        "state_progress": state_progress,
    })

@app.route("/api/tdx/update/log")
def api_tdx_update_log():
    which = request.args.get("which", "current")
    path = TDX_UPDATE_LOG_PREV if which == "prev" else TDX_UPDATE_LOG
    return jsonify({"log": _read_crawl_log(path)})


# ========== 日内数据匹配 ==========
SEMI_DAILY_DIR = _cfg.UPLOAD_DIR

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
        import tempfile
        upload_dir = tempfile.mkdtemp(prefix="import-", dir=SEMI_DAILY_DIR)
        upload_name = os.path.basename(file.filename.replace("\\", "/"))
        xls_path = os.path.join(upload_dir, upload_name)
        file.save(xls_path)

        # 获取表单参数
        # 旧客户端显式发送 frequency 时继续转换；新网页始终声明 original_bars=true。
        original_bars = request.form.get('original_bars', 'false' if 'frequency' in request.form else 'true') == 'true'
        target_code = request.form.get('code', '').strip()
        target_name = request.form.get('name', '').strip()
        min_len = int(request.form.get('min_len', 9))
        max_len = int(request.form.get('max_len', 12))
        use_volume = request.form.get('use_volume') == 'true'
        use_ma = request.form.get('use_ma') == 'true'
        use_recency = request.form.get('use_recency') == 'true'
        include_partial_week = request.form.get('include_partial_week') == 'true'
        market = request.form.get('market', 'A').strip().upper()
        frequency = request.form.get('frequency', 'D').strip().upper()

        if market not in ('A', 'US'):
            return jsonify({"error": f"market 参数必须为 A 或 US (收到: {market})"}), 400
        from sonetto.engine import normalize_match_frequency
        frequency = "D" if original_bars else normalize_match_frequency(frequency)

        if not target_code and not original_bars:
            return jsonify({"error": "周期转换模式请提供股票代码，或使用原表匹配"}), 400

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
            use_recency=use_recency,
            include_partial_week=include_partial_week,
            original_bars=original_bars,
        )

        if result["status"] == "ok":
            response = {
                "status": "ok",
                "message": result.get("message", ""),
                "match_count": result.get("match_count", 0),
            }
            if result.get("import_info"):
                response["import_info"] = result["import_info"]
            if result.get("partial_week_note"):
                response["partial_week_note"] = result["partial_week_note"]
            if result.get("report_path"):
                # 生成相对路径用于前端访问（按 market 分流）
                report_name = os.path.basename(result["report_path"])
                segment = "us" if market == "US" else "a"
                response["report_url"] = f"/reports/{segment}/{report_name}"
                response["report_name"] = report_name
            return jsonify(response)
        else:
            return jsonify({"error": result.get("message", "匹配失败")}), 500

    except Exception as e:
        return jsonify({"error": f"匹配异常：{str(e)}"}), 500


@app.route("/reports/a/<filename>")
def serve_semi_daily_report(filename):
    """A 股日内匹配报告"""
    return proxy_report("A", filename)


@app.route("/reports/us/<filename>")
def serve_semi_daily_report_us(filename):
    """美股日内匹配报告"""
    return proxy_report("US", filename)

def main():
    # 定时更新已移除：全库更新一律手动（前端"更新"按钮或命令行 python a/update.py --catch-up）
    # 封装态由 Sonetto 加载 BrowserWindow；dev 态自动开浏览器
    if not os.environ.get("SONETTO_NO_BROWSER"):
        threading.Timer(1.5, lambda: webbrowser.open("http://127.0.0.1:5002")).start()
    try:
        app.run(host="127.0.0.1", port=5002, debug=False, threaded=True)
    except KeyboardInterrupt:
        pass
    finally:
        # Ctrl+C 或服务退出：清理子进程（a/app.py、us/app.py），避免孤儿进程
        stop_app("A")
        stop_app("US")
