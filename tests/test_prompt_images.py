from __future__ import annotations
import base64, os, tempfile, time, unittest
from pathlib import Path
from unittest import mock
from bridge_slices.turn import prompt, images


class PromptTest(unittest.TestCase):
    def test_plan_system_prompt_matrix(self):
        p = prompt.plan_system_prompt(enabled=False, engine_is_acp=True, current="sys", bound=False,
                                     stored_hash=None, stored_updates=None)
        self.assertIsNone(p["ship"]); self.assertFalse(p["capped"])
        p = prompt.plan_system_prompt(enabled=True, engine_is_acp=False, current="sys", bound=False,
                                     stored_hash=None, stored_updates=None)
        self.assertEqual(p["ship"], "fresh"); self.assertEqual(p["claimUpdates"], 0)
        h = prompt.hash_sys_prompt("sys")
        self.assertEqual(len(h), 64)
        p = prompt.plan_system_prompt(enabled=True, engine_is_acp=True, current="sys", bound=False,
                                     stored_hash=None, stored_updates=None)
        self.assertEqual((p["ship"], p["claimHash"]), ("fresh", h))
        # bound stream-json never updates
        p = prompt.plan_system_prompt(enabled=True, engine_is_acp=False, current="sys2", bound=True,
                                     stored_hash=h, stored_updates=0)
        self.assertEqual(p, {"ship": None, "capped": False, "claimHash": h, "claimUpdates": 0})
        # legacy record adopts baseline
        p = prompt.plan_system_prompt(enabled=True, engine_is_acp=True, current="sys2", bound=True,
                                     stored_hash=None, stored_updates=None)
        self.assertEqual((p["ship"], p["claimHash"], p["claimUpdates"]), (None, prompt.hash_sys_prompt("sys2"), 0))
        # same hash preserves
        p = prompt.plan_system_prompt(enabled=True, engine_is_acp=True, current="sys", bound=True,
                                     stored_hash=h, stored_updates=2)
        self.assertEqual((p["ship"], p["claimUpdates"]), (None, 2))
        # changed non-plain turn defers
        p = prompt.plan_system_prompt(enabled=True, engine_is_acp=True, current="sys2", bound=True,
                                     stored_hash=h, stored_updates=2, plain=False)
        self.assertEqual(p["ship"], None); self.assertEqual(p["claimUpdates"], 2)
        # changed plain turn ships update and increments
        p = prompt.plan_system_prompt(enabled=True, engine_is_acp=True, current="sys2", bound=True,
                                     stored_hash=h, stored_updates=2)
        self.assertEqual((p["ship"], p["claimUpdates"]), ("update", 3))
        # cap reached
        p = prompt.plan_system_prompt(enabled=True, engine_is_acp=True, current="sys2", bound=True,
                                     stored_hash=h, stored_updates=8)
        self.assertEqual((p["ship"], p["capped"], p["claimHash"]), (None, True, h))

    def test_appendix_and_full_prompt(self):
        with tempfile.TemporaryDirectory() as td:
            data_dir = Path(td) / ".pi" / "extensions-data" / "estebanforge" / "pi-antigravity-bridge"
            data_dir.mkdir(parents=True)
            (data_dir / "prompt-append.md").write_text("  user appendix  \n")
            with mock.patch.dict(os.environ, {"HOME": td}):
                app = prompt.read_prompt_appendix()
                self.assertEqual(app, {"text": "user appendix", "truncated": False})
                (data_dir / "prompt-append.md").write_text("x" * (prompt.PROMPT_APPEND_CAP + 10))
                app = prompt.read_prompt_appendix()
                self.assertTrue(app["truncated"]); self.assertEqual(len(app["text"]), prompt.PROMPT_APPEND_CAP)
            self.assertEqual(prompt.read_prompt_appendix(td + "/missing"), {"text": "", "truncated": False})
        full = prompt.build_full_prompt("SYS", "DIGEST", "USER", acp_tools_direct=True, user_append="APP")
        self.assertIn(prompt.SYSTEM_PROMPT_PREAMBLE, full)
        self.assertIn(prompt.ACP_TOOL_NOTE, full)
        self.assertIn("APP", full)
        self.assertIn(prompt.DIGEST_PREAMBLE, full)
        self.assertTrue(full.endswith("\n\n---\n\nUSER"))
        upd = prompt.build_full_prompt("SYS2", "", "USER", sys_prompt_update=True)
        self.assertIn(prompt.SYSTEM_PROMPT_UPDATE_PREAMBLE, upd)
        self.assertIn(prompt.SYSTEM_PROMPT_END, upd)
        self.assertEqual(prompt.tool_notes(lean=True), "")
        self.assertEqual(prompt.build_full_prompt("", "", ""), "")


class ImagesTest(unittest.TestCase):
    def test_content_addressed_and_dir_staging(self):
        data = base64.b64encode(b"pixels").decode()
        with tempfile.TemporaryDirectory() as td:
            p = images.stage_content_addressed_image({"data": data, "mimeType": "image/png", "sha256": "a" * 64}, td)
            self.assertTrue(p.endswith(".png")); self.assertTrue(os.path.exists(p))
            self.assertEqual(Path(p).stat().st_mode & 0o777, 0o600)
            self.assertEqual(Path(p).parent.stat().st_mode & 0o777, 0o700)
            p2 = images.stage_content_addressed_image({"data": data, "mimeType": "image/png", "sha256": "a" * 64}, td)
            self.assertEqual(p, p2)
            self.assertIsNone(images.stage_content_addressed_image({"data": "", "mimeType": "image/png", "sha256": "x"}, td))
            self.assertIsNone(images.stage_content_addressed_image({"data": "!!!", "mimeType": "image/png", "sha256": "x"}, td))
            res = images.stage_prompt_images([{"data": data, "mimeType": "image/jpeg"},
                                              {"data": base64.b64encode(b"two").decode(), "mimeType": "image/gif"}], td)
            self.assertEqual(len(res["paths"]), 2)
            self.assertTrue(res["paths"][0].endswith("image-1.jpg"))
            self.assertEqual(Path(res["paths"][0]).read_bytes(), b"pixels")
            self.assertIn("2 image(s)", images.build_image_note(res["paths"]))
            self.assertIsNone(images.stage_prompt_images([{"data": "", "mimeType": "image/png"}], td))
            # unusable private store refuses
            store = Path(td) / images.STAGE_STORE_DIR
            os.chmod(store, 0o777)
            self.assertIsNone(images.stage_content_addressed_image({"data": data, "mimeType": "image/png", "sha256": "b" * 64}, td))

    def test_sweep_stale(self):
        with tempfile.TemporaryDirectory() as td:
            old = Path(td) / (images.STAGE_DIR_PREFIX + "old")
            old.mkdir(); os.utime(old, (0, 0))
            fresh = Path(td) / (images.STAGE_DIR_PREFIX + "fresh")
            fresh.mkdir()
            other = Path(td) / "other"; other.mkdir(); os.utime(other, (0, 0))
            removed = images.sweep_stale_images(td)
            self.assertEqual(removed, 1)
            self.assertFalse(old.exists()); self.assertTrue(fresh.exists()); self.assertTrue(other.exists())


if __name__ == "__main__":
    unittest.main()
