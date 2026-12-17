from __future__ import annotations
import json, os, tempfile, time, unittest
from pathlib import Path
from bridge_slices.tools.patch_cleanup import (ALL_SITES, ENTRY_REDIRECT, PACKAGE_NAME, PATCH_FILES, apply_patch,
    atomic_write, find_pi_root, list_sites, patch_backup_dir, patch_status, restore_patch,
    session_start_patch_action, verify_root)
from bridge_slices.tools.lean_agent import (COMPACT_RETURN_SENTENCE, DIRECT_TOOL_NAMES, LEAN_AGENT_NAME, lean_agent_body,
    lean_agent_md, stage_lean_agent_in_home)
from bridge_slices.tools.roster import (EXECUTOR_NOTICE_MAX_CHARS, SubagentRoster, detect_executor_notice,
    executor_error_message, format_subagent_roster)


def make_pi_root(root: Path, version="1.2.3", with_entry=True):
    root.mkdir(parents=True, exist_ok=True)
    (root / "package.json").write_text(json.dumps({"name": PACKAGE_NAME, "version": version}))
    dist = root / "dist"; (dist / "core" / "extensions").mkdir(parents=True)
    (dist / "core" / "agent-session.js").write_text(
        "class A {\n    getToolDefinition(name) {\n        return this._toolDefinitions.get(name)?.definition;\n    }\n}\n"
        "const o = {\n            refreshTools: () => this._refreshToolRegistry(),\n};\n")
    (dist / "core" / "extensions" / "runner.js").write_text(
        "function f(){\n        this.runtime.refreshTools = actions.refreshTools;\n}\n"
        "class R {\n    getActiveTools() {\n        this.assertActive();\n        return this.runtime.getActiveTools();\n    }\n}\n")
    (dist / "core" / "extensions" / "types.d.ts").write_text(
        "interface X {\n    getAllTools(): ToolInfo[];\n}\n")
    (dist / "core" / "extensions" / "loader.js").write_text(
        "const x = {\n        getAllTools() {\n            assertActive();\n            return runtime.getAllTools();\n        },\n};\n")
    if with_entry:
        (dist / "bundle").mkdir(parents=True)
        (dist / "bundle" / "cli.js").write_text("#!/usr/bin/env node\nimport './chunks/x.js';\n")
        os.chmod(dist / "bundle" / "cli.js", 0o755)


