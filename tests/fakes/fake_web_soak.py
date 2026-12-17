#!/usr/bin/env python3
import json, os, sys, time
print(json.dumps({"event":"step_update","step_update":{"step_type":"tool","state":"DONE","tool_name":"search_web"}}), flush=True)
print(json.dumps({"event":"result","result":{"status":"SUCCESS","response":"ok"}}), flush=True)
