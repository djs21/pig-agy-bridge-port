from __future__ import annotations
import json, tempfile, threading, unittest
from pathlib import Path
from bridge_slices.session.store import SessionStore, normalize_record
from bridge_slices.session.binding import session_key, rotate_session_on_compaction


class StoreTest(unittest.TestCase):
    def test_normalize_record_fields(self):
        self.assertIsNone(normalize_record("x"))
        self.assertIsNone(normalize_record({"conversationId": ""}))
        rec = normalize_record({"conversationId": "c1", "lastStepIdx": 3, "lastMessageCount": 5,
                                "engine": "acp", "profile": "work", "updatedAt": 100,
                                "digestBoundary": {"n": 1}, "digestSummaryId": "s1",
                                "systemPromptHash": "h", "systemPromptUpdates": [1],
                                "sync": {"version": 1}, "freshConversation": True, "junk": 1})
        self.assertEqual(rec["conversationId"], "c1"); self.assertEqual(rec["lastStepIdx"], 3)
        self.assertEqual(rec["engine"], "acp"); self.assertNotIn("junk", rec); self.assertTrue(rec["freshConversation"])
        defaults = normalize_record({"conversationId": "c2"})
        self.assertEqual(defaults["lastStepIdx"], -1); self.assertEqual(defaults["lastMessageCount"], 0)
        bad = normalize_record({"conversationId": "c3", "lastStepIdx": "x", "lastMessageCount": True})
        self.assertEqual(bad["lastStepIdx"], -1); self.assertEqual(bad["lastMessageCount"], 0)

    def test_atomic_load_tolerates_corrupt_and_set_get_delete_clear(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "sessions.json"
            path.write_text("{corrupt")
            store = SessionStore(path)
            self.assertEqual(store.snapshot(), {})
            store.set("k1", {"conversationId": "c1", "engine": "acp", "profile": "p1"})
            store.set("k2", {"conversationId": "c2", "engine": "stream-json", "profile": "p1"})
            self.assertEqual(store.get("k1")["conversationId"], "c1")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            data = json.loads(path.read_text())
            self.assertEqual(set(data), {"k1", "k2"})
            store2 = SessionStore(path)
            self.assertEqual(store2.get("k2")["engine"], "stream-json")
            self.assertEqual(store.clear(engine="acp"), 1)
            self.assertIsNone(store.get("k1")); self.assertIsNotNone(store2.reload() or store2.get("k2"))
            self.assertEqual(store.clear_all(), 1)
            self.assertEqual(json.loads(path.read_text()), {})

    def test_merge_preserves_other_process_keys(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "sessions.json"
            a, b = SessionStore(path), SessionStore(path)
            a.set("ka", {"conversationId": "ca"})
            b.set("kb", {"conversationId": "cb"})  # b re-reads disk before write, keeps ka
            fresh = SessionStore(path)
            self.assertEqual(set(fresh.keys()), {"ka", "kb"})
            a.delete("ka")
            fresh2 = SessionStore(path)
            self.assertEqual(set(fresh2.keys()), {"kb"})

    def test_concurrent_writes_thread_safe(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "sessions.json"
            store = SessionStore(path)
            def writer(i):
                for j in range(10):
                    store.set(f"k{i}-{j}", {"conversationId": f"c{i}-{j}"})
            threads = [threading.Thread(target=writer, args=(i,)) for i in range(4)]
            [t.start() for t in threads]; [t.join() for t in threads]
            self.assertEqual(len(SessionStore(path).keys()), 40)

    def test_binding_keys_and_clear_and_rotation(self):
        self.assertEqual(session_key({"sessionId": "s1"}, "/w", engine="acp", profile=None), "sid:s1@acp")
        self.assertEqual(session_key(None, "/w", engine="stream-json", lean=True, profile="work"), "cwd:/w@lean@profile:work")
        self.assertEqual(session_key({"session_id": "s2"}, "/w", env={"AGY_PROFILE": "p2"}), "sid:s2@profile:p2")
        self.assertEqual(session_key({}, "/w", env={"AGY_PROFILE": ""}), "cwd:/w")
        with tempfile.TemporaryDirectory() as td:
            store = SessionStore(Path(td) / "s.json")
            store.set("k", {"conversationId": "c"})
            pending = set()
            self.assertEqual(rotate_session_on_compaction(store, "k", pending), "c")
            self.assertIn("k", pending); self.assertIsNone(store.get("k"))
            self.assertIsNone(rotate_session_on_compaction(store, "missing", pending))


if __name__ == "__main__":
    unittest.main()
