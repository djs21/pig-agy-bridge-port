from __future__ import annotations
import json, os, tempfile, unittest
from pathlib import Path
from bridge_kernel.config.load import config_warnings_message, load_config, save_config, migrate_stale_digest_default, remove_legacy_acp_bin
from bridge_kernel.config.models import parse_boolish_literal, parse_cap_minutes
from tests.helpers import fixture


class ConfigTest(unittest.TestCase):
    def test_defaults_fresh_and_existing_engine(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.json"
            cfg = load_config(p, env={})
            self.assertEqual(cfg.engine, "acp")
            p.write_text("{}", encoding="utf-8")
            self.assertEqual(load_config(p, env={}).engine, "stream-json")

    def test_boolean_grammar_and_precedence(self):
        self.assertIs(parse_boolish_literal("ON"), True)
        self.assertIs(parse_boolish_literal(0), False)
        self.assertIsNone(parse_boolish_literal("maybe"))
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.json"
            p.write_text(json.dumps({"askTool": "off", "webTools": 1, "backgroundWatch": "true", "digest": "0", "systemPrompt": "ON"}), encoding="utf-8")
            cfg = load_config(p, env={"AGY_ASK_TOOL": "on", "AGY_DIGEST": "true"})
            self.assertTrue(cfg.ask_tool)
            self.assertTrue(cfg.web_tools)
            self.assertTrue(cfg.background_watch)
            self.assertTrue(cfg.digest)
            self.assertTrue(cfg.system_prompt)
            env = {"AGY_MODE": "accept-edits", "AGY_SKIP_PERMISSIONS": "false", "AGY_BRIDGE_TOOLS": "mcp", "AGY_TURN_TIMEOUT_MIN": "30"}
            p.write_text(json.dumps({"mode": "plan", "skipPermissions": True, "bridgeTools": "none"}), encoding="utf-8")
            cfg = load_config(p, env=env)
            self.assertEqual(cfg.mode, "accept-edits")
            self.assertFalse(cfg.skip_permissions)
            self.assertEqual(cfg.bridge_tools, "mcp")
            self.assertEqual(cfg.turn_timeout_min, 30)
            self.assertEqual(cfg.inactivity_timeout_min, 5)

    def test_invalid_values_warn_and_readonly_fails_closed(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.json"
            p.write_text(fixture("config", "invalid.json").read_text(), encoding="utf-8")
            cfg = load_config(p, env={})
            self.assertTrue(cfg.read_only)
            self.assertEqual(cfg.engine, "acp")
            self.assertEqual(cfg.bridge_tools, "all")
            self.assertIsNone(cfg.profile)
            self.assertTrue(cfg.parse_warnings)
            self.assertIn("fails closed", config_warnings_message(cfg.parse_warnings))
            self.assertEqual(config_warnings_message(["x is retired"]), "config.json: 1 retired config name ignored; run /agy doctor for details.")

    def test_env_readonly_grammar(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.json"
            for raw, expected in (("", False), ("0", False), ("false", False), ("off", False), (" 1", True), ("yes", True)):
                cfg = load_config(p, env={"AGY_READONLY": raw})
                self.assertIs(cfg.read_only, expected, raw)

    def test_timeout_parser(self):
        self.assertEqual(parse_cap_minutes("0", 20), 0)
        self.assertEqual(parse_cap_minutes("1", 20), 1)
        self.assertEqual(parse_cap_minutes("1440", 20), 1440)
        self.assertEqual(parse_cap_minutes("1441", 20), 20)
        self.assertEqual(parse_cap_minutes("-2", 20), 20)
        self.assertEqual(parse_cap_minutes("garbage", 20), 20)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.json"
            self.assertEqual(load_config(p, env={}, tty=True).turn_timeout_min, 0)
            self.assertEqual(load_config(p, env={}, tty=False).turn_timeout_min, 20)

    def test_save_config_atomic_preserves_foreign_and_env_not_baked(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.json"
            p.write_text(json.dumps({"foreignKey": {"keep": True}, "askTool": False}), encoding="utf-8")
            cfg = save_config({"digest": False}, p, env={"AGY_READONLY": "1", "AGY_ASK_TOOL": "on"})
            raw = json.loads(p.read_text())
            self.assertEqual(raw["foreignKey"], {"keep": True})
            self.assertFalse(raw["digest"])
            self.assertNotIn("readOnly", raw)
            self.assertEqual(raw["engine"], "stream-json")
            self.assertTrue(cfg.ask_tool)  # env wins at load
            self.assertFalse(json.loads(p.read_text())["askTool"])
            self.assertFalse(os.stat(p).st_mode & 0o077)
            again = load_config(p, env={})
            self.assertTrue(again.digest is False)

    def test_acp_nested_save_and_reload(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.json"
            p.write_text(json.dumps({"acp": {"digestMaxChars": 999999, "sessionTimeoutMs": 5000}, "approvals": None}), encoding="utf-8")
            save_config({"acp": {"leanAgentOptIn": True}}, p, env={})
            raw = json.loads(p.read_text())
            self.assertEqual(raw["acp"]["digestMaxChars"], 24000)
            self.assertEqual(raw["acp"]["sessionTimeoutMs"], 5000)
            self.assertTrue(raw["acp"]["leanAgentOptIn"])
            self.assertEqual(raw["approvals"]["gateMode"], "auto")

    def test_legacy_migration_functions(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.json"
            p.write_text(json.dumps({"acp": {"bin": "/old", "digestMaxChars": 6000}}), encoding="utf-8")
            self.assertTrue(remove_legacy_acp_bin(p, env={}))
            self.assertNotIn("bin", json.loads(p.read_text())["acp"])
            p.write_text(json.dumps({"digest": False}), encoding="utf-8")
            self.assertTrue(migrate_stale_digest_default(p, env={}))
            raw = json.loads(p.read_text())
            self.assertTrue(raw["digest"] and raw["digestMigrated"])
            self.assertFalse(migrate_stale_digest_default(p, env={}))
            p.write_text(json.dumps({"digest": False}), encoding="utf-8")
            self.assertFalse(migrate_stale_digest_default(p, env={"AGY_DIGEST": "off"}))

    def test_config_warning_exposed_on_runtime(self):
        from bridge_kernel.runtime import Runtime
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.json"
            p.write_text(fixture("config", "invalid.json").read_text())
            rt = Runtime(object())
            cfg = rt.load_config(p, env={})
            self.assertEqual(rt.config_warnings, cfg.parse_warnings)
            self.assertTrue(rt.config_warnings)


if __name__ == "__main__":
    unittest.main()
