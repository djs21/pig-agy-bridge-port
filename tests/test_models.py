from __future__ import annotations
import json, os, sys, tempfile, time, unittest
from pathlib import Path
from bridge_slices.models import cache, catalog


class ModelsTest(unittest.TestCase):
    def test_parse_fixture_slug_and_effort(self):
        raw = "\n".join([
            "gemini-3.8-flash-high     Gemini 3.8 Flash (High)",
            "gemini-3.8-flash-medium   Gemini 3.8 Flash (Medium)",
            "gemini-3.1-pro-high       Gemini 3.1 Pro (High)",
            "gpt-oss-120b              GPT OSS",
            "claude-sonnet-5-5-low     Claude Sonnet 5.5 (Low)",
            "claude-sonnet-5-5-high    Claude Sonnet 5.5 (High)",
            "Fetching models...",
            "mystery-model-v1          Mystery",
        ])
        entries = catalog.entries_from_raw(raw)
        by_id = {e.id: e for e in entries}
        self.assertEqual(catalog.slugify("Gemini 3.6 Flash (Medium)"), "gemini-3-6-flash-medium")
        self.assertNotIn("gemini-3-8-flash-high", by_id)
        self.assertEqual(by_id["gemini-3-8-flash"].efforts, ["medium", "high"])
        self.assertEqual(by_id["gemini-3-8-flash"].full, "gemini-3.8-flash")
        self.assertIn("gemini-3-1-pro-high", by_id)  # only one tier -> exact slug
        self.assertNotIn("gemini-3-1-pro", by_id)
        self.assertEqual(by_id["claude-sonnet-5-5"].efforts, ["low", "high"])
        self.assertIn("mystery-model-v1", by_id)
        self.assertFalse(any("gpt-oss" in k for k in by_id))
        model = catalog.to_pi_model(by_id["gemini-3-8-flash"])
        self.assertTrue(model["reasoning"])
        self.assertEqual(model["provider"], "antigravity")
        self.assertIsNone(model["thinkingLevelMap"]["off"])
        self.assertEqual(catalog.to_agy_effort("medium", ["low", "high"]), "high")
        self.assertEqual(catalog.to_agy_effort(None, ["medium", "high"]), "medium")
        self.assertEqual([e.id for e in catalog.FALLBACK_MODELS][0], "gemini-4-hydrogen")

    def test_to_pi_model_fixed_family_has_no_toggle(self):
        entry = catalog.ModelEntry("mystery-model-v1", "mystery-model-v1")
        model = catalog.to_pi_model(entry)
        self.assertFalse(model["reasoning"])
        self.assertNotIn("thinkingLevelMap", model)

    def test_discover_with_fake_binary(self):
        with tempfile.TemporaryDirectory() as d:
            binp = Path(d) / "agy"
            binp.write_text("#!/bin/sh\necho 'gemini-3.8-flash-high Gemini 3.8 Flash (High)'\necho 'gemini-3.8-flash-low Gemini 3.8 Flash (Low)'\n")
            binp.chmod(0o755)
            entries = catalog.discover_agy_models(str(binp))
            self.assertEqual([e.id for e in entries], ["gemini-3-8-flash"])
            bad = Path(d) / "bad"
            bad.write_text("#!/bin/sh\nexit 1\n"); bad.chmod(0o755)
            self.assertEqual(catalog.discover_agy_models(str(bad)), [])

    def test_cache_per_profile_and_binary_isolation(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            calls = []
            def spawner(raw):
                calls.append(raw)
                return raw
            a_path = p / "models-cache-alpha.json"
            b_path = p / "models-cache-beta.json"
            raw_a = "gemini-4-neon-high Gemini 4 Neon (High)\ngemini-4-neon-low Gemini 4 Neon (Low)"
            raw_b = "gemini-4-carbon-high Gemini 4 Carbon (High)\ngemini-4-carbon-low Gemini 4 Carbon (Low)"
            self.assertEqual(cache.load_model_catalog_raw("/bin/agy-alpha", a_path, cache.cache_key("/bin/agy-alpha", "alpha"), spawner=lambda b: raw_a), raw_a)
            self.assertEqual(cache.load_model_catalog_raw("/bin/agy-beta", b_path, cache.cache_key("/bin/agy-beta", "beta"), spawner=lambda b: raw_b), raw_b)
            # Cache hit: spawner must not be called.
            hit = cache.load_model_catalog_raw("/bin/agy-alpha", a_path, cache.cache_key("/bin/agy-alpha", "alpha"), spawner=lambda b: (_ for _ in ()).throw(AssertionError("spawn")))
            self.assertEqual(hit, raw_a)
            self.assertEqual(cache.read_models_cache(a_path, cache.cache_key("/bin/agy-alpha", "alpha"))["key"], "alpha|/bin/agy-alpha")
            self.assertIsNone(cache.read_models_cache(a_path, cache.cache_key("/bin/agy-beta", "beta")))
            # Binary change invalidates via key mismatch.
            self.assertEqual(cache.load_model_catalog_raw("/bin/agy-new", a_path, cache.cache_key("/bin/agy-new", "alpha"), spawner=lambda b: "x-y-high\nx-y-low"), "x-y-high\nx-y-low")
            # Stale cache returns instantly and triggers background refresh.
            data = json.loads(a_path.read_text()); data["savedAt"] = 1; a_path.write_text(json.dumps(data))
            fresh_raw = "gemini-9-new-high Gemini 9 New (High)\ngemini-9-new-low Gemini 9 New (Low)"
            thread = cache.refresh_models_in_background("/bin/agy-new", a_path, cache.cache_key("/bin/agy-new", "alpha"), spawner=lambda b: fresh_raw)
            thread.join(2)
            self.assertEqual(json.loads(a_path.read_text())["raw"], fresh_raw)
            stale = cache.load_model_catalog_raw("/bin/agy-new", a_path, cache.cache_key("/bin/agy-new", "alpha"), spawner=lambda b: "other", background=False)
            self.assertEqual(stale, fresh_raw)

    def test_catalog_falls_back_when_discovery_empty(self):
        with tempfile.TemporaryDirectory() as d:
            entries, fallback = cache.catalog_entries("/nonexistent/agy", cache_path=Path(d) / "c.json", profile="alpha")
            self.assertTrue(fallback)
            self.assertEqual(entries[0].id, "gemini-4-hydrogen")


if __name__ == "__main__":
    unittest.main()
