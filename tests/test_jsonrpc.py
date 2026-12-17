from __future__ import annotations
import json, threading, time, unittest
from bridge_slices.engine.acp.jsonrpc import (
    JsonRpcResponseError, JsonRpcSession, JsonRpcTimeoutError,
)


class JsonRpcTest(unittest.TestCase):
    def test_partial_chunks_multi_frame_noise_and_malformed(self):
        sent = []
        notes, errors = [], []
        session = JsonRpcSession(sent.append, on_notification=lambda m, p: notes.append((m, p)),
                                 on_parse_error=errors.append)
        frame = json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": {"n": 1}})
        noise = "Opening in existing browser session.\n"
        glued = "Opening in existing browser session." + json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": {"n": 2}})
        session.feed(frame[:10])
        session.feed(frame[10:] + "\n" + noise + "not json\n" + glued + "\n")
        self.assertEqual(notes, [("session/update", {"n": 1}), ("session/update", {"n": 2})])
        self.assertEqual(len(errors), 1)
        self.assertEqual(len(sent), 0)

    def test_request_response_error_timeout_and_abort(self):
        sent = []
        def fake_send(frame):
            sent.append(json.loads(frame))
            msg = sent[-1]
            if msg.get("method") == "ok":
                session.feed(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"x": 1}}) + "\n")
            elif msg.get("method") == "err":
                session.feed(json.dumps({"jsonrpc": "2.0", "id": msg["id"],
                                         "error": {"code": -32001, "message": "nope", "data": {"k": 1}}}) + "\n")
        session = JsonRpcSession(fake_send)
        self.assertEqual(session.request("ok", {"a": 1}, 1000), {"x": 1})
        with self.assertRaises(JsonRpcResponseError) as ctx:
            session.request("err", {}, 1000)
        self.assertEqual(ctx.exception.code, -32001)
        self.assertEqual(ctx.exception.data, {"k": 1})
        with self.assertRaises(JsonRpcTimeoutError):
            session.request("silent", {}, 60)
        self.assertEqual(session.pending_count, 0)
        session.abort_all("bye")
        with self.assertRaises(Exception) as ctx2:
            session.request("ok", {}, 100)
        self.assertIn("connection aborted", str(ctx2.exception))

    def test_server_request_answered_and_unsupported(self):
        sent = []
        session = JsonRpcSession(sent.append, on_request=lambda method, params: {"echo": params} if method == "ping" else (_ for _ in ()).throw(ValueError("no")))
        session.feed(json.dumps({"jsonrpc": "2.0", "id": 7, "method": "ping", "params": {"a": 1}}) + "\n")
        session.feed(json.dumps({"jsonrpc": "2.0", "id": 8, "method": "bad"}) + "\n")
        deadline = time.time() + 1
        while len(sent) < 2 and time.time() < deadline:
            time.sleep(0.01)
        by_id = {m["id"]: m for m in (json.loads(x) for x in sent)}
        self.assertEqual(by_id[7]["result"], {"echo": {"a": 1}})
        self.assertEqual(by_id[8]["error"]["code"], -32000)

    def test_overflow_aborts_pending(self):
        overflowed = []
        session = JsonRpcSession(lambda f: None, on_overflow=overflowed.append)
        session._line_buf = "x" * (32 * 1024 * 1024)
        session.feed("y")
        self.assertTrue(overflowed)
        self.assertTrue(session.is_aborted())


if __name__ == "__main__":
    unittest.main()
