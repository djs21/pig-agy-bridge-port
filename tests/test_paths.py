from __future__ import annotations
import os, tempfile, unittest
from pathlib import Path
from bridge_kernel import paths


class PathsTest(unittest.TestCase):
    def test_default_and_override(self):
        with tempfile.TemporaryDirectory() as home:
            env = {"HOME": home}
            self.assertEqual(paths.agent_dir(env), Path(home) / ".pi" / "agent")
            self.assertEqual(paths.bridge_dir(env), Path(home) / ".pi" / "agent" / "antigravity-bridge")
            self.assertEqual(paths.config_path(env).name, "config.json")
            self.assertEqual(paths.sessions_path(env).name, "sessions.json")
            self.assertEqual(paths.logs_dir(env).parent.parent.parent.name, "extensions-data")
            custom = os.path.join(home, "custom-agent")
            self.assertEqual(paths.agent_dir({**env, "PI_CODING_AGENT_DIR": custom}), Path(custom))
            self.assertEqual(paths.bridge_dir({**env, "AGY_BRIDGE_DIR": "/tmp/bd"}), Path("/tmp/bd"))

    def test_profile_paths_and_listing(self):
        with tempfile.TemporaryDirectory() as home:
            h = Path(home)
            for name in ("alpha", "beta", "bad name"):
                (h / "kontainer-config" / f"agy-{name}" / ".gemini").mkdir(parents=True)
            (h / "kontainer-config" / "agy-empty").mkdir()
            self.assertEqual(paths.list_profiles(h), ["alpha", "beta"])
            self.assertEqual(paths.profile_launcher_bin("alpha", h), h / "bin" / "agy-alpha")
            self.assertEqual(paths.gemini_home_dir("alpha", h), h / "kontainer-config" / "agy-alpha" / ".gemini")
            self.assertEqual(paths.gemini_home_dir(None, h), h / ".gemini")
            self.assertIsNone(paths.sanitize_profile_name("../evil"))
            self.assertIsNone(paths.sanitize_profile_name(".."))
            self.assertEqual(paths.sanitize_profile_name(" node-1.a "), "node-1.a")

    def test_cache_path_per_profile_and_binary(self):
        with tempfile.TemporaryDirectory() as home:
            env = {"HOME": home}
            a = paths.models_cache_path("alpha", "/home/x/bin/agy-alpha", env)
            b = paths.models_cache_path("beta", "/home/x/bin/agy-beta", env)
            self.assertNotEqual(a, b)
            self.assertIn("models-cache-alpha.json", a.name)
            self.assertEqual(paths.models_cache_path(None, "agy", env).name, "models-cache-host.json")
            self.assertTrue(str(paths.temp_root(env)))


if __name__ == "__main__":
    unittest.main()
