from __future__ import annotations
import json, os, tempfile, unittest
from pathlib import Path
from bridge_kernel.config.load import load_config
from bridge_kernel.config.models import Config
from bridge_slices.profile import paths, switch
from bridge_slices.session.binding import rotate_session_on_compaction, session_key


class ProfilePathsTest(unittest.TestCase):
    def test_discovery_override_and_invalid_names(self):
        with tempfile.TemporaryDirectory() as home:
            h = Path(home)
            self.assertEqual(paths.list_agy_profiles(h), [])
            for name in ("alpha", "beta"):
                (h / "kontainer-config" / f"agy-{name}" / ".gemini").mkdir(parents=True)
            (h / "kontainer-config" / "agy-bad name" / ".gemini").mkdir(parents=True)
            (h / "bin").mkdir()
            (h / "bin" / "agy-alpha").write_text("#!/bin/sh\n")
            self.assertEqual(paths.list_agy_profiles(h), ["alpha", "beta"])
            cfg = Config(profile="alpha")
            self.assertEqual(paths.active_profile(cfg, env={"HOME": home}), "alpha")
            self.assertEqual(paths.active_profile(cfg, env={"HOME": home, "AGY_PROFILE": "beta"}), "beta")
            self.assertIsNone(paths.active_profile(cfg, env={"HOME": home, "AGY_PROFILE": ""}))
            self.assertIsNone(paths.sanitize_profile_name("../evil"))
            self.assertIsNone(paths.sanitize_profile_name("a/b"))

    def test_paths_binary_and_spawn_target(self):
        with tempfile.TemporaryDirectory() as home:
            h = Path(home)
            (h / "kontainer-config" / "agy-alpha" / ".gemini").mkdir(parents=True)
            (h / "bin").mkdir(); launcher = h / "bin" / "agy-alpha"; launcher.write_text("#!/bin/sh\n")
            env = {"HOME": home}
            self.assertEqual(paths.resolve_agy_binary("alpha", h, env), str(launcher))
            self.assertEqual(paths.resolve_agy_binary(None, h, env), "agy")
            self.assertEqual(paths.resolve_agy_binary(None, h, {**env, "AGY_BIN": "/x/agy"}), "/x/agy")
            self.assertEqual(paths.gemini_home_dir("alpha", h), h / "kontainer-config" / "agy-alpha" / ".gemini")
            self.assertEqual(paths.gemini_home_dir(None, h), h / ".gemini")
            self.assertEqual(paths.agy_conversation_dir("conv1", "alpha", h), h / "kontainer-config" / "agy-alpha" / ".gemini" / "antigravity-cli" / "brain" / "conv1")
            target = paths.resolve_spawn_target("alpha", h, env)
            self.assertEqual(target.binary, str(launcher))
            self.assertEqual(target.gemini_home, h / "kontainer-config" / "agy-alpha" / ".gemini")
            self.assertEqual(target.cli_args("acp"), ["acp"])
            self.assertIn("stream-json", target.cli_args("stream-json"))

    def test_switch_profile_atomic_and_fallback_model(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.json"
            p.write_text(json.dumps({"profile": "alpha", "defaultModel": "gemini-default"}))
            events = []
            def recycle(profile):
                events.append(("recycle", profile))
            def refresh(profile):
                events.append(("refresh", profile))
                return [type("E", (), {"id": "gemini-new"})(), type("E", (), {"id": "gemini-default"})()]
            res = switch.switch_profile("beta", config_path=p, env={}, recycle_backend=recycle,
                                        refresh_catalog=refresh, current_model_id="gemini-old")
            self.assertTrue(res.ok)
            self.assertEqual(res.profile, "beta")
            self.assertEqual(res.model_id, "gemini-default")
            self.assertTrue(res.model_changed)
            self.assertEqual(load_config(p, env={}).profile, "beta")
            # Failed validation leaves config untouched and calls no callbacks.
            events.clear()
            bad = switch.switch_profile("../evil", config_path=p, env={}, recycle_backend=recycle,
                                        refresh_catalog=refresh)
            self.assertFalse(bad.ok)
            self.assertEqual(events, [])
            self.assertEqual(load_config(p, env={}).profile, "beta")
            # Recycle failure rolls back.
            def boom(profile):
                raise RuntimeError("nope")
            fail = switch.switch_profile("alpha", config_path=p, env={}, recycle_backend=boom)
            self.assertFalse(fail.ok)
            self.assertEqual(load_config(p, env={}).profile, "beta")
            # off clears profile.
            off = switch.switch_profile("off", config_path=p, env={})
            self.assertTrue(off.ok)
            self.assertIsNone(load_config(p, env={}).profile)

    def test_catalog_model_apply_notifies(self):
        applied, notes = [], []
        entries = [type("E", (), {"id": "m2"})()]
        mid, changed = switch.apply_catalog_model(entries, "m1", "m1", applied.append, notes.append)
        self.assertEqual(mid, "m2"); self.assertTrue(changed)
        self.assertEqual(applied, ["m2"]); self.assertTrue(notes)

    def test_session_key_profile_scoping_and_rotation(self):
        self.assertEqual(session_key({"sessionId": "s1"}, "/w", "stream-json", False, profile=None, env={}), "sid:s1")
        self.assertEqual(session_key({"sessionId": "s1"}, "/w", "acp", True, profile="alpha", env={}), "sid:s1@acp@lean@profile:alpha")
        self.assertEqual(session_key(None, "/w", "stream-json", False, profile=None, env={}), "cwd:/w")
        class Store:
            def __init__(self): self.data = {"k": {"conversationId": "c1"}}
            def get(self, k): return self.data.get(k)
            def delete(self, k): self.data.pop(k, None)
        store = Store(); handoff = set()
        self.assertEqual(rotate_session_on_compaction(store, "k", handoff), "c1")
        self.assertEqual(store.data, {}); self.assertEqual(handoff, {"k"})
        self.assertIsNone(rotate_session_on_compaction(store, "k", handoff))


if __name__ == "__main__":
    unittest.main()
