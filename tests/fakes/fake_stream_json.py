#!/usr/bin/env python3
import json, os, signal, sys, time, threading
mode = os.environ.get("FAKE_SJ_MODE", "success")
args_file = os.environ.get("FAKE_SJ_ARGS")
if args_file:
    with open(args_file, "w") as f: json.dump(sys.argv[1:], f)

def emit(obj):
    sys.stdout.write(json.dumps(obj) + "\n"); sys.stdout.flush()

line = sys.stdin.readline()
user = json.loads(line) if line.strip() else {}
prompt = ""
try: prompt = user["message"]["content"][0]["text"]
except Exception: pass
conv = "conv-fake-1"
if mode == "success":
    print("Opening in existing browser session.")
    emit({"event": "init", "init": {"conversation_id": conv, "usage": {"input_tokens": 0, "output_tokens": 0}}})
    emit({"event": "step_update", "step_update": {"step_index": 0, "state": "ACTIVE", "step_type": "user_input", "text_delta": "ignored"}})
    emit({"event": "step_update", "step_update": {"step_index": 1, "state": "ACTIVE", "step_type": "agent_response", "text_delta": "Hello "}})
    emit({"event": "step_update", "step_update": {"step_index": 1, "state": "ACTIVE", "step_type": "agent_response", "thought_text": "plan"}})
    emit({"event": "step_update", "step_update": {"step_index": 2, "state": "ACTIVE", "step_type": "tool", "tool_name": "view_file", "tool_info": {"parameters": {"file_path": "README.md"}}}})
    emit({"event": "step_update", "step_update": {"step_index": 1, "state": "DONE", "step_type": "agent_response", "response_text": "Hello world",
          "usage": {"input_tokens": 100, "output_tokens": 20, "cache_read_tokens": 40, "total_tokens": 160}}})
    emit({"event": "result", "result": {"status": "SUCCESS", "response": "Hello world", "conversation_id": conv,
          "usage": {"input_tokens": 100, "output_tokens": 20, "cache_read_tokens": 40, "total_tokens": 160}}})
elif mode == "error":
    emit({"event": "init", "init": {"conversation_id": "conv-sj-2"}})
    emit({"event": "result", "result": {"status": "ERROR", "error": "backend unavailable", "conversation_id": "conv-sj-2"}})
elif mode == "system":
    emit({"event": "init", "init": {"conversation_id": "conv-sys"}})
    emit({"event": "step_update", "step_update": {"step_index": 1, "state": "ACTIVE", "step_type": "agent_response", "text_delta": "Hello "}})
    emit({"event": "step_update", "step_update": {"step_index": 1, "state": "ACTIVE", "step_type": "agent_response",
          "text_delta": "The following is a <SYSTEM_MESSAGE>secret</SYSTEM_MESSAGE>world"}})
    emit({"event": "result", "result": {"status": "SUCCESS", "response": "Hello The following is a <SYSTEM_MESSAGE>secret</SYSTEM_MESSAGE>world", "conversation_id": "conv-sys"}})
elif mode == "cancel":
    emit({"event": "init", "init": {"conversation_id": conv}})
    emit({"event": "step_update", "step_update": {"step_index": 1, "state": "ACTIVE", "step_type": "agent_response", "text_delta": "working"}})
    time.sleep(30)
elif mode == "stall":
    emit({"event": "init", "init": {"conversation_id": conv}})
    time.sleep(30)
elif mode == "eof":
    emit({"event": "init", "init": {"conversation_id": conv}})
    sys.exit(0)