class PatchCleanupTest(unittest.TestCase):
    def test_verify_find_and_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "pi"; make_pi_root(root)
            self.assertEqual(verify_root(root)["version"], "1.2.3")
            old = os.environ.get("PI_PACKAGE_ROOT"); os.environ["PI_PACKAGE_ROOT"] = str(root)
            try:
                self.assertEqual(find_pi_root(skip_npm=True)["root"], str(root))
            finally:
                if old is None: os.environ.pop("PI_PACKAGE_ROOT", None)
                else: os.environ["PI_PACKAGE_ROOT"] = old
            self.assertIsNone(find_pi_root(argv=["node", str(root / "other.js")], skip_npm=True))
            st = patch_status(root=str(root), backup_base=str(Path(tmp) / "backups"))
            self.assertFalse(st["present"]); self.assertEqual(st["version"], "1.2.3")
            self.assertIn("bundle/cli.js", st["missing"])
            self.assertEqual(len(st["missing"]), len(ALL_SITES) + 1)
            self.assertEqual(len(list_sites()), 6)
            self.assertEqual(verify_root(root)[ "version"], "1.2.3")
            # pre-bundle no entry redirect -> only 6 missing
            root2 = Path(tmp) / "old"; make_pi_root(root2, with_entry=False)
            st2 = patch_status(root=str(root2), backup_base=str(Path(tmp) / "b2"))
            self.assertEqual(len(st2["missing"]), 6)
            # invalid root lacks anchor file
            (root2 / "dist" / "core" / "agent-session.js").write_text("changed")
            self.assertIsNone(verify_root(root2))

    def test_apply_idempotent_restore_and_version_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "pi"; make_pi_root(root); base = Path(tmp) / "backups"
            orig_session = (root / "dist/core/agent-session.js").read_text()
            res = apply_patch(root=str(root), backup_base=str(base))
            self.assertTrue(res["present"]); self.assertTrue(res["patched"]); self.assertFalse(res["alreadyPresent"])
            self.assertEqual(len(res["changedFiles"]), 5); self.assertTrue(Path(res["backupDir"]).joinpath("VERSION").exists())
            text = (root / "dist/core/agent-session.js").read_text()
            self.assertIn("async invokeTool(name, args = {}, options = {}) {", text)
            self.assertEqual(text.count("async invokeTool(name, args = {}, options = {}) {"), 1)
            self.assertIn("this.runtime.invokeTool", (root / "dist/core/extensions/runner.js").read_text())
            loader = (root / "dist/core/extensions/loader.js").read_text()
            self.assertIn("return runtime.invokeTool(name, args, options);", loader)
            self.assertIn("invokeTool", (root / "dist/core/extensions/types.d.ts").read_text())
            bundle = root / "dist/bundle/cli.js"
            self.assertEqual(bundle.read_text(), ENTRY_REDIRECT["content"])
            self.assertEqual(bundle.stat().st_mode & 0o777, 0o755)
            st = patch_status(root=str(root), backup_base=str(base))
            self.assertTrue(st["present"]); self.assertEqual(st["missing"], []); self.assertIn("backupDir", st)
            # idempotent
            before = (root / "dist/core/agent-session.js").read_text()
            res2 = apply_patch(root=str(root), backup_base=str(base))
            self.assertTrue(res2["present"]); self.assertFalse(res2["patched"]); self.assertTrue(res2["alreadyPresent"])
            self.assertEqual((root / "dist/core/agent-session.js").read_text(), before)
            # restore across versions refuses
            pkg = json.loads((root / "package.json").read_text()); pkg["version"] = "2.0.0"; (root / "package.json").write_text(json.dumps(pkg))
            bad = restore_patch(root=str(root), backup_base=str(base))
            self.assertFalse(bad["ok"]); self.assertIn("refusing restore", bad["reason"]); self.assertIn("2.0.0", bad["reason"])
            # restore matching version
            pkg["version"] = "1.2.3"; (root / "package.json").write_text(json.dumps(pkg))
            res = restore_patch(root=str(root), backup_base=str(base))
            self.assertTrue(res["ok"]); self.assertIn("core/agent-session.js", res["restoredFiles"])
            self.assertIn("bundle/cli.js", res["restoredFiles"])
            self.assertEqual((root / "dist/core/agent-session.js").read_text(), orig_session)
            self.assertNotIn("invokeTool", (root / "dist/bundle/cli.js").read_text())
            self.assertFalse(patch_status(root=str(root), backup_base=str(base))["present"])
            # no backup -> reason
            empty = Path(tmp) / "emptyback"
            r = restore_patch(root=str(root), backup_base=str(empty))
            self.assertFalse(r["ok"]); self.assertIn("no backup", r["reason"])
            # no root
            self.assertFalse(restore_patch(root=str(Path(tmp) / "none"), backup_base=str(base))["ok"])
            # missing anchor aborts with zero changes
            root3 = Path(tmp) / "pi3"; make_pi_root(root3)
            (root3 / "dist/core/extensions/loader.js").write_text("missing anchor")
            r3 = apply_patch(root=str(root3), backup_base=str(base / "x"))
            self.assertFalse(r3["patched"]); self.assertTrue(r3["errors"])
            self.assertNotIn("invokeTool", (root3 / "dist/core/agent-session.js").read_text())
            # atomic write preserves mode
            f = Path(tmp) / "x.sh"; f.write_text("a"); os.chmod(f, 0o751); atomic_write(f, "b")
            self.assertEqual(f.read_text(), "b"); self.assertEqual(f.stat().st_mode & 0o777, 0o751)
            # session start matrix
            self.assertEqual(session_start_patch_action(missing=False, live=True, declined=False, has_ui=False)["kind"], "proceed")
            self.assertEqual(session_start_patch_action(missing=False, live=False, declined=False, has_ui=False)["kind"], "notify-restart")
            self.assertEqual(session_start_patch_action(missing=True, live=False, declined=True, has_ui=True)["kind"], "silent")
            self.assertEqual(session_start_patch_action(missing=True, live=False, declined=False, has_ui=True)["kind"], "ask")
            self.assertEqual(session_start_patch_action(missing=True, live=False, declined=False, has_ui=False)["kind"], "headless-skip")


