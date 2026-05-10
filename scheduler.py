"""定时更新调度器 — A股 17:00 / 美股 09:00（仅工作日）"""
import schedule
import time
import subprocess
import os
import sys
import threading
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_FILE = os.path.join(BASE_DIR, "scheduler.log")
LOCK_FILE = os.path.join(BASE_DIR, "scheduler.lock")

UPDATE_SCRIPTS = {
    "A": os.path.join(BASE_DIR, "a", "update.py"),
    "US": os.path.join(BASE_DIR, "us", "update.py"),
}

def log(msg):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")

def _is_weekday():
    return datetime.now().weekday() < 5

def _acquire_lock():
    if os.path.exists(LOCK_FILE):
        try:
            with open(LOCK_FILE, "r") as f:
                pid = int(f.read().strip())
            os.kill(pid, 0)
            return False
        except (OSError, ValueError):
            pass
    with open(LOCK_FILE, "w") as f:
        f.write(str(os.getpid()))
    return True

def _release_lock():
    try:
        os.remove(LOCK_FILE)
    except OSError:
        pass

def run_update(market):
    script = UPDATE_SCRIPTS.get(market)
    if not script or not os.path.exists(script):
        log(f"[{market}] 更新脚本不存在: {script}")
        return

    if not _is_weekday():
        log(f"[{market}] 非交易日（周末），跳过")
        return

    if not _acquire_lock():
        log(f"[{market}] 上一轮更新尚未完成，跳过本次")
        return

    log(f"[{market}] 开始定时更新")
    try:
        result = subprocess.run(
            [sys.executable, script],
            cwd=BASE_DIR,
            capture_output=True,
            text=True,
            timeout=3600,
        )
        if result.returncode == 0:
            log(f"[{market}] 更新完成 (exit 0)")
        else:
            log(f"[{market}] 更新异常 (exit {result.returncode}): {result.stderr[-200:] if result.stderr else 'N/A'}")
    except subprocess.TimeoutExpired:
        log(f"[{market}] 更新超时（超过1小时）")
    except Exception as e:
        log(f"[{market}] 更新失败: {e}")
    finally:
        _release_lock()

def job_a_update():
    run_update("A")

def job_us_update():
    run_update("US")

def job_etf_weight_monitor():
    if not _is_weekday():
        log("[ETF] 非交易日，跳过")
        return
    log("[ETF] 开始权重监控采集")
    try:
        import etf_weight_monitor
        etf_weight_monitor.run_monitor()
        log("[ETF] 权重监控完成")
    except Exception as e:
        log(f"[ETF] 权重监控失败: {e}")

def start_scheduler():
    schedule.every().day.at("17:00").do(job_a_update)
    schedule.every().day.at("09:00").do(job_us_update)
    schedule.every().day.at("17:30").do(job_etf_weight_monitor)
    log("调度器已启动")
    log("  A股定时更新: 每个交易日 17:00")
    log("  美股定时更新: 每个交易日 09:00")
    log("  ETF权重监控: 每个交易日 17:30")

    while True:
        schedule.run_pending()
        time.sleep(30)

if __name__ == "__main__":
    import signal
    def _stop(sig, frame):
        log("调度器已停止")
        _release_lock()
        sys.exit(0)
    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    start_scheduler()
