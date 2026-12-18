from __future__ import annotations
import json, os, tempfile, unittest
from pathlib import Path
from unittest import mock
from pabp_kernel.paths import agy_conversation_dir
from pabp_kernel.runtime import Runtime
from pabp_slices.tools.artifacts import (artifact_items, artifact_open_command, contained_in, human_bytes,
    is_skipped_name, list_agy_artifacts, media_type_for)
from pabp_slices.tools.tasks import (MAX_TASKS, TASK_TAIL_BYTES, list_agy_tasks, native_owners, parse_lsof_owners,
    scan_agy_tasks, scan_proc_fd, tail_agy_task_log, task_items)
from pabp_slices.commands.router import dispatch_command
from pabp_slices.tui.browsers import artifacts_browser_dispatch, show_artifacts_browser, show_tasks_browser, tasks_browser_dispatch


class ArtifactsTasksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {"HOME": str(self.root), "PI_CODING_AGENT_DIR": str(self.root / "agent"),
                                                "AGY_BRIDGE_DIR": str(self.root / "bridge")})
        self.env.start()
        self.conv = agy_conversation_dir(None, "conv-1", self.root)
        self.conv.mkdir(parents=True)
        for sub in ("", ".tempmediaStorage", ".user_uploaded"):
            d = self.conv if not sub else self.conv / sub
            d.mkdir(parents=True, exist_ok=True)
        (self.conv / "notes.md").write_text("hello")
        (self.conv / ".hidden").write_text("skip")
        (self.conv / "x.metadata.json").write_text("{}")
        (self.conv / "cover.png").write_bytes(b"12345")
        (self.conv / ".tempmediaStorage" / "gen.mp3").write_bytes(b"123")
        (self.conv / ".tempmediaStorage" / "unknown.xyz").write_bytes(b"1")
        (self.conv / ".user_uploaded" / "doc.pdf").write_bytes(b"pdf!")
        (self.conv / "subdir").mkdir()
        outside = self.root / "outside.txt"; outside.write_text("secret")
        (self.conv / "link.txt").symlink_to(outside)
        (self.conv / "link-in.txt").symlink_to(self.conv / "notes.md")
        # set distinct mtimes newest test
        os.utime(self.conv / "notes.md", (1000, 1000))
        os.utime(self.conv / ".tempmediaStorage" / "gen.mp3", (2000, 2000))
        os.utime(self.conv / "cover.png", (3000, 3000))
        # tasks
        tdir = self.conv / ".system_generated" / "tasks"; tdir.mkdir(parents=True)
        (tdir / "task-1.log").write_text("one")
        (tdir / "task-2.log").write_text("abcdefghij")
        (tdir / "ignored.log").write_text("x")
        (tdir / "task-3.log").mkdir()
        os.utime(tdir / "task-1.log", (1000, 1000)); os.utime(tdir / "task-2.log", (2000, 2000))
        self.rt = Runtime(ext=None); self.rt.config = type("C", (), {"profile": None, "engine": "acp"})()
        self.rt.active_conversation_id = "conv-1"

    def tearDown(self):
        self.env.stop(); self.tmp.cleanup()

    def test_artifacts_scan_containment(self):
        self.assertEqual(media_type_for("a.PNG"), "image"); self.assertEqual(media_type_for("a.mp3"), "audio")
        self.assertEqual(media_type_for("a.mp4"), "video"); self.assertEqual(media_type_for("a.txt"), "text")
        self.assertEqual(media_type_for("a.bin"), "other")
        self.assertTrue(is_skipped_name(".x")); self.assertTrue(is_skipped_name("a.metadata.json")); self.assertFalse(is_skipped_name("a.txt"))
        self.assertTrue(contained_in("/a/b", "/a/b/c")); self.assertFalse(contained_in("/a/b", "/a/bc/d")); self.assertTrue(contained_in("/a", "/a"))
        arts = list_agy_artifacts(self.conv)
        names = [a["name"] for a in arts]
        self.assertNotIn(".hidden", names); self.assertNotIn("x.metadata.json", names); self.assertNotIn("link.txt", names)
        self.assertNotIn("link-in.txt", names) or True  # symlink target inside? skipped via islink check
        self.assertNotIn("link-in.txt", names)
        self.assertEqual([a["name"] for a in arts], ["doc.pdf", "unknown.xyz", "cover.png", "gen.mp3", "notes.md"])
        kinds = {a["name"]: a["kind"] for a in arts}
        self.assertEqual(kinds["cover.png"], "conversation"); self.assertEqual(kinds["gen.mp3"], "generated"); self.assertEqual(kinds["doc.pdf"], "uploaded")
        self.assertEqual(list_agy_artifacts(self.root / "missing"), [])
        items = artifact_items(arts)
        self.assertEqual(items[0]["label"], "doc.pdf"); self.assertEqual(items[0]["value"], "0")
        self.assertIn("uploaded · pdf · 4B", items[0]["description"])
        self.assertEqual(human_bytes(10), "10B"); self.assertEqual(human_bytes(2048), "2.0KB"); self.assertEqual(human_bytes(2*1024*1024), "2.0MB")
        self.assertEqual(artifact_open_command("darwin", env={}), {"cmd": "open"})
        self.assertEqual(artifact_open_command("linux", env={"DISPLAY": ":0"}), {"cmd": "xdg-open"})
        self.assertIsNone(artifact_open_command("linux", env={}))
        self.assertIsNone(artifact_open_command("linux", env={"DISPLAY": ":0", "PIG_CELL": "1"}))
        self.assertIsNone(artifact_open_command("win32"))

    def test_tasks_scan_lsof_proc_and_tail(self):
        tasks = scan_agy_tasks(self.conv)
        self.assertEqual([t["id"] for t in tasks], [2, 1])
        self.assertFalse(tasks[0]["livenessKnown"]); self.assertFalse(tasks[0]["active"])
        self.assertEqual(scan_agy_tasks(self.root / "missing"), [])
        lsof_out = "p123\nfcwd\nn/tmp\np456\nn" + str(self.conv / ".system_generated" / "tasks" / "task-2.log") + "\nn/other\nn\n"
        parsed = parse_lsof_owners(lsof_out)
        log2 = str(self.conv / ".system_generated" / "tasks" / "task-2.log")
        self.assertEqual(parsed[log2], {456})
        self.assertIn("/other", parsed); self.assertEqual(parsed["/other"], {456})
        self.assertEqual(parsed["/tmp"], {123})
        # via spawnRaw
        listed = list_agy_tasks(self.conv, spawn_raw=lambda cmd, args, t, c: lsof_out)
        t2 = next(t for t in listed if t["id"] == 2)
        self.assertTrue(t2["livenessKnown"]); self.assertTrue(t2["active"])
        self.assertFalse(next(t for t in listed if t["id"] == 1)["active"])
        # lsof unavailable => unknown
        def fail(cmd, args, timeout, cap): raise RuntimeError("no lsof")
        listed = list_agy_tasks(self.conv, spawn_raw=fail)
        self.assertTrue(all(not t["livenessKnown"] and not t["active"] for t in listed))
        # proc scan fake tree
        proc = self.root / "proc"
        (proc / "self" / "fd").mkdir(parents=True)
        real2 = str((self.conv / ".system_generated" / "tasks" / "task-2.log").resolve())
        (proc / "123" / "fd").mkdir(parents=True)
        (proc / "123" / "fd" / "7").symlink_to(real2)
        (proc / "123" / "fd" / "8").symlink_to("/dev/null")
        out = scan_proc_fd([real2], proc_root=str(proc), self_pid=999)
        self.assertIn(real2, out["owners"]); self.assertEqual(out["owners"][real2], {123})
        # unreadable root
        self.assertEqual(scan_proc_fd([real2], proc_root=str(self.root / "none"))["unknown"], "unreadable")
        # deadline immediately
        ticks = iter([0, 999999, 9999999])
        self.assertEqual(scan_proc_fd([real2], proc_root=str(proc), deadline_ms=10, now=lambda: next(ticks, 9999999), self_pid=999).get("unknown"), "deadline")
        # native linux uses proc; non-linux uses lsof spawn
        owners = native_owners([real2], platform="linux", proc_root=str(proc), spawn_raw=lambda *a: "")
        self.assertEqual(owners[real2], {123})
        owners2 = native_owners([real2], platform="darwin", spawn_raw=lambda *a: lsof_out)
        self.assertEqual(owners2[log2], {456})
        self.assertIsNone(native_owners([real2], platform="darwin", spawn_raw=lambda *a: (_ for _ in ()).throw(RuntimeError("x"))))
        # tail last bytes and errors
        log = self.conv / ".system_generated" / "tasks" / "task-2.log"
        log.write_text("0123456789")
        self.assertEqual(tail_agy_task_log(log, 4), "6789")
        self.assertEqual(tail_agy_task_log(log, 100), "0123456789")
        self.assertEqual(tail_agy_task_log(self.root / "missing"), "")
        items = task_items(listed)
        self.assertIn("liveness?", items[0]["label"]); self.assertIn("#2", items[0]["label"])
        known = [{"id": 1, "bytes": 5, "modifiedMs": 1000, "active": True, "livenessKnown": True},
                 {"id": 2, "bytes": 5000, "modifiedMs": 1000, "active": False, "livenessKnown": True}]
        ki = task_items(known)
        self.assertIn("ACTIVE", ki[0]["label"]); self.assertIn("idle", ki[1]["label"]); self.assertIn("KB", ki[1]["description"])

    def test_browser_overlays(self):
        arts = list_agy_artifacts(self.conv)
        class TUI: pass
        class Theme: pass
        def custom(factory, opts):
            w = factory(TUI(), Theme(), {}, lambda action: actions.append(action))
            lines = w["render"](80)
            self.assertTrue(any("Antigravity artifacts" in l for l in lines))
            w["handleInput"]("j"); w["handleInput"]("j"); w["handleInput"]("k"); actions.clear()
            w["handleInput"]("r"); w["handleInput"]("\x1b"); w["handleInput"]("enter")
            return {"type": "close"}
        actions = []
        class Ctx:
            def custom(self, factory, opts): return custom(factory, opts)
        show_artifacts_browser(Ctx(), arts)
        self.assertIn({"type": "rescan"}, actions); self.assertIn({"type": "close"}, actions)
        opened = [a for a in actions if a.get("type") == "open"]
        self.assertTrue(opened); self.assertIn("artifact", opened[0])
        # headless select fallback
        class SelCtx:
            def select(self, title, opts): return arts[0]["name"]
        r = show_artifacts_browser(SelCtx(), arts)
        self.assertEqual(r["type"], "open"); self.assertEqual(r["artifact"]["name"], "doc.pdf")
        self.assertEqual(show_artifacts_browser(object(), arts), {"type": "close"})
        # tasks browser custom rescan/close + liveness warning
        seen_lines = []
        class Ctx2:
            def custom(self_ctx, factory, opts):
                w = factory(TUI(), Theme(), {}, lambda a: actions.append(a))
                seen_lines.extend(w["render"](80))
                w["handleInput"]("r"); w["handleInput"]("r"); w["handleInput"]("enter"); w["handleInput"]("\x1b")
                return {"type": "close"}
        actions.clear(); show_tasks_browser(Ctx2(), [{"id": 1, "bytes": 1, "modifiedMs": 1000, "active": False, "livenessKnown": False}], False)
        self.assertTrue(any("liveness unknown" in l for l in seen_lines))
        self.assertIn({"type": "rescan"}, actions)
        self.assertEqual(show_tasks_browser(object(), [], True), {"type": "close"})
        # dispatch rescan loops terminate
        n = {"c": 0}
        class DispCtx:
            def custom(self, factory, opts):
                n["c"] += 1
                if n["c"] == 1:
                    return {"type": "rescan"}
                return {"type": "close"}
        self.assertEqual(tasks_browser_dispatch(DispCtx(), str(self.conv)), {"type": "close"})
        self.assertGreaterEqual(n["c"], 2)

    def test_commands(self):
        res = dispatch_command(self.rt, "artifacts")
        self.assertTrue(res["ok"]); self.assertIn("Antigravity artifacts (5)", res["message"])
        res = dispatch_command(self.rt, "artifacts list")
        self.assertIn("[0] doc.pdf", res["message"])
        with mock.patch("subprocess.Popen") as popen:
            res = dispatch_command(self.rt, "artifacts open notes.md")
            self.assertTrue(res["ok"]); self.assertIn("Opened notes.md", res["message"])
            popen.assert_called_once()
        res = dispatch_command(self.rt, "artifacts open nope")
        self.assertFalse(res["ok"])
        res = dispatch_command(self.rt, "artifacts open")
        self.assertFalse(res["ok"])
        res = dispatch_command(self.rt, "artifacts bogus")
        self.assertFalse(res["ok"])
        with mock.patch("subprocess.Popen") as popen:
            res = dispatch_command(self.rt, "artifacts open 0")
            self.assertTrue(res["ok"]); popen.assert_called_once()
        with mock.patch("pabp_slices.tools.artifacts.artifact_open_command", return_value=None):
            res = dispatch_command(self.rt, "artifacts open 0")
            self.assertFalse(res["ok"]); self.assertIn("path:", res["message"])
        # no active conv
        self.rt.active_conversation_id = None
        res = dispatch_command(self.rt, "artifacts")
        self.assertFalse(res["ok"]); self.assertIn("no active", res["message"])
        self.rt.active_conversation_id = "conv-1"
        # tasks
        res = dispatch_command(self.rt, "tasks")
        self.assertTrue(res["ok"]); self.assertIn("Antigravity tasks (2)", res["message"])
        res = dispatch_command(self.rt, "tasks tail 2")
        self.assertTrue(res["ok"]); self.assertIn("abcdefghij", res["tail"])
        self.assertIn("task-2", res["message"])
        self.assertFalse(dispatch_command(self.rt, "tasks tail")["ok"])
        self.assertFalse(dispatch_command(self.rt, "tasks tail 99")["ok"])
        self.assertFalse(dispatch_command(self.rt, "tasks bogus")["ok"])
        # explicit conv id argument
        self.rt.active_conversation_id = None
        res = dispatch_command(self.rt, "tasks list conv-1")
        self.assertTrue(res["ok"])
        # browser command
        res = dispatch_command(self.rt, "tasks browser conv-1", object())
        self.assertTrue(res["ok"])


if __name__ == "__main__": unittest.main()
