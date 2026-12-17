from __future__ import annotations
import json, os, tempfile, unittest
from unittest import mock
from pathlib import Path
from bridge_slices.mcp import catalog as c
from bridge_slices.tools.direct_tools import read_direct_tools, resolve_direct_tool_extras


def tool(name, source="extension", path="ext:x", desc=None):
    return {"name": name, "description": desc or f"{name} desc", "parameters": {"type": "object", "properties": {"a": {"type": "string"}}},
            "sourceInfo": {"source": source, "path": path}}


TOOLS = [tool("read", "builtin", "builtin:read"), tool("bash", "builtin", "builtin:bash"),
         tool("codemode", "builtin", "builtin:codemode"), tool("my_ext"),
         tool("bridge_call_tool"), tool("antigravity"),
         tool("mcp_adapter", "pi-mcp-adapter", "mcp"),
         tool("mcp_core", "builtin", "builtin:mcp")]


class CatalogTest(unittest.TestCase):
    def test_bridged_pi_tools_modes(self):
        active = [t["name"] for t in TOOLS]
        self.assertEqual(c.bridged_pi_tools(TOOLS, active, "none", set(), "acp"), [])
        names = lambda **kw: [t["name"] for t in c.bridged_pi_tools(TOOLS, active, kw["mode"], kw.get("hidden", set()), kw.get("engine", "acp"))]
        self.assertEqual(names(mode="all", engine="acp"), ["read", "bash", "codemode", "my_ext", "mcp_adapter", "mcp_core"])
        self.assertEqual(names(mode="all", engine="stream-json"), ["codemode", "my_ext", "mcp_adapter", "mcp_core"])
        self.assertEqual(names(mode="all", engine="acp", hidden={"read"}), ["bash", "codemode", "my_ext", "mcp_adapter", "mcp_core"])
        self.assertEqual(names(mode="mcp"), ["mcp_adapter", "mcp_core"])
        self.assertEqual(names(mode="codemode"), ["codemode", "my_ext", "mcp_adapter", "mcp_core"])
        # active set is authoritative
        self.assertEqual([t["name"] for t in c.bridged_pi_tools(TOOLS, ["read"], "all", set(), "acp")], ["read"])

    def test_partition_and_catalog_split(self):
        direct, proxied = c.partition_bridge_tools([tool("read"), tool("my_ext"), tool("codemode")], {"my_ext"})
        self.assertEqual([t["name"] for t in direct], ["read", "my_ext"])
        self.assertEqual([t["name"] for t in proxied], ["codemode"])
        res = c.bridge_catalog_split([tool("read"), tool("my_ext"), tool("codemode")], mode="all", lean=False, extras={"my_ext"})
        self.assertEqual([d["name"] for d in res["directDefs"]], ["read", "my_ext"])
        self.assertEqual([t["name"] for t in res["proxiedForInfo"]], ["codemode"])
        lean = c.bridge_catalog_split([tool("read"), tool("my_ext")], mode="all", lean=True, extras={"my_ext"})
        self.assertEqual([d["name"] for d in lean["directDefs"]], ["read"])
        self.assertEqual([t["name"] for t in lean["proxiedForInfo"]], ["read", "my_ext"])
        cm = c.bridge_catalog_split([tool("read"), tool("my_ext"), tool("codemode")], mode="codemode", lean=False)
        self.assertEqual([d["name"] for d in cm["directDefs"]], ["codemode"])
        self.assertEqual([t["name"] for t in cm["proxiedForInfo"]], ["read", "my_ext"])
        cm_lean = c.bridge_catalog_split([tool("read"), tool("codemode")], mode="codemode", lean=True)
        self.assertEqual([t["name"] for t in cm_lean["proxiedForInfo"]], ["read", "codemode"])
        bad = {"name": "x", "parameters": {"a": set()}}
        self.assertEqual(c.serialize_tool_schema(bad["parameters"]), c.DEFAULT_INPUT_SCHEMA)
        self.assertEqual(c.serialize_tool_schema(None), c.DEFAULT_INPUT_SCHEMA)

    def test_info_and_call_definitions_and_parsing(self):
        info = c.bridge_tool_info_def([tool("my_ext"), tool("other")])
        self.assertEqual(info["name"], "bridge_tool_info")
        self.assertIn("Available extension tools (2): my_ext, other", info["description"])
        self.assertEqual(info["inputSchema"]["required"], ["names"])
        call = c.bridge_call_tool_def()
        self.assertEqual(call["name"], "bridge_call_tool")
        self.assertEqual(call["inputSchema"]["required"], ["name"])
        formatted = c.format_bridge_tool_info([tool("my_ext", desc="does things")], ["my_ext"])
        self.assertFalse(formatted["isError"])
        self.assertIn("### my_ext\ndoes things", formatted["content"][0]["text"])
        self.assertIn("Parameters schema", formatted["content"][0]["text"])
        star = c.format_bridge_tool_info([tool("a"), tool("b")], ["*"])
        self.assertEqual(star["content"][0]["text"], "Available extension tools (2): a, b")
        miss = c.format_bridge_tool_info([tool("a")], ["zzz"])
        self.assertTrue(miss["isError"]); self.assertIn("Unknown or inactive tools: zzz", miss["content"][0]["text"])
        empty = c.format_bridge_tool_info([], [])
        self.assertTrue(empty["isError"])
        many = c.format_bridge_tool_info([tool(f"t{i}") for i in range(25)], [f"t{i}" for i in range(25)])
        self.assertIn("truncated to first 20", many["content"][0]["text"])
        req = c.parse_bridge_call_request({"name": "my_ext", "arguments_json": '{"x":1}'}, [tool("my_ext")])
        self.assertEqual(req, {"ok": True, "name": "my_ext", "args": {"x": 1}})
        self.assertEqual(c.parse_bridge_call_request({"name": "my_ext"}, [tool("my_ext")])["args"], {})
        self.assertEqual(c.parse_bridge_call_request({"name": "my_ext", "arguments_json": {"a": 2}}, [tool("my_ext")])["args"], {"a": 2})
        for raw, needle in [({}, "non-empty"), ({"name": "bridge_call_tool"}, "not active"),
                            ({"name": "my_ext", "arguments_json": "[1]"}, "decode to a JSON object"),
                            ({"name": "my_ext", "arguments_json": "[bad"}, "invalid arguments_json"),
                            ({"name": "my_ext", "arguments_json": 42}, "stringified")]:
            out = c.parse_bridge_call_request(raw, [tool("my_ext")])
            self.assertFalse(out["ok"]); self.assertIn(needle, out["error"])

    def test_direct_tools_parser_and_gates(self):
        with tempfile.TemporaryDirectory() as td:
            data = Path(td) / ".pi" / "extensions-data" / "estebanforge" / "pi-antigravity-bridge"
            data.mkdir(parents=True)
            (data / "direct-tools.txt").write_text("\ufeff# comment\n my_tool \n\nother\nmy_tool\n")
            with mock.patch.dict(os.environ, {"HOME": td}):
                self.assertEqual(read_direct_tools(), {"my_tool", "other"})
                self.assertEqual(resolve_direct_tool_extras("acp", False), {"my_tool", "other"})
                self.assertEqual(resolve_direct_tool_extras("acp", True), set())
                self.assertEqual(resolve_direct_tool_extras("stream-json", False), set())


if __name__ == "__main__":
    unittest.main()
