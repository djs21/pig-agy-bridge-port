#!/usr/bin/env python3
"""Minimal fake `agy acp` server for offline tests."""
import json, os, sys, threading, time

lock = threading.Lock()
sessions = {}
cancel_requested = threading.Event()
permission_reply = threading.Event()
permission_result = {}

def send(obj):
    with lock:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()

def reply(ident, result=None, error=None):
    msg = {"jsonrpc": "2.0", "id": ident}
    if error is not None:
        msg["error"] = error
    else:
        msg["result"] = result
    send(msg)

def notify(method, params):
    send({"jsonrpc": "2.0", "method": method, "params": params})

def handle_prompt(req_id, params):
    sid = params.get("sessionId")
    cancel_requested.clear()
    # request permission first when a tool call is modeled
    if os.environ.get("FAKE_ACP_MODE") == "permission":
        permission_reply.clear()
        send({"jsonrpc": "2.0", "id": 9001, "method": "session/request_permission",
              "params": {"sessionId": sid, "toolCall": {"toolCallId": "t1", "kind": "edit", "title": "Edit a.py"},
                         "options": [{"optionId": "allow1", "kind": "allow_once", "name": "Allow"},
                                     {"optionId": "reject1", "kind": "reject_once", "name": "Reject"}]}})
        permission_reply.wait(3)
        permission_result.clear()
    if os.environ.get("FAKE_ACP_MODE") == "tool":
        notify("session/update", {"sessionId": sid, "update": {
            "sessionUpdate": "tool_call", "toolCallId": "call-1", "title": "Run command",
            "kind": "execute", "status": "in_progress", "name": "run_command",
            "rawInput": {"CommandLine": "git status --short", "toolSummary": "Check git"}}})
        notify("session/update", {"sessionId": sid, "update": {
            "sessionUpdate": "tool_call_update", "toolCallId": "call-1", "status": "completed",
            "content": [{"type": "content", "content": {"type": "text", "text": "old agy output"}}]}})
        notify("session/update", {"sessionId": sid, "update": {
            "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Done"}}})
        payload = {"stopReason": "end_turn"}
        if os.environ.get("FAKE_ACP_USAGE") == "exact":
            payload["usage"] = {"inputTokens": 10, "outputTokens": 5, "totalTokens": 15}
        reply(req_id, payload)
        return
    if os.environ.get("FAKE_ACP_MODE") == "hang":
        while not cancel_requested.is_set():
            time.sleep(0.02)
        reply(req_id, {"stopReason": "cancelled"})
        return
    notify("session/update", {"sessionId": sid, "update": {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "Thinking "}}})
    notify("session/update", {"sessionId": sid, "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Hello "}}})
    notify("session/update", {"sessionId": sid, "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "world"}}})
    notify("session/update", {"sessionId": sid, "update": {"sessionUpdate": "usage_update", "used": 1234}})
    payload = {"stopReason": "end_turn"}
    if os.environ.get("FAKE_ACP_USAGE") == "exact":
        payload["usage"] = {"inputTokens": 10, "outputTokens": 5, "totalTokens": 15}
    elif os.environ.get("FAKE_ACP_USAGE") == "aggregate":
        payload["usage"] = {"inputTokens": 155274, "outputTokens": 18861,
                            "cachedReadTokens": 2491107, "totalTokens": 2665242}
    reply(req_id, payload)

def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        method = msg.get("method")
        ident = msg.get("id")
        params = msg.get("params") or {}
        if method is None:
            if ident == 9001:
                permission_result["result"] = msg.get("result")
                permission_reply.set()
            continue
        if method == "initialize":
            if os.environ.get("FAKE_ACP_AUTH") == "1":
                reply(ident, error={"code": -32000, "message": "auth required", "data": {"message": "sign in"}})
                continue
            reply(ident, {"protocolVersion": 1, "agentInfo": {"name": "fake-agy", "version": "1.5.3"}})
        elif method == "session/new":
            sid = f"sess-{len(sessions)+1}"
            sessions[sid] = {"cwd": params.get("cwd")}
            if os.environ.get("FAKE_ACP_HANG_NEW") == "1":
                continue
            reply(ident, {"sessionId": sid, "configOptions": [{"id": "model", "currentValue": "x"}]})
        elif method == "session/load":
            sid = params.get("sessionId")
            if os.environ.get("FAKE_ACP_LOAD_FAIL") == "1":
                reply(ident, error={"code": -32602, "message": "unknown session"})
                continue
            notify("session/update", {"sessionId": sid, "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "REPLAYED HISTORY"}}})
            reply(ident, {"configOptions": []})
        elif method == "session/set_config_option":
            reply(ident, {"configOptions": [{"id": params.get("configId"), "currentValue": params.get("value")}]})
        elif method == "session/prompt":
            threading.Thread(target=handle_prompt, args=(ident, params), daemon=True).start()
        elif method == "session/cancel":
            cancel_requested.set()
        elif method == "session/close":
            reply(ident, {})
        else:
            reply(ident, error={"code": -32601, "message": "unknown"})

if __name__ == "__main__":
    main()