class LeanAgentTest(unittest.TestCase):
    def test_body_variants(self):
        base = [{"name": n} for n in DIRECT_TOOL_NAMES]
        body = lean_agent_body(base)
        self.assertIn('ServerName "pi-bridge"', body)
        self.assertIn("read, bash, edit, write, grep, find, ls", body)
        self.assertNotIn("codemode", body); self.assertNotIn(COMPACT_RETURN_SENTENCE, body)
        self.assertIn('ToolName "bridge_call_tool"', body)
        self.assertIn("ask_user_question", body)
        self.assertIn("STILL RUNNING", body)
        proxied = lean_agent_body([{"name": "read"}, {"name": "codemode", "description": "CM DESC"}])
        self.assertIn('ToolName "bridge_call_tool" with Arguments {"name":"codemode"', proxied)
        self.assertIn("CM DESC", proxied); self.assertIn(COMPACT_RETURN_SENTENCE, proxied)
        direct = lean_agent_body([{"name": "codemode"}], codemode_direct=True)
        self.assertIn('All pi tool work runs through ToolName "codemode"', direct)
        self.assertIn("Scripts run pi-side", direct); self.assertIn(COMPACT_RETURN_SENTENCE, direct)
        self.assertNotIn("Direct pi tools", direct)
        md = lean_agent_md("n", "body")
        self.assertIn("name: n", md); self.assertIn("  - name: pi-bridge", md)
        self.assertNotIn("\n  - tools:", md); self.assertIn("excludeDefaultComponents: true", md)
        self.assertTrue(md.endswith("body"))

    def test_stage_in_home_isolated(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); global_home = root / "global"
            other = global_home / "config" / "agents" / "user-agent"; other.mkdir(parents=True)
            (global_home / "config" / "agents" / LEAN_AGENT_NAME).mkdir(parents=True)
            (global_home / "config" / "agents" / LEAN_AGENT_NAME / "agent.md").write_text("GLOBAL SHOULD NOT CHANGE")
            (global_home / "config" / "agents" / "plain.txt").write_text("file ignored")
            staged = root / "staged"
            (staged / "config").mkdir(parents=True)
            (staged / "config" / "agents").symlink_to(global_home / "config" / "agents", target_is_directory=True)
            stage_lean_agent_in_home(staged_home=staged, name=LEAN_AGENT_NAME, body="LEAN BODY", gemini_home=global_home)
            agents = staged / "config" / "agents"
            self.assertFalse(agents.is_symlink()); self.assertTrue(agents.is_dir())
            self.assertTrue((agents / "user-agent").is_symlink())
            self.assertEqual((agents / "user-agent").resolve(), other.resolve())
            self.assertFalse((agents / "plain.txt").exists())
            self.assertFalse((agents / LEAN_AGENT_NAME).is_symlink())
            self.assertEqual((agents / LEAN_AGENT_NAME / "agent.md").read_text(), lean_agent_md(LEAN_AGENT_NAME, "LEAN BODY"))
            self.assertEqual((agents / LEAN_AGENT_NAME / "agent.md").stat().st_mode & 0o777, 0o600)
            self.assertEqual((global_home / "config" / "agents" / LEAN_AGENT_NAME / "agent.md").read_text(), "GLOBAL SHOULD NOT CHANGE")
            # absent global agents works
            staged2 = root / "staged2"; home2 = root / "no-global"
            stage_lean_agent_in_home(staged_home=staged2, name="pi-bridge-lean", body="B", gemini_home=home2)
            self.assertTrue((staged2 / "config/agents/pi-bridge-lean/agent.md").exists())


