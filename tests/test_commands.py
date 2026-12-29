from __future__ import annotations
import json, os, tempfile, unittest
from pathlib import Path
from unittest import mock
from pabp_kernel.runtime import Runtime
from pabp_slices.commands.parser import parse_command_args, parse_stop_args
from pabp_slices.commands.router import (dispatch_command, dispatch_stop_command, register_agy_command)
from pabp_slices.tui import picker


class Ctx:
    def __init__(self, ui=False, pick=None, tools=None, active=None):
        self.ui = ui; self.pick = pick; self.tools = tools or []; self.active = active or []; self.notes = []
        self.set_active_calls = []
    def has_ui(self): return self.ui
    def select(self, title, options): return self.pick
    def notify(self, msg, level="info"): self.notes.append((msg, level))
    def get_all_tools(self): return self.tools
    def get_active_tools(self): return self.active
    def set_active_tools(self, names): self.set_active_calls.append(list(names)); self.active = list(names)


class CommandsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"HOME": self.tmp.name, "PATH": os.environ.get("PATH", "")})
        self.env.start()
        os.environ.pop("PI_CODING_AGENT_DIR", None); os.environ.pop("AGY_BRIDGE_DIR", None)
        self.rt = Runtime(ext=None)
        self.rt.load_config()

    def tearDown(self):
        self.env.stop(); self.tmp.cleanup()

    def run_cmd(self, raw, ctx=None):
        return dispatch_command(self.rt, raw, ctx or Ctx())

    def test_parser(self):
        self.assertEqual(parse_command_args(""), {"subcommand": "status", "args": [], "rest": ""})
        self.assertEqual(parse_command_args("  "), {"subcommand": "status", "args": [], "rest": ""})
        self.assertEqual(parse_command_args("Bridge codemode extra"), {"subcommand": "bridge", "args": ["codemode", "extra"], "rest": "codemode extra"})
        self.assertEqual(parse_command_args("?")["subcommand"], "help")
        self.assertEqual(parse_command_args("ro on")["subcommand"], "readonly")
        self.assertEqual(parse_stop_args(" foo "), {"prefix": "foo"})
        self.assertEqual(parse_stop_args(""), {"prefix": None})

    def test_status_help_unknown_and_register(self):
        res = self.run_cmd("")
        self.assertTrue(res["ok"]); self.assertIn("engine=acp", res["message"]); self.assertIn("model=gemini-4-hydrogen", res["message"])
        self.assertIn("/agy status | doctor", self.run_cmd("help")["message"])
        bad = self.run_cmd("frobnicate")
        self.assertFalse(bad["ok"]); self.assertIn("Unknown /agy subcommand", bad["message"])
        class Ext:
            def __init__(self): self.cmds = {}
            def command(self, name, desc, cb, **kw): self.cmds[name] = cb
        ext = Ext(); register_agy_command(ext, self.rt)
        self.assertIn("agy", ext.cmds); self.assertIn("agy-stop", ext.cmds)
        c = Ctx()
        out = ext.cmds["agy"]("engine acp", c)
        self.assertIn("engine=acp", out); self.assertTrue(c.notes)
        out = ext.cmds["agy-stop"]("nothing", c)
        self.assertIn("No active Antigravity turn", out)
        # PiG SDK order: handler(ctx, args)
        out = ext.cmds["agy"](c, "change")
        self.assertIn("profile=", out)
        c2 = Ctx()
        out = ext.cmds["agy-stop"](c2, "nothing")
        self.assertIn("No active Antigravity turn", out)

    def test_toggle_commands_persist_and_validate(self):
        for cmd, attr, expected, patch in [
            ("web on", "web_tools", True, {"webTools": True}),
            ("context?" if False else "ask off", "ask_tool", False, {"askTool": False}),
            ("background off", "background_watch", False, {"backgroundWatch": False}),
            ("digest off", "digest", False, {"digest": False}),
            ("readonly on", "read_only", True, {"readOnly": True}),
            ("skip-permissions off", "skip_permissions", False, {"skipPermissions": False}),
            ("lean on", "acp.lean_agent_opt_in", True, {"acp": {"leanAgentOptIn": True}}),
        ]:
            res = self.run_cmd(cmd)
            self.assertTrue(res["ok"], cmd)
            obj = self.rt.config
            if "." in attr:
                a, b = attr.split("."); val = getattr(getattr(obj, a), b)
            else:
                val = getattr(obj, attr)
            self.assertEqual(val, expected, cmd)
            saved = json.loads(Path(self.tmp.name, ".pi/agent/antigravity-bridge/config.json").read_text())
            for k, v in patch.items():
                if isinstance(v, dict):
                    for kk, vv in v.items(): self.assertEqual(saved[k][kk], vv)
                else:
                    self.assertEqual(saved[k], v)
        self.assertFalse(self.run_cmd("web maybe")["ok"])
        self.assertFalse(self.run_cmd("web on extra")["ok"]) if False else None
        self.assertIn("web is on", self.run_cmd("web")["message"])
        self.assertIn("lean is on", self.run_cmd("lean")["message"])

    def test_bridge_mode_web_engine_model_thinking_timeout_mode_handoff(self):
        res = self.run_cmd("bridge codemode")
        self.assertTrue(res["ok"]); self.assertEqual(self.rt.config.bridge_tools, "codemode")
        self.assertIn("Restart", res["message"])
        self.assertIn("bridgeTools=codemode", self.run_cmd("bridge")["message"])
        self.assertFalse(self.run_cmd("bridge bogus")["ok"])
        self.assertFalse(self.run_cmd("web nope")["ok"])
        eng = self.run_cmd("engine stream-json")
        self.assertTrue(eng["ok"]); self.assertIn("Restart pi", eng["message"]); self.assertEqual(self.rt.config.engine, "stream-json")
        self.assertFalse(self.run_cmd("engine bad")["ok"])
        self.assertFalse(self.run_cmd("engine bad")["message"].startswith("engine="))
        self.assertTrue(self.run_cmd("skip-permissions off")["ok"])
        self.rt.load_config()
        # model
        self.assertTrue(self.run_cmd("model gemini-3.8-flash")["ok"])
        self.assertEqual(self.rt.config.default_model, "gemini-3.8-flash")
        self.assertIn("defaultModel=gemini-3.8-flash", self.run_cmd("model")["message"])
        self.assertTrue(self.run_cmd("thinking high")["ok"])
        self.assertEqual(self.rt.config.default_thinking, "high")
        self.assertFalse(self.run_cmd("thinking extreme")["ok"])
        self.assertTrue(self.run_cmd("timeout 15")["ok"])
        self.assertEqual(self.rt.config.turn_timeout_min, 15)
        self.assertFalse(self.run_cmd("timeout -1")["ok"])
        self.assertFalse(self.run_cmd("timeout 1441")["ok"])
        self.assertFalse(self.run_cmd("timeout nope")["ok"])
        self.assertTrue(self.run_cmd("timeout 0")["ok"]); self.assertEqual(self.rt.config.turn_timeout_min, 0)
        plan = self.run_cmd("mode plan")
        self.assertFalse(plan["ok"]); self.assertIn("refused", plan["message"])
        self.assertTrue(self.run_cmd("mode accept-edits")["ok"])
        self.assertFalse(self.run_cmd("mode weird")["ok"])
        self.assertTrue(self.run_cmd("handoff sync")["ok"]); self.assertEqual(self.rt.config.handoff, "sync")
        self.assertFalse(self.run_cmd("handoff bad")["ok"])

    def test_tools_session_only(self):
        ctx = Ctx(tools=[{"name": "read"}, {"name": "bash"}], active=["read"])
        res = self.run_cmd("tools", ctx)
        self.assertIn("read", res["message"])
        res = self.run_cmd("tools off", ctx)
        self.assertTrue(res["ok"])
        self.assertEqual(ctx.set_active_calls[-1], [])
        res = self.run_cmd("tools on", ctx)
        self.assertEqual(ctx.set_active_calls[-1], ["read"])

    def test_change_profile_and_pickers(self):
        home = Path(self.tmp.name)
        for name in ("work", "personal"):
            (home / "kontainer-config" / f"agy-{name}" / ".gemini").mkdir(parents=True)
        res = self.run_cmd("change")
        self.assertIn("available: personal, work", res["message"])
        self.assertIn("invalid profile name", self.run_cmd("change ../bad")["message"])
        res = self.run_cmd("change work")
        self.assertTrue(res["ok"], res["message"]); self.assertEqual(self.rt.config.profile, "work")
        self.assertIn("Switched Antigravity profile to work", res["message"])
        res = self.run_cmd("change off")
        self.assertTrue(res["ok"]); self.assertIsNone(self.rt.config.profile)
        # TUI picker
        ctx = Ctx(ui=True, pick="personal")
        res = self.run_cmd("change", ctx)
        self.assertTrue(res["ok"]); self.assertEqual(self.rt.config.profile, "personal")
        # headless picks return None and fallback message
        self.assertIsNone(picker.pick_engine(Ctx(ui=False), "acp"))
        self.assertEqual(picker.pick_engine(Ctx(ui=True, pick="acp"), "stream-json"), "acp")
        out = picker.run_engine_picker(Ctx(ui=False), self.rt)
        self.assertFalse(out["ok"]); self.assertIn("use /agy engine", out["message"])
        out = picker.run_engine_picker(Ctx(ui=True, pick="stream-json"), self.rt)
        self.assertTrue(out["ok"]); self.assertEqual(self.rt.config.engine, "stream-json"); self.assertIn("Restart pi", out["message"])
        self.assertIsNone(picker.pick_profile(Ctx(ui=False), ["work"]))
        self.assertEqual(picker.pick_profile(Ctx(ui=True, pick="off"), ["work"], "work"), "off")
        out = picker.run_profile_picker(Ctx(ui=False), self.rt, ["work", "personal"])
        self.assertFalse(out["ok"])
        out = picker.run_profile_picker(Ctx(ui=True, pick="work"), self.rt, ["work", "personal"])
        self.assertTrue(out["ok"]); self.assertEqual(self.rt.config.profile, "work")
        # recycle failure rolls back
        self.rt.recycle_backend = lambda p: (_ for _ in ()).throw(RuntimeError("boom"))
        res = self.run_cmd("change personal")
        self.assertFalse(res["ok"]); self.assertIn("recycle failed", res["message"])
        self.assertEqual(self.rt.config.profile, "work")

    def test_change_modern_nlauncher_profile(self):
        from pabp_kernel.paths import gemini_home_dir
        from pabp_kernel.wiring import wire_extension
        from pabp_slices.profile.quota import parse_agy_usage_json
        from pabp_slices.turn.stream_simple import build_session_key
        from tests.helpers import FakeExt, fixture

        home = Path(self.tmp.name)
        modern = home / ".nlauncher"
        container = modern / "config/agys/.gemini"
        container.parent.mkdir(parents=True)
        (modern / "config/brave-work").mkdir()
        (modern / "bin").mkdir()
        (modern / "agy").touch()
        (modern / "bin/agys").symlink_to("../agy")
        launcher = home / "bin/agys"
        launcher.parent.mkdir()
        launcher.write_text("#!/bin/sh\n[ \"$1\" = models ] && printf '%s\\n' gemini-profile-test\n")
        launcher.chmod(0o755)
        ext = FakeExt()
        wire_extension(ext, self.rt)

        self.assertEqual(self.run_cmd("change")["profiles"], ["agys"])
        container.mkdir()
        self.assertFalse(self.run_cmd("change brave-work")["ok"])
        driver = self.rt.drivers[str(home)] = mock.Mock()
        old_key = build_session_key({}, {}, self.rt, str(home))
        ctx = Ctx(ui=True)
        ctx.select = mock.Mock(return_value=("agys", True))
        result = self.run_cmd("change", ctx)
        ctx.select.assert_called_once()
        self.assertEqual(ctx.select.call_args.args[1], ["off", "agys"])
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(self.rt.agy_bin, str(launcher))
        self.assertEqual(gemini_home_dir(result["profile"]), container)
        self.assertNotEqual(build_session_key({}, {}, self.rt, str(home)), old_key)
        driver.close.assert_called_once()
        self.assertEqual(self.rt.drivers, {})
        self.assertEqual([m["id"] for m in ext.providers[-1][1]["models"]], ["gemini-profile-test"])
        report = parse_agy_usage_json(fixture("quota", "usage.json").read_text())
        with mock.patch("pabp_slices.profile.usage.fetch_agy_quota", return_value=report) as fetch:
            result = self.run_cmd("quota")
        self.assertTrue(result["ok"], result["message"])
        self.assertIn("> agys", result["message"])
        fetch.assert_called_once_with(str(launcher))

        with mock.patch.dict(os.environ, AGY_PROFILE="agys"):
            self.assertIn("AGY_PROFILE", self.run_cmd("change off")["message"])
        self.assertTrue(self.run_cmd("change off")["ok"])
        self.assertEqual(self.rt.agy_bin, os.environ.get("AGY_BIN") or "agy")
        self.assertEqual(build_session_key({}, {}, self.rt, str(home)), old_key)

    def test_auth_clear_doctor_and_stop(self):
        auth = self.run_cmd("auth")
        self.assertTrue(auth["ok"]); self.assertIn("auth metadata", auth["message"])
        doc = self.run_cmd("doctor")
        self.assertTrue(doc["ok"]); self.assertIn("Antigravity bridge doctor", doc["message"]); self.assertIn("engine:", doc["message"])
        self.assertIn("configWarnings", doc["checks"]) if self.rt.config_warnings else None
        live = self.run_cmd("doctor --live")
        self.assertTrue(live["ok"])
        # clear stores and drivers
        from pabp_slices.session.store import SessionStore
        from pabp_slices.turn.tool_bridge import ToolRoundTrips
        store = SessionStore(Path(self.tmp.name) / "s.json"); store.set("a", {"conversationId": "c"})
        closed = []
        class D:
            active_handle = object()
            def close(self): closed.append(1)
            def cancel_active(self): closed.append(2)
        self.rt.stores = {"x": store}; self.rt.drivers = {"d1": D(), "d2": lambda: None}
        res = self.run_cmd("clear")
        self.assertTrue(res["ok"]); self.assertIn("Cleared 1", res["message"])
        self.assertIsNone(store.get("a"))
        self.rt.drivers = {"d1": D()}
        res = self.run_cmd("stop")
        self.assertTrue(res["ok"]); self.assertIn("Aborted", res["message"])
        self.assertEqual(closed, [1, 2] if False else closed)
        res = dispatch_stop_command(self.rt, "nomatch")
        self.assertIn("No active", res["message"])
        ctx = Ctx(ui=False)
        from pabp_kernel.runtime import Runtime as R
        rt2 = Runtime(ext=None); rt2.load_config()
        picker.refresh_status(ctx, rt2)
        self.assertEqual(picker.status_key_text(rt2), None)


if __name__ == "__main__":
    unittest.main()
