"""统一更新状态模块 —— 断点续传 checkpoint + 前端进度上报（刻意合并的同一份状态文件）。

状态文件：<DATA_DIR>/.update_state/<job>.json，原子写（tmp + os.replace）。
不做优雅收尾：进程被杀时文件停留在最后一次 flush 内容，status 仍为 "running"，
这本身就是"上次异常中断"的信号，调用方（launcher）据此判断。
"""
import json
import os
import time
import datetime

from config import DATA_DIR

STATE_DIR = os.path.join(DATA_DIR, ".update_state")

FLUSH_EVERY = 50          # 每 N 次 mark() 触发一次 flush
FLUSH_INTERVAL_SEC = 5    # 或距上次 flush 超过 N 秒，取先到者
MAX_FAILED = 500          # failed 明细上限，防止文件膨胀


def _state_path(job):
    return os.path.join(STATE_DIR, f"{job}.json")


def _prev_path(job):
    return os.path.join(STATE_DIR, f"{job}.prev.json")


def _now_iso():
    return datetime.datetime.now().isoformat(timespec="seconds")


def _atomic_write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def read_state(job, prev=False):
    """只读读取，供 launcher 调用。不存在/损坏返回 None，绝不抛异常。

    prev=True 时读取上一次被覆盖前的终态（<job>.prev.json），供前端展示
    "上次更新结果" —— 覆盖旧 state 的时机见 UpdateState.__init__。
    """
    path = _prev_path(job) if prev else _state_path(job)
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def list_states():
    """列出所有 job 的当前状态（跳过损坏文件、跳过 .prev.json 备份）。"""
    if not os.path.isdir(STATE_DIR):
        return []
    result = []
    for name in os.listdir(STATE_DIR):
        if not name.endswith(".json") or name.endswith(".prev.json"):
            continue
        job = name[:-len(".json")]
        state = read_state(job)
        if state is not None:
            result.append(state)
    return result


class UpdateState:
    def __init__(self, job, target_date, total=0, resume=True):
        self.job = job
        self.target_date = target_date
        self.path = _state_path(job)

        self._done = set()
        self._failed = []
        self._counts = {"ok": 0, "skip": 0, "fail": 0}
        self._resumed = False
        self._started_at = _now_iso()
        self.status = "running"
        self.phase = ""
        self.message = ""
        self.current = 0
        self.total = total

        self._marks_since_flush = 0
        self._last_flush_ts = 0.0

        if resume:
            prev = read_state(job)
            if prev and prev.get("job") == job and prev.get("target_date") == target_date:
                self._done = set(prev.get("done", []))
                self._failed = list(prev.get("failed", []))
                self._counts = dict(prev.get("counts", self._counts))
                self._started_at = prev.get("started_at", self._started_at)
                self.current = prev.get("current", 0)
                self._resumed = True

        if not self._resumed:
            # 不复用旧 state（resume=False，或 job/target_date 不匹配）：
            # 即将覆盖的旧文件先原子转存为 <job>.prev.json，供前端展示"上次结果"。
            # 旧文件不存在则 os.replace 抛 FileNotFoundError，静默跳过。
            try:
                os.replace(self.path, _prev_path(job))
            except OSError:
                pass

        self.flush(force=True)

    # ---- 查询 ----

    def is_done(self, code):
        return code in self._done

    @property
    def resumed(self):
        return self._resumed

    @property
    def done_count(self):
        return len(self._done)

    # ---- 更新 ----

    def mark(self, code, status, reason=""):
        """记录一个标的的处理结果。

        status 语义（决定续跑时是否会重新处理该 code）：
          - "ok"   —— 已成功处理，续跑跳过。
          - "skip" —— 确认无需重做（如已是最新、已知无数据的退市股），续跑跳过。
          - "fail" —— 处理失败，或不确定是否需要重试，续跑会重新处理。

        关键：拿不准就用 "fail"，不要用 "skip"。"skip" 会让 code 进入 done
        集合，续跑时永久跳过 —— 如果实际是限频/网络抖动导致的空返回而非
        "确认无数据"，用 skip 会造成静默数据缺口。宁可多拉一次，不能静默漏掉。
        """
        if status == "ok":
            self._done.add(code)
            self._counts["ok"] += 1
        elif status == "skip":
            self._done.add(code)
            self._counts["skip"] += 1
        elif status == "fail":
            self._counts["fail"] += 1
            self._failed.append({"code": code, "reason": reason})
            if len(self._failed) > MAX_FAILED:
                self._failed = self._failed[-MAX_FAILED:]

        self.current += 1
        self._marks_since_flush += 1

        if self._marks_since_flush >= FLUSH_EVERY or \
                (time.time() - self._last_flush_ts) >= FLUSH_INTERVAL_SEC:
            self.flush()

    def set_phase(self, phase, total=None):
        self.phase = phase
        if total is not None:
            self.total = total
        self.flush(force=True)

    def _eta_sec(self):
        if not self.current or not self.total:
            return 0
        elapsed = (datetime.datetime.now() -
                   datetime.datetime.fromisoformat(self._started_at)).total_seconds()
        if elapsed <= 0:
            return 0
        rate = self.current / elapsed
        if rate <= 0:
            return 0
        remaining = max(self.total - self.current, 0)
        return int(remaining / rate)

    def flush(self, force=False):
        if not force and self._marks_since_flush == 0:
            return
        data = {
            "job": self.job,
            "target_date": self.target_date,
            "status": self.status,
            "phase": self.phase,
            "started_at": self._started_at,
            "updated_at": _now_iso(),
            "current": self.current,
            "total": self.total,
            "counts": self._counts,
            "eta_sec": self._eta_sec(),
            "message": self.message,
            "done": sorted(self._done),
            "failed": self._failed,
        }
        _atomic_write_json(self.path, data)
        self._marks_since_flush = 0
        self._last_flush_ts = time.time()

    def finish(self, status="done", message=""):
        self.status = status
        self.message = message
        self.flush(force=True)
