from __future__ import annotations
import os, sys, tempfile, time, unittest
from pathlib import Path
from bridge_kernel.process import is_pid_alive, kill_process_tree, run_bounded, spawn_detached, terminate_process, wait_for_pid_exit, sweep_stale_paths


class ProcessTest(unittest.TestCase):
    def test_spawn_quick_and_terminate_slow(self):
        r = run_bounded([sys.executable, "-c", "print('hi')"], timeout=5)
        self.assertEqual(r.status, 0)
        self.assertIn("hi", r.stdout)
        proc = spawn_detached([sys.executable, "-c", "import time; time.sleep(30)"])
        time.sleep(0.1)
        self.assertTrue(is_pid_alive(proc.pid))
        terminate_process(proc)
        self.assertIsNotNone(proc.poll())
        self.assertTrue(wait_for_pid_exit(proc.pid, 500))

    def test_child_process_group_killed(self):
        code = "import subprocess,sys,time; p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)']); print(p.pid, flush=True); time.sleep(30)"
        proc = spawn_detached([sys.executable, "-c", code])
        child_pid = int(proc.stdout.readline().strip())
        self.assertTrue(is_pid_alive(child_pid))
        kill_process_tree(proc)
        proc.wait(timeout=3)
        time.sleep(0.2)
        self.assertFalse(is_pid_alive(child_pid))

    def test_timeout_and_sweep_stale(self):
        r = run_bounded([sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.2)
        self.assertTrue(r.timed_out)
        with tempfile.TemporaryDirectory() as d:
            old = Path(d) / "old.txt"; old.write_text("x")
            fresh = Path(d) / "fresh.txt"; fresh.write_text("y")
            os.utime(old, (1, 1))
            removed = sweep_stale_paths([old, fresh], max_age_s=60)
            self.assertEqual(removed, [old])
            self.assertTrue(fresh.exists())
            owner = spawn_detached([sys.executable, "-c", "import time; time.sleep(5)"])
            try:
                self.assertEqual(sweep_stale_paths([old], max_age_s=0, owner_pid=owner.pid), [])
            finally:
                terminate_process(owner)


if __name__ == "__main__":
    unittest.main()
