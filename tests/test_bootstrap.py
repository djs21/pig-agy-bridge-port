from __future__ import annotations
import os, tempfile, unittest
from pathlib import Path
from unittest import mock
from tests.helpers import FakeExt
from pabp_kernel.runtime import Runtime
from pabp_kernel.wiring import wire_extension
from pabp_slices.agent.provider import build_provider_config, resolve_provider_id

class BootstrapTest(unittest.TestCase):
    def test_catalog_discovers_binary_on_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "agy-on-path"
            binary.write_text("#!/bin/sh\nprintf '%s\\t%s\\n' gemini-helium-high 'Gemini Helium (High)' "
                              "gemini-helium-low 'Gemini Helium (Low)'\n")
            binary.chmod(0o755)
            env = {"PATH": tmp, "AGY_BIN": binary.name, "AGY_BRIDGE_DIR": tmp}
            with mock.patch.dict(os.environ, env, clear=True):
                ext = FakeExt()
                rt = wire_extension(ext)
                self.assertEqual([model["id"] for model in rt.catalog], ["gemini-helium"])

    def test_provider_id_and_wiring(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"HOME": tmp, "PI_CODING_AGENT_DIR": tmp + "/agent", "AGY_BRIDGE_DIR": tmp + "/bridge",
                   "PI_AGY_PROVIDER_ID": "antigravity-pt"}
            with mock.patch.dict(os.environ, env, clear=False):
                self.assertEqual(resolve_provider_id(), "antigravity-pt")
                ext = FakeExt(); rt = Runtime(ext)
                wire_extension(ext, rt)
                self.assertEqual(rt.provider_id, "antigravity-pt")
                self.assertEqual(len(ext.providers), 1)
                name, cfg = ext.providers[0]
                self.assertEqual(name, "antigravity-pt")
                self.assertEqual(cfg["api"], "agy-bridge")
                self.assertTrue(callable(cfg["streamSimple"]))
                self.assertTrue(cfg["models"])
                self.assertTrue(all(m["provider"] == "antigravity-pt" for m in cfg["models"]))
                self.assertIn("agy", ext.commands); self.assertIn("agy-stop", ext.commands)
                self.assertIsNotNone(rt.tools.get("ask"))
                self.assertIsNotNone(rt.tools.get("skills"))
                self.assertIsNotNone(rt.tools.get("wrapper"))
                self.assertIn("antigravity", [t["name"] for t in ext.tools])
                self.assertIsNotNone(rt.replay)
                self.assertIsNotNone(rt.round_trips)
                # session_start starts loopback MCP server; shutdown stops it + closes drivers
                class Ctx:
                    cwd = tmp
                    def get_session_id(self): return "sess-x"
                    def get_all_tools(self): return [{"name": "read"}]
                handlers = ext.handlers
                start_events = [k for k in handlers if "START" in str(k).upper() or "start" in str(k)]
                # our wiring registers under constants if available or literal session_start
                for k in handlers:
                    if "start" in str(k).lower() and "shutdown" not in str(k).lower() and "before" not in str(k).lower():
                        for h in handlers[k]: h(Ctx())
                self.assertIsNotNone(rt.server_handle)
                self.assertEqual(rt.server_handle.host, "127.0.0.1")
                closed = []
                class D:
                    def close(self): closed.append(1)
                rt.drivers["d"] = D()
                for k in handlers:
                    if "shutdown" in str(k).lower():
                        for h in handlers[k]: h(Ctx())
                self.assertTrue(rt.shutdown.is_set()); self.assertEqual(closed, [1]); self.assertIsNone(rt.server_handle)
            self.assertEqual(resolve_provider_id({}), "antigravity")
            self.assertEqual(resolve_provider_id({"PI_AGY_PROVIDER_ID": "bad id!/x"}), "badidx")
            self.assertEqual(resolve_provider_id({"PI_AGY_PROVIDER_ID": "!!!"}), "antigravity")

    def test_provider_config_fallback(self):
        rt = Runtime(None); rt.provider_id = "custom"; rt.model_entries = []
        cfg = build_provider_config(rt)
        self.assertEqual(cfg["name"], "custom"); self.assertEqual(cfg["baseUrl"], "agy-bridge://antigravity")
        self.assertTrue(cfg["models"]); self.assertTrue(callable(cfg["streamSimple"]))
        self.assertEqual(rt.catalog, cfg["models"])

if __name__ == "__main__": unittest.main()
