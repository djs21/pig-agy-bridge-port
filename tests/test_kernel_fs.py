from __future__ import annotations
import os, tempfile, threading, time, unittest
from pathlib import Path
from bridge_kernel import io
from bridge_kernel.locks import dialog_lock, file_lock


class IoTest(unittest.TestCase):
    def test_atomic_json_mode_and_symlink_target(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "sub" / "data.json"
            io.atomic_write_json(p, {"a": 1})
            self.assertEqual(io.read_json(p), {"a": 1})
            self.assertEqual(os.stat(p).st_mode & 0o777, 0o600)
            real = Path(d) / "real.json"
            real.write_text("{}")
            link = Path(d) / "link.json"
            link.symlink_to(real)
            io.atomic_write_json(link, {"b": 2})
            self.assertTrue(link.is_symlink())
            self.assertEqual(io.read_json(real), {"b": 2})
            self.assertEqual(io.read_json(Path(d) / "missing.json", default={}), {})

    def test_atomic_text_and_concurrent_writers(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.txt"
            errors = []
            def writer(i):
                try:
                    for n in range(20):
                        io.atomic_write_text(p, f"{i}-{n}\n", mode=0o644)
                except Exception as exc:
                    errors.append(exc)
            threads = [threading.Thread(target=writer, args=(i,)) for i in range(4)]
            [t.start() for t in threads]; [t.join() for t in threads]
            self.assertFalse(errors)
            self.assertRegex(p.read_text(), r"^\d+-\d+\n$")

    def test_loc_guard_helper_traversal_and_symlink(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "root"; root.mkdir()
            (root / "ok.txt").write_text("hi")
            self.assertEqual(io.safe_join(root, "ok.txt"), (root / "ok.txt").resolve())
            with self.assertRaises(ValueError):
                io.safe_join(root, "..", "escape")
            outside = Path(d) / "outside"; outside.mkdir()
            (outside / "secret").write_text("x")
            (root / "link").symlink_to(outside, target_is_directory=True)
            with self.assertRaises(ValueError):
                io.safe_join(root, "link", "secret")
            self.assertEqual(io.bounded_read(root / "ok.txt", 1), b"h")
            tmp = root / "tmpdir"; tmp.mkdir(); (tmp / "f").write_text("x")
            self.assertTrue(io.cleanup_tree(tmp, root))
            self.assertFalse(tmp.exists())
            self.assertFalse(io.cleanup_tree(outside, root))

    def test_file_lock_contention_and_stale(self):
        with tempfile.TemporaryDirectory() as d:
            lock = Path(d) / "x.lock"
            events = []
            def first():
                with file_lock(lock, timeout=2):
                    events.append("first-enter")
                    time.sleep(0.2)
                    events.append("first-exit")
            t = threading.Thread(target=first); t.start(); time.sleep(0.05)
            with file_lock(lock, timeout=2):
                events.append("second-enter")
            t.join()
            self.assertEqual(events, ["first-enter", "first-exit", "second-enter"])
            lock.write_text("stale"); old = time.time() - 1000
            os.utime(lock, (old, old))
            with file_lock(lock, stale_after=1, timeout=1):
                self.assertTrue(lock.exists())

    def test_dialog_lock_serializes(self):
        order = []
        def run(label):
            with dialog_lock("test-dialog"):
                order.append((label, "in")); time.sleep(0.05); order.append((label, "out"))
        t1 = threading.Thread(target=run, args=("a",)); t2 = threading.Thread(target=run, args=("b",))
        t1.start(); time.sleep(0.01); t2.start(); t1.join(); t2.join()
        self.assertEqual(order[0][1], "in")
        self.assertEqual(order[1][1], "out")


if __name__ == "__main__":
    unittest.main()