class RosterNoticeTest(unittest.TestCase):
    def test_roster_fold_and_format(self):
        r = SubagentRoster()
        r.fold({"kind": "tool_start", "toolCallId": "c1", "name": "invoke_subagent", "args": {"Role": "researcher", "Prompt": "find docs"}})
        r.fold({"kind": "tool_start", "stepId": 5, "name": "run_subagent", "args": {"name": "tester", "task": "run tests"}})
        r.fold({"kind": "tool_start", "toolCallId": "c3", "name": "invoke_subagent",
                "args": {"Subagents": [{"Role": "a", "Prompt": "pa"}, {"role": "b", "task": "pb"}]}})
        self.assertEqual(r.running_count(), 4)
        snap = r.snapshot()
        self.assertEqual([e["key"] for e in snap], ["t:c1", "s:5", "t:c3:0", "t:c3:1"])
        self.assertEqual(snap[0]["name"], "researcher"); self.assertEqual(snap[0]["detail"], "find docs")
        self.assertEqual(snap[2]["name"], "a"); self.assertEqual(snap[3]["name"], "b")
        acc = r.fold({"kind": "tool_start", "toolCallId": "c4", "name": "invoke_subagent", "args": {}})
        self.assertEqual(r.snapshot()[-1]["name"], "subagent")
        r.fold({"kind": "tool_start", "toolCallId": "m1", "name": "send_message", "args": {"name": "researcher", "message": "hi"}})
        self.assertEqual(r.snapshot()[0]["messages"], 1)
        r.fold({"kind": "tool_done", "stepId": 5})
        self.assertEqual(r.snapshot()[1]["status"], "done")
        r.fold({"kind": "tool_error", "toolCallId": "c1", "message": "boom " + "x" * 200})
        self.assertEqual(r.snapshot()[0]["status"], "error"); self.assertLessEqual(len(r.snapshot()[0]["error"]), 121)
        r.fold({"kind": "tool_start", "toolCallId": "k1", "name": "manage_subagents", "args": {"action": "kill"}})
        self.assertEqual([e["status"] for e in r.snapshot()[2:5]], ["killed", "killed", "killed"])
        self.assertEqual(r.running_count(), 0)
        r.fold({"type": "tool_done", "toolCallId": "c4"})
        self.assertEqual(r.snapshot()[4]["status"], "killed")
        r.fold({"type": "tool_done"})
        self.assertEqual(r.running_count(), 0)
        r.fold(bad := "not a dict") if False else None
        r.fold({"kind": "unknown"}); r.fold({"kind": "tool_start", "toolCallId": "x", "name": "read"})
        text = format_subagent_roster(r.snapshot(), now_ms=r.snapshot()[0]["spawnedAtMs"] + 65000)
        self.assertIn("antigravity subagents: 5 tracked", text); self.assertIn("1m05s", text)
        self.assertIn("1 msg", text); self.assertIn("error: boom", text)
        empty = format_subagent_roster([], now_ms=0)
        self.assertEqual(empty, "antigravity subagents: 0 tracked, 0 running")

    def test_executor_notice(self):
        self.assertTrue(detect_executor_notice("⚠ agent executor error: boom"))
        self.assertTrue(detect_executor_notice("  ⚠ RESOURCE_EXHAUSTED (code 429): quota"))
        self.assertTrue(detect_executor_notice("⚠ INTERNAL (code 500): oops"))
        self.assertFalse(detect_executor_notice("⚠ insufficient_quota: x"))
        self.assertFalse(detect_executor_notice("normal prose ⚠ agent executor error: x"))
        self.assertFalse(detect_executor_notice(""))
        self.assertFalse(detect_executor_notice("⚠ agent executor error: " + "x" * EXECUTOR_NOTICE_MAX_CHARS))
        self.assertIn("Antigravity backend failed transiently", executor_error_message())


if __name__ == "__main__": unittest.main()
