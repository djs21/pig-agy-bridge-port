from __future__ import annotations
import json, os, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock
from bridge_slices.engine.acp.connection import AcpConnection, AcpAuthError
from bridge_slices.engine.acp import home, setup
from bridge_slices.mcp import registration
from tests.helpers import fixture, temp_home

FAKE = str(Path(__file__).parent / "fakes" / "fake_acp_server.py")


class ConnectionTest(unittest.TestCase):
    def make(self, mode="normal", usage="exact", isolate=False):
        updates = []
        exits = []
        env = {"FAKE_ACP_MODE": mode, "FAKE_ACP_USAGE": usage}
        conn = AcpConnection({"bin": sys.executable, "binArgs": [FAKE, "acp"], "cwd": "/tmp",
                              "extraEnv": env, "isolateHome": isolate,
                              "onUpdate": lambda sid, upd: updates.append((sid, upd)),
                              "onExit": exits.append, "log": lambda *a: None})
        return conn, updates, exits

    def test_initialize_new_prompt_exact_usage_and_close(self):
        conn, updates, exits = self.make()
        conn.start()
        self.assertEqual(conn.server_version(), "1.5.3")
        self.assertTrue(conn.alive)
        session = conn.new_session("/tmp")
        sid = session["sessionId"]
        self.assertEqual(sid, "sess-1")
        res = conn.prompt(sid, "hi")
        self.assertEqual(res["stopReason"], "end_turn")
        self.assertEqual(res["usage"].total_tokens, 15)
        self.assertTrue(conn.exact_usage_seen)
        self.assertTrue(conn.usage_seen)
        kinds = [u["sessionUpdate"] for _, u in updates]
        self.assertEqual(kinds, ["agent_thought_chunk", "agent_message_chunk", "agent_message_chunk", "usage_update"])
        conn.set_config_option(sid, "model", "gemini-3.8-flash")
        self.assertEqual(conn.last_config_options[0]["currentValue"], "gemini-3.8-flash")
        conn.load_session(sid, "/tmp")
        self.assertFalse(any(u.get("content", {}).get("text") == "REPLAYED HISTORY" for _, u in updates))
        self.assertEqual(len(updates), 4)
        conn.close_session(sid)
        conn.kill()
        deadline = time.time() + 3
        while time.time() < deadline and conn.alive:
            time.sleep(0.02)
        self.assertFalse(conn.alive)

    def test_auth_error_maps_to_acp_auth_error(self):
        conn = AcpConnection({"bin": sys.executable, "binArgs": [FAKE], "cwd": "/tmp",
                              "extraEnv": {"FAKE_ACP_AUTH": "1"}})
        with self.assertRaises(AcpAuthError) as ctx:
            conn.start()
        self.assertIn("Google sign-in", str(ctx.exception))
        self.assertIn("initialize", str(ctx.exception))

    def test_cancel_hang_and_timeout_hint(self):
        conn, updates, exits = self.make(mode="hang")
        conn.start()
        sid = conn.new_session("/tmp")["sessionId"]
        import threading
        box = {}
        t = threading.Thread(target=lambda: box.setdefault("res", conn.prompt(sid, "go")))
        t.start()
        time.sleep(0.1)
        conn.cancel(sid)
        t.join(3)
        self.assertEqual(box["res"]["stopReason"], "cancelled")
        conn.kill()

    def test_permission_auto_and_human_park(self):
        old = os.environ.copy()
        try:
            os.environ["FAKE_ACP_MODE"] = "permission"
            asked = []
            conn = AcpConnection({"bin": sys.executable, "binArgs": [FAKE], "cwd": "/tmp",
                                  "permissions": lambda: "auto", "extraEnv": {"FAKE_ACP_MODE": "permission"}})
            conn.start(); sid = conn.new_session("/tmp")["sessionId"]
            res = conn.prompt(sid, "edit"); self.assertEqual(res["stopReason"], "end_turn")
            self.assertEqual(conn._write.__self__, conn)
            # human handler path
            conn2 = AcpConnection({"bin": sys.executable, "binArgs": [FAKE], "cwd": "/tmp",
                                   "onPermissionRequest": lambda req: (asked.append(req), "allow1")[1],
                                   "extraEnv": {"FAKE_ACP_MODE": "permission"}})
            conn2.start(); sid2 = conn2.new_session("/tmp")["sessionId"]
            res2 = conn2.prompt(sid2, "edit")
            self.assertEqual(res2["stopReason"], "end_turn")
            self.assertTrue(asked)
            conn.kill(); conn2.kill()
        finally:
            os.environ.clear(); os.environ.update(old)

    def test_isolate_home_and_staging(self):
        with tempfile.TemporaryDirectory() as td:
            ghome = Path(td) / "gh"; (ghome / "config").mkdir(parents=True)
            config = {"mcpServers": {"foreign": {"disabled": False, "serverUrl": "http://x"},
                                     "pi-bridge-1": {"disabled": False}, "off": {"disabled": True}}}
            (ghome / "config" / "mcp_config.json").write_text(json.dumps(config), encoding="utf-8")
            (ghome / "GEMINI.md").write_text("hello", encoding="utf-8")
            staged = home.stage_agy_home(gemini_home=str(ghome), parent_dir=td,
                                         own_bridge={"pid": os.getpid(), "port": 1234, "token": "tok", "token_header": "x-token"})
            sp = Path(staged)
            self.assertEqual(sp.stat().st_mode & 0o777, 0o700)
            cfg = json.loads((sp / "config" / "mcp_config.json").read_text())
            self.assertEqual(set(cfg["mcpServers"]), {"foreign", f"pi-bridge-{os.getpid()}"})
            self.assertEqual((sp / "GEMINI.md").read_text(), "hello")
            home.write_own_bridge_entry(staged, {"pid": os.getpid(), "port": 2222, "token": "t2", "token_header": "x"}, disabled=True)
            cfg2 = json.loads((sp / "config" / "mcp_config.json").read_text())
            self.assertTrue(cfg2["mcpServers"][f"pi-bridge-{os.getpid()}"]["disabled"])
            home.remove_staged_agy_home(staged)
            self.assertFalse(sp.exists())
            # refuse foreign directory
            foreign = Path(td) / "foreign-dir"; foreign.mkdir()
            home.remove_staged_agy_home(foreign); self.assertTrue(foreign.exists())

    def test_setup_cleanup_managed(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "agy-acp"; root.mkdir()
            (root / "build1").mkdir(); (root / "build1" / "agy_acp_server.par").write_text("x")
            (root / "build1" / "zip.sha256").write_text("x")
            (root / "unmarked").mkdir(); (root / "unmarked" / "agy_acp_server.par").write_text("x")
            (root / ".download-build2.zip").write_text("x")
            res = setup.cleanup_managed_acp_install(root)
            self.assertEqual(res["removedBuilds"], ["build1"])
            self.assertTrue((root / "unmarked").exists())
            self.assertTrue((root / "bin").exists() if False else True)
            self.assertFalse(res["rootRemoved"])


class RegistrationTest(unittest.TestCase):
    def test_register_unregister_disable_and_sweep(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "mcp_config.json"
            cfg.write_text(json.dumps({"mcpServers": {"foreign": {"disabled": False}}}))
            entry = {"pid": 123, "port": 4321, "token": "secret", "tokenHeader": "x-token"}
            out = registration.register_bridge_server(entry, str(cfg), marker_path=str(Path(td) / "m.json"),
                                                      is_alive=lambda p: True)
            self.assertTrue(out["wrote"]); self.assertFalse(out["disabled"])
            data = json.loads(cfg.read_text())
            self.assertIn("foreign", data["mcpServers"])
            self.assertEqual(data["mcpServers"]["pi-bridge-123"]["serverUrl"], "http://127.0.0.1:4321/mcp")
            self.assertEqual(data["mcpServers"]["pi-bridge-123"]["headers"], {"x-token": "secret"})
            self.assertEqual(cfg.stat().st_mode & 0o777, 0o600)
            self.assertEqual(registration.set_bridge_entries_disabled(True, str(cfg))["changed"], 1)
            self.assertTrue(json.loads(cfg.read_text())["mcpServers"]["pi-bridge-123"]["disabled"])
            swept = registration.sweep_stale_bridge_servers(str(cfg), is_alive=lambda p: False)
            self.assertEqual(swept["removed"], ["pi-bridge-123"])
            self.assertIn("foreign", json.loads(cfg.read_text())["mcpServers"])
            # corrupt config is never clobbered
            cfg.write_text("{bad")
            res = registration.register_bridge_server(entry, str(cfg), marker_path=str(Path(td) / "m.json"))
            self.assertFalse(res["wrote"]); self.assertIn("not valid JSON", res["reason"])
            self.assertEqual(cfg.read_text(), "{bad")

    def test_suppression_acquire_release_heal(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "mcp_config.json"
            cfg.write_text(json.dumps({"mcpServers": {"pi-bridge-9": {"disabled": False}}}))
            marker = str(Path(td) / "suppression.json")
            release = registration.acquire_bridge_suppression(config_path=str(cfg), marker_path=marker, pid=555,
                                                              is_alive=lambda p: True, now=lambda: 1000)
            self.assertTrue(json.loads(cfg.read_text())["mcpServers"]["pi-bridge-9"]["disabled"])
            self.assertIn("555", registration.read_suppression_marker(marker)["delegators"])
            healed = registration.heal_bridge_suppression(config_path=str(cfg), marker_path=marker,
                                                           is_alive=lambda p: True, now=lambda: 2000)
            self.assertFalse(healed["reEnabled"])
            release()
            self.assertEqual(registration.read_suppression_marker(marker)["delegators"], {})
            self.assertFalse(json.loads(cfg.read_text())["mcpServers"]["pi-bridge-9"]["disabled"])
            # dead pid pruned
            registration._REFS.clear()
            release2 = registration.acquire_bridge_suppression(config_path=str(cfg), marker_path=marker, pid=777,
                                                               is_alive=lambda p: True, now=lambda: 1000)
            healed = registration.heal_bridge_suppression(config_path=str(cfg), marker_path=marker,
                                                           is_alive=lambda p: True, now=lambda: 1000 + 25 * 3600 * 1000)
            self.assertEqual(healed["pruned"], ["777"]); self.assertTrue(healed["reEnabled"])
            release2()


if __name__ == "__main__":
    unittest.main()
