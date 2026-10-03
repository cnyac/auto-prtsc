import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sonetto import update_state as us  # noqa: E402


class UpdateStateTests(unittest.TestCase):
    def setUp(self):
        self._sandbox = tempfile.mkdtemp(prefix="update_state_test_")
        self._orig_state_dir = us.STATE_DIR
        us.STATE_DIR = str(Path(self._sandbox) / ".update_state")

    def tearDown(self):
        us.STATE_DIR = self._orig_state_dir
        shutil.rmtree(self._sandbox, ignore_errors=True)

    def test_normal_flow_writes_expected_state(self):
        st = us.UpdateState("test_job", "2026-07-28", total=5)
        self.assertFalse(st.resumed)
        self.assertEqual(st.done_count, 0)

        st.set_phase("写入个股切片")
        st.mark("000001", "ok")
        st.mark("000002", "skip")
        st.mark("600519", "fail", reason="所有源失败")
        st.finish(status="done", message="完成")

        on_disk = us.read_state("test_job")
        self.assertEqual(on_disk["job"], "test_job")
        self.assertEqual(on_disk["status"], "done")
        self.assertEqual(on_disk["counts"], {"ok": 1, "skip": 1, "fail": 1})
        self.assertEqual(set(on_disk["done"]), {"000001", "000002"})
        self.assertEqual(on_disk["failed"], [{"code": "600519", "reason": "所有源失败"}])
        self.assertEqual(on_disk["done"], sorted(on_disk["done"]))

        states = us.list_states()
        self.assertTrue(any(s["job"] == "test_job" for s in states))

    def test_resume_hits_existing_checkpoint(self):
        st1 = us.UpdateState("resume_job", "2026-07-28", total=10)
        st1.mark("A", "ok")
        st1.mark("B", "ok")
        st1.flush(force=True)

        st2 = us.UpdateState("resume_job", "2026-07-28", total=10, resume=True)
        self.assertTrue(st2.resumed)
        self.assertEqual(st2.done_count, 2)
        self.assertTrue(st2.is_done("A"))
        self.assertFalse(st2.is_done("C"))

    def test_target_date_change_does_not_reuse_checkpoint(self):
        st1 = us.UpdateState("resume_job2", "2026-07-28", total=10)
        st1.mark("A", "ok")
        st1.flush(force=True)

        st_diff_date = us.UpdateState("resume_job2", "2026-07-29", total=10, resume=True)
        self.assertFalse(st_diff_date.resumed)
        self.assertEqual(st_diff_date.done_count, 0)
        self.assertFalse(st_diff_date.is_done("A"))

        st_diff_job = us.UpdateState("other_job", "2026-07-28", total=10, resume=True)
        self.assertFalse(st_diff_job.resumed)
        self.assertEqual(st_diff_job.done_count, 0)

    def test_crash_reentry_keeps_running_status_and_progress(self):
        st_crash = us.UpdateState("crash_job", "2026-07-28", total=100)
        for i in range(3):
            st_crash.mark(f"code{i}", "ok")
        st_crash.flush(force=True)
        # 不调用 finish() —— 模拟进程被杀

        on_disk = us.read_state("crash_job")
        self.assertEqual(on_disk["status"], "running")
        self.assertEqual(len(on_disk["done"]), 3)

        st_resume = us.UpdateState("crash_job", "2026-07-28", total=100, resume=True)
        self.assertTrue(st_resume.resumed)
        self.assertEqual(st_resume.done_count, 3)

    def test_corrupted_state_file_is_tolerated(self):
        state_dir = Path(us.STATE_DIR)
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / "broken_job.json").write_text("{not valid json,,,", encoding="utf-8")

        self.assertIsNone(us.read_state("broken_job"))
        self.assertIsNone(us.read_state("does_not_exist_job"))

        # 损坏的同名 checkpoint 不应导致构造异常，应视为无 checkpoint 全新开始
        st = us.UpdateState("broken_job", "2026-07-28", total=5, resume=True)
        self.assertFalse(st.resumed)

        # list_states 遇到损坏文件应跳过而不是抛异常
        states = us.list_states()
        self.assertIsInstance(states, list)

    def test_overwrite_backs_up_previous_state_to_prev_json(self):
        # 第一次运行，正常结束
        st1 = us.UpdateState("backup_job", "2026-07-28", total=5)
        st1.mark("000001", "ok")
        st1.finish(status="done", message="第一次运行完成")
        first_run_snapshot = us.read_state("backup_job")

        # 第二次运行：target_date 变化 -> 不复用，旧文件应被转存为 .prev.json
        st2 = us.UpdateState("backup_job", "2026-07-29", total=5, resume=True)
        self.assertFalse(st2.resumed)

        prev_state = us.read_state("backup_job", prev=True)
        self.assertIsNotNone(prev_state)
        self.assertEqual(prev_state["target_date"], "2026-07-28")
        self.assertEqual(prev_state["status"], "done")
        self.assertEqual(prev_state["message"], "第一次运行完成")
        self.assertEqual(prev_state, first_run_snapshot)

        # 当前状态文件应是新一轮的，不是旧的
        current_state = us.read_state("backup_job")
        self.assertEqual(current_state["target_date"], "2026-07-29")

        # list_states 不应把 .prev.json 混入
        jobs = [s["job"] for s in us.list_states()]
        self.assertEqual(jobs.count("backup_job"), 1)

    def test_read_state_prev_returns_none_when_no_backup_exists(self):
        us.UpdateState("fresh_job", "2026-07-28", total=5)
        self.assertIsNone(us.read_state("fresh_job", prev=True))

    def test_flush_throttling_by_count(self):
        st = us.UpdateState("throttle_job", "2026-07-28", total=1000)
        for i in range(49):
            st.mark(f"c{i}", "ok")
        mtime_before = Path(st.path).stat().st_mtime
        time.sleep(0.05)
        st.mark("c49", "ok")  # 第 50 次，应触发 flush
        mtime_after = Path(st.path).stat().st_mtime
        self.assertGreater(mtime_after, mtime_before)

    def test_5768_scale_flush_performance(self):
        n = 5768
        st = us.UpdateState("perf_job", "2026-07-28", total=n)

        durations = []
        orig_flush = st.flush

        def timed_flush(force=False):
            t0 = time.perf_counter()
            orig_flush(force=force)
            durations.append(time.perf_counter() - t0)

        st.flush = timed_flush

        for i in range(n):
            code = f"{i:06d}"
            st.mark(code, "ok" if i % 50 != 0 else "fail",
                     reason="test" if i % 50 == 0 else "")
        st.finish(status="done")

        max_ms = max(durations) * 1000 if durations else 0
        avg_ms = (sum(durations) / len(durations) * 1000) if durations else 0
        size_kb = Path(st.path).stat().st_size / 1024
        print(f"\n[PERF] 5768 规模: {len(durations)} 次 flush, "
              f"文件 {size_kb:.1f}KB, avg={avg_ms:.2f}ms, max={max_ms:.2f}ms")

        self.assertLess(max_ms, 50, "单次 flush 耗时应低于 50ms")


if __name__ == "__main__":
    unittest.main()
