from __future__ import annotations
import os, tempfile, unittest
from pathlib import Path
from bridge_slices.profile import account, auth_state, install, version
from tests.helpers import fixture


class VersionAuthTest(unittest.TestCase):
    def test_version_verdicts(self):
        self.assertEqual(version.parse_agy_version_triple("agy_acp_server_1.1.1"), "1.1.1")
        self.assertEqual(version.agy_version_verdict(fixture("errors", "agy_version_new.txt").read_text())["status"], "ok")
        old = version.agy_version_verdict(fixture("errors", "agy_version_old.txt").read_text())
        self.assertEqual(old["status"], "unsupported"); self.assertEqual(old["version"], "1.0.0")
        self.assertIn("agy update", version.agy_update_message("1.0.0", "1.1.22"))
        self.assertEqual(version.agy_version_verdict("dev build")["status"], "development")
        self.assertEqual(version.agy_version_verdict(fixture("errors", "agy_version_broken.txt").read_text())["status"], "invalid")
        self.assertGreater(version.compare_version_tuples("1.10.0", "1.9.9"), 0)
        self.assertEqual(version.describe_agy_version_check(old), "1.0.0 TOO OLD")
        self.assertEqual(version.resolve_stream_home_mode("stream-json", False, {"supported": True}), "isolated")
        self.assertEqual(version.resolve_stream_home_mode("stream-json", True, {"supported": True}), "override-skip")
        self.assertEqual(version.resolve_stream_home_mode("acp", False, {"supported": True}), "legacy")

    def test_version_and_probe_with_fake_binary(self):
        with tempfile.TemporaryDirectory() as d:
            b = Path(d) / "agy"
            b.write_text("#!/bin/sh\necho 'agy 1.5.22'\n"); b.chmod(0o755)
            version.reset_agy_version_cache()
            self.assertEqual(version.check_agy_cli_version(str(b))["version"], "1.5.22")
            version.reset_gemini_dir_probe_cache()
            probe = version.probe_gemini_dir_flag(str(b))
            self.assertTrue(probe["supported"])
            self.assertTrue(probe["unverifiedVersion"])  # 1.5.22 > 1.5.8
            b.write_text("#!/bin/sh\necho 'flag provided but not defined' >&2; exit 2\n")
            version.reset_gemini_dir_probe_cache()
            refused = version.probe_gemini_dir_flag(str(b))
            self.assertFalse(refused["supported"]); self.assertEqual(refused["detail"], "refused")
            version.reset_agy_version_cache()
            missing = version.check_agy_cli_version("/nonexistent/agy")
            self.assertEqual(missing["status"], "unavailable")

    def test_auth_metadata_and_notices(self):
        with tempfile.TemporaryDirectory() as home:
            h = Path(home); env = {"HOME": home, "XDG_CONFIG_HOME": str(h / ".config")}
            self.assertFalse(auth_state.has_antigravity_auth_metadata(home=home, env=env, platform="linux"))
            (h / ".gemini").mkdir()
            (h / ".gemini" / "oauth_creds.json").write_text("{}")
            self.assertTrue(auth_state.has_antigravity_auth_metadata(home=home, env=env, platform="linux"))
            (h / ".config" / "antigravity").mkdir(parents=True)
            paths = auth_state.antigravity_auth_metadata_paths(home=home, env=env, platform="linux")
            self.assertTrue(any("credential-user-scope" in str(p) for p in paths))
        self.assertTrue(auth_state.is_auth_error_message("HTTP 401 invalid_grant"))
        self.assertFalse(auth_state.is_auth_error_message("all good"))
        self.assertTrue(auth_state.detect_auth_notice("Not logged in to Antigravity"))
        self.assertFalse(auth_state.detect_strict_auth_notice("The token expired, so I refreshed it."))
        self.assertTrue(auth_state.detect_strict_auth_notice("Not logged in to Antigravity; run agy acp --login"))
        self.assertIn("agy acp --login", auth_state.auth_error_message())

    def test_install_helpers_and_setup_offer(self):
        self.assertEqual(install.agy_install_command("win32")["command"], "powershell.exe")
        self.assertEqual(install.agy_install_command("linux")["command"], "bash")
        ok = install.install_agy_cli(run=lambda spec, timeout: {"code": 0, "output": "done"}, verify=lambda: True)
        self.assertTrue(ok["ok"])
        bad = install.install_agy_cli(run=lambda spec, timeout: {"code": 0, "output": "already installed"}, verify=lambda: False)
        self.assertFalse(bad["ok"]); self.assertIn("AGY_BIN", bad["error"])
        failed = install.install_agy_cli(run=lambda spec, timeout: {"code": 2, "output": "boom"}, verify=lambda: True)
        self.assertFalse(failed["ok"]); self.assertEqual(failed["error"], "boom")
        notes, statuses = [], []
        offer = install.create_agy_setup_offer(
            confirm=lambda t, b: True, notify=lambda m, l: notes.append((l, m)),
            set_status=lambda k, v: statuses.append((k, v)),
            missing_message=lambda: "missing agy",
            install=lambda: {"ok": True, "output": "ok"},
        )
        offer(); offer()
        self.assertEqual(len(notes), 1); self.assertEqual(notes[0][0], "info")
        self.assertIn("sign-in", notes[0][1])
        self.assertEqual(statuses[0], ("agy-install", "Installing Antigravity CLI…"))
        self.assertEqual(statuses[-1], ("agy-install", None))
        notes2 = []
        offer2 = install.create_agy_setup_offer(
            confirm=lambda t, b: True, notify=lambda m, l: notes2.append((l, m)),
            set_status=lambda k, v: None, missing_message=lambda: "missing agy",
            binary_override="/missing/agy",
        )
        offer2()
        self.assertIn("AGY_BIN", notes2[0][1])
        self.assertTrue(install.is_agy_installed("/bin/sh"))
        self.assertFalse(install.is_agy_installed("/nonexistent/xyz"))

    def test_account_parsing(self):
        self.assertEqual(account.parse_agy_login_status("Signed in as a@b.c (oauth)\n", 0),
                         {"status": "signed_in", "email": "a@b.c", "method": "oauth"})
        self.assertEqual(account.parse_agy_login_status("", 1), {"status": "signed_out"})
        self.assertEqual(account.parse_agy_login_status("weird", 0), {"status": "unknown"})
        self.assertEqual(account.parse_acp_authenticate_tier({"_meta": {"antigravity": {"tier": {"name": "Google AI Pro"}}}}), "Google AI Pro")
        self.assertIsNone(account.parse_acp_authenticate_tier({}))
        acct = account.fetch_agy_account("agy", status_runner=lambda b: ("Signed in as a@b.c", 0), tier_runner=lambda b: "Pro")
        self.assertEqual(account.format_agy_account_line(acct), "a@b.c (Pro)")
        self.assertEqual(account.format_agy_account_line({"status": "signed_out"}),
                         "not signed in (run `agy login` or `agy acp --login`)")


if __name__ == "__main__":
    unittest.main()
