from __future__ import annotations
import json, os, tempfile, time, unittest
from pathlib import Path
from bridge_slices.approval.detect import KNOWN_GATE_PACKAGES, detect_permission_gate_extensions, resolve_gate_mode
from bridge_slices.approval.gate import (GATE_MARKER, MARKER_FIELDS, TicketRegistry, create_shadow_tool, make_gate_policy,
    map_native_to_shadow, strip_marker_fields, with_gate_marker_schema)
from bridge_slices.approval.hook import (GATED_AGY_TOOLS, GATED_AGY_TOOL_SET, GATE_GROUP_PREFIX, HOOK_GROUP, build_gate_group,
    gate_group_key, gate_group_pid, gate_hooks_staged, hook_script_source, merge_gate_group_into_acp_home, pid_alive,
    remove_gate_hooks, stage_gate_hooks, staged_timeout_seconds, sweep_workspace_gate_groups)


class ApprovalTest(unittest.TestCase):
    def test_detection_settings_markers_and_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); home = root / "home"; agent = home / ".pi" / "agent"; agent.mkdir(parents=True)
            cwd = root / "proj"; (cwd / ".pi").mkdir(parents=True)
            self.assertEqual(detect_permission_gate_extensions(home=home, cwd=cwd, agent_dir=agent), [])
            (agent / "settings.json").write_text(json.dumps({"packages": ["npm:@xzzpig/pi-permission-system@1.2.3", "npm:pi-permission-system-clone"]}))
            hits = detect_permission_gate_extensions(home=home, cwd=cwd, agent_dir=agent)
            self.assertEqual([h["name"] for h in hits], ["@xzzpig/pi-permission-system"])
            self.assertIn("settings:", hits[0]["evidence"])
            # markers
            agent2 = root / "a2"; agent2.mkdir()
            (agent2 / "pi-permissions.jsonc").write_text("{}")
            (home / ".pi" / "agent" / "extensions").mkdir(parents=True, exist_ok=True)
            (home / ".pi" / "agent" / "extensions" / "permissions.json").write_text("{}")
            hits = detect_permission_gate_extensions(home=home, cwd=cwd, agent_dir=agent2, settings_files=[])
            names = [h["name"] for h in hits]
            self.assertIn("@monroewilliams/pi-permission-system", names)
            self.assertIn("@rhedbull/pi-permissions", names)
            self.assertTrue(all(h["evidence"].startswith("config:") for h in hits))
            self.assertEqual(resolve_gate_mode("auto", []), "off")
            self.assertEqual(resolve_gate_mode("auto", hits), "shadow")
            self.assertEqual(resolve_gate_mode("dedicated", []), "dedicated")
            self.assertEqual(resolve_gate_mode("off", hits), "off")
            self.assertIn("pi-permission-modes", KNOWN_GATE_PACKAGES)

    def test_markers_mapping_and_ticket_policy(self):
        schema = with_gate_marker_schema({"type": "object", "properties": {"cmd": {"type": "string"}}})
        self.assertIn(GATE_MARKER, schema["properties"]); self.assertIn("__agyTicket", schema["properties"])
        stripped = strip_marker_fields({"cmd": "ls", GATE_MARKER: True, "__agyTicket": "t", "__agyTool": "run_command", "x": 1})
        self.assertEqual(stripped, {"cmd": "ls", "x": 1})
        self.assertEqual(map_native_to_shadow("run_command", {"CommandLine": "echo hi", "Cwd": "/w"}),
                         {"shadow": "bash", "input": {"command": "echo hi", "cwd": "/w"}})
        self.assertEqual(map_native_to_shadow("write_file", {"TargetFile": " a.txt ", "Content": "x"})["input"],
                         {"path": "a.txt", "content": "x"})
        e = map_native_to_shadow("edit_file", {"TargetFile": "a", "SearchText": "old", "Replacement": "new"})
        self.assertEqual(e["input"]["edits"], [{"oldText": "old", "newText": "new"}])
        m = map_native_to_shadow("multi_replace_file_content", {"TargetFile": "a", "ReplacementChunks": [{"Target": "o", "Replacement": "n"}]})
        self.assertEqual(m["shadow"], "edit"); self.assertEqual(m["input"]["edits"][0]["newText"], "n")
        self.assertIsNone(map_native_to_shadow("write_file", {"Content": "x"}))
        self.assertIsNone(map_native_to_shadow("multi_replace_file_content", {"TargetFile": "a", "ReplacementChunks": []}))
        self.assertIsNone(map_native_to_shadow("read_file", {"Path": "a"}))
        reg = TicketRegistry()
        self.assertTrue(reg.verify(reg.issue())); self.assertFalse(reg.verify("nope"))
        t = reg.issue(); reg.revoke(t); self.assertFalse(reg.verify(t))
        # shadow no marker delegates to base
        called = []
        base = {"name": "bash", "parameters": {"type": "object", "properties": {}},
                "execute": lambda tid, p, s=None, u=None, c=None: called.append(p) or {"content": []}}
        shadow = create_shadow_tool(base, lambda call: {"allow": False}, verify_ticket=reg.verify)
        shadow["execute"]("id", {"command": "ls", GATE_MARKER: False})
        self.assertEqual(called, [{"command": "ls"}])
        # marker with unverified ticket throws
        with self.assertRaises(RuntimeError): shadow["execute"]("id", {"command": "ls", GATE_MARKER: True, "__agyTicket": "bad"})
        ticket = reg.issue(); allowed_calls = []
        ok_policy = lambda call: allowed_calls.append(call) or {"allow": True}
        shadow2 = create_shadow_tool(base, ok_policy, verify_ticket=reg.verify)
        res = shadow2["execute"]("id", {"command": "ls", GATE_MARKER: True, "__agyTicket": ticket, "__agyTool": "run_command", "command": "ls"})
        self.assertEqual(res["details"], {"gate": "allow", "native": "run_command"})
        self.assertEqual(allowed_calls[0]["tool"], "run_command")
        deny = create_shadow_tool(base, lambda c: {"allow": False, "reason": "no"}, verify_ticket=reg.verify)
        with self.assertRaises(RuntimeError):
            deny["execute"]("id", {"command": "ls", GATE_MARKER: True, "__agyTicket": reg.issue()})
        # policy modes
        p_allow = make_gate_policy("allow")({"tool": "x"}); self.assertTrue(p_allow["allow"])
        self.assertFalse(make_gate_policy("deny")( {"tool": "x"})["allow"])
        self.assertFalse(make_gate_policy("ask", confirm=lambda c: True, has_ui=lambda: False)({"tool": "x"})["allow"])
        self.assertTrue(make_gate_policy("ask", confirm=lambda c: True, has_ui=lambda: True)({"tool": "x"})["allow"])
        self.assertFalse(make_gate_policy("ask", confirm=lambda c: False, has_ui=lambda: True)({"tool": "x"})["allow"])
        def boom(c): raise ValueError("bad")
        self.assertIn("policy failed", make_gate_policy("ask", confirm=boom, has_ui=lambda: True)({"tool": "x"})["reason"])
        caller = create_shadow_tool(base, lambda c: {"allow": True}, verify_ticket=reg.verify)
        with self.assertRaises(RuntimeError): caller["execute"]("id", {"command": "ls", GATE_MARKER: True, "__agyTicket": reg.issue()}, signal_obj=lambda: True)

    def test_hook_script_staging_merge_and_sweep(self):
        self.assertIn("run_command", GATED_AGY_TOOL_SET); self.assertEqual(len(GATED_AGY_TOOL_SET), 7)
        self.assertEqual(staged_timeout_seconds(480000), 540)
        self.assertEqual(staged_timeout_seconds(1000), 61)
        self.assertEqual(staged_timeout_seconds(0), 60)
        script = hook_script_source(port=1234, token="secret-token", deadline_ms=5000)
        self.assertIn("PORT = 1234", script); self.assertIn("DEADLINE_MS = 5000", script)
        compile(script, "hook.py", "exec")
        g = build_gate_group(port=1234, token="t", script_path="/x/approval-hook-1.py", park_budget_ms=480000)
        self.assertTrue(g["enabled"]); self.assertEqual(g["PreToolUse"][0]["matcher"], GATED_AGY_TOOLS)
        self.assertIn("approval-hook-1.py", g["PreToolUse"][0]["hooks"][0]["command"])
        self.assertEqual(gate_group_pid({"k": {"cmd": "/x/approval-hook-42.py"}}), 42)
        self.assertIsNone(gate_group_pid({"k": {"cmd": "other"}}))
        self.assertTrue(pid_alive(os.getpid())); self.assertFalse(pid_alive(999999999))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); d = root / "pid-dir"
            self.assertFalse(gate_hooks_staged(d))
            opts = {"port": 5555, "token": "tok", "script_path": "/tmp/approval-hook-1.py", "park_budget_ms": 480000}
            r = stage_gate_hooks(d, opts); self.assertTrue(r["wrote"]); self.assertTrue(gate_hooks_staged(d))
            file = d / ".agents" / "hooks.json"
            self.assertEqual(file.stat().st_mode & 0o777, 0o600)
            self.assertIn(gate_group_key(), json.loads(file.read_text()))
            self.assertFalse(stage_gate_hooks(d, opts)["wrote"])
            # merge into staged home preserving foreign
            home = root / "home"; hooks = home / "config" / "hooks.json"; hooks.parent.mkdir(parents=True)
            hooks.write_text(json.dumps({"foreign": {"x": 1}}))
            m = merge_gate_group_into_acp_home(home, d); self.assertTrue(m["wrote"])
            merged = json.loads(hooks.read_text()); self.assertIn("foreign", merged); self.assertIn(gate_group_key(), merged)
            self.assertTrue(remove_gate_hooks(d)["wrote"]); self.assertFalse(remove_gate_hooks(d)["wrote"])
            self.assertFalse(merge_gate_group_into_acp_home(home, d)["wrote"])
            # corrupted source w/o our group fails closed
            file.parent.mkdir(parents=True, exist_ok=True); file.write_text(json.dumps({"other": {}}))
            with self.assertRaises(RuntimeError): merge_gate_group_into_acp_home(home, d)
            file.write_text("{bad")
            with self.assertRaises(RuntimeError): merge_gate_group_into_acp_home(home, d)
            # sweep workspace
            ws = root / "ws"; ws_hooks = ws / ".agents" / "hooks.json"; ws_hooks.parent.mkdir(parents=True)
            ws_hooks.write_text(json.dumps({
                GATE_GROUP_PREFIX + "-999999999": {"cmd": "node /x/approval-hook-999999999.js"},
                GATE_GROUP_PREFIX + "-live": {"cmd": f"node /x/approval-hook-{os.getpid()}.js"},
                "foreign": {"cmd": "x"}, "no-pid": {"cmd": "x"},
            }))
            self.assertEqual(sweep_workspace_gate_groups(ws), 1)
            left = json.loads(ws_hooks.read_text())
            self.assertNotIn(GATE_GROUP_PREFIX + "-999999999", left)
            self.assertIn(GATE_GROUP_PREFIX + "-live", left); self.assertIn("foreign", left); self.assertIn("no-pid", left)
            sym = root / "ws2"; (sym / ".agents").mkdir(parents=True)
            (sym / ".agents" / "hooks.json").symlink_to(ws_hooks)
            self.assertEqual(sweep_workspace_gate_groups(sym), 0)


if __name__ == "__main__": unittest.main()
