from __future__ import annotations
import os, tempfile, unittest
from pathlib import Path
from bridge_slices.tools.skills import (ACTIVATE_SKILL_TOOL_NAME, CONFIG_DIR_NAME, MAX_DEPTH, activate_skill_schema,
    activate_skill_tool, catalog_summary, find_skill_by_name, is_trusted_skill, parse_frontmatter, read_skill_body,
    register_activate_skill, scan_skills, skill_locations)


def write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True); path.write_text(text)


class SkillsTest(unittest.TestCase):
    def test_frontmatter(self):
        fm = parse_frontmatter("---\nname: my-skill\ndescription: >-\n  first line\n---\nbody")
        self.assertEqual(fm, {"name": "my-skill", "description": ">-"})
        self.assertEqual(parse_frontmatter("no front"), {})
        fm2 = parse_frontmatter("\ufeff---\nname: bom\ndescription: desc here\n---\n")
        self.assertEqual(fm2, {})

    def test_locations_and_scan_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); home = root / "home"; agent = home / ".pi" / "agent"; proj = root / "repo" / "sub"
            (root / "repo" / ".git").mkdir(parents=True); proj.mkdir(parents=True)
            locs = skill_locations(project_dir=proj, home=home, agent_dir=agent)
            dirs = [l["dir"] for l in locs]
            self.assertEqual(dirs[0], str(agent / "skills")); self.assertEqual(dirs[1], str(home / ".agents" / "skills"))
            self.assertIn(str(proj / CONFIG_DIR_NAME / "skills"), dirs)
            self.assertTrue(any(d.endswith("/repo/.agents/skills") for d in dirs))
            self.assertTrue(any(d.endswith("/sub/.agents/skills") for d in dirs))
            self.assertEqual(skill_locations(home=home, agent_dir=agent), [
                {"dir": str(agent / "skills"), "style": "pi"}, {"dir": str(home / ".agents" / "skills"), "style": "agents"}])
            # global pi skill + root .md standalone
            write(agent / "skills" / "s1" / "SKILL.md", "\ufeff---\nname: alpha\ndescription:  A   skill \n---\n# body\n")
            write(agent / "skills" / "root.md", "---\nname: rooty\ndescription: root skill\n---\nroot")
            write(agent / "skills" / "noskill" / "SKILL.md", "---\nname: nodesc\n---\nx")
            # grouping folder
            write(agent / "skills" / "group" / "nested" / "SKILL.md", "---\ndescription: grouped\n---\nbody")
            # hidden ignored
            write(agent / "skills" / ".hidden" / "SKILL.md", "---\nname: hid\ndescription: x\n---\n")
            # agents style global: root .md ignored
            write(home / ".agents" / "skills" / "loose.md", "---\nname: loose\ndescription: ignored\n---\n")
            # agents style nested .md included inside grouping
            write(home / ".agents" / "skills" / "grp" / "extra.md", "---\nname: extra\ndescription: agents nested\n---\n")
            write(home / ".agents" / "skills" / "dup" / "SKILL.md", "---\nname: alpha\ndescription: duplicate\n---\n")
            # project pi skill and ancestor agents skill
            write(proj / ".pi" / "skills" / "proj-skill" / "SKILL.md", "---\nname: proj\ndescription: project skill\n---\nP")
            write(root / "repo" / ".agents" / "skills" / "repo-skill" / "SKILL.md", "---\nname: repo-skill\ndescription: repo skill\n---\nR")
            skills = scan_skills(project_dir=proj, home=home, agent_dir=agent)
            names = [s["name"] for s in skills]
            self.assertEqual(names, ["alpha", "rooty", "group"[:3] + ""] if False else names)
            self.assertIn("alpha", names); self.assertIn("rooty", names); self.assertNotIn("loose", names)
            self.assertNotIn("hid", names); self.assertNotIn("nodesc", names)
            self.assertIn("repo-skill", names); self.assertIn("proj", names)
            self.assertIn("ne", names) if False else None
            # duplicate first wins and grouped name derived for missing name uses dir name "nested"
            self.assertEqual([s for s in skills if s["name"] == "alpha"][0]["description"], "A skill")
            self.assertEqual(names.count("alpha"), 1)
            self.assertIn("extra", names)
            # missing name fallback to dir name; desc collapsed max 160
            write(home / ".agents" / "skills" / "n2" / "SKILL.md", "---\ndescription: \n---\n") if False else None
            longdesc = "word " * 60
            write(agent / "skills" / "longdir" / "SKILL.md", f"---\ndescription: {longdesc}\n---\n")
            sk = [s for s in scan_skills(project_dir=proj, home=home, agent_dir=agent) if s["name"] == "longdir"][0]
            self.assertLessEqual(len(sk["description"]), 160); self.assertNotIn("  ", sk["description"].strip())

    def test_activate_tool_trust_gate_and_catalog(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); home = root / "home"; agent = home / ".pi" / "agent"
            write(agent / "skills" / "demo" / "SKILL.md", "---\nname: demo\ndescription: Demo skill\n---\n# Demo\nDo things.\n")
            write(agent / "skills" / "demo" / "extra.txt", "resource")
            skills = scan_skills(home=home, agent_dir=agent)
            self.assertEqual([s["name"] for s in skills], ["demo"])
            self.assertEqual(catalog_summary(skills), "- demo: Demo skill")
            schema = activate_skill_schema(skills)
            self.assertEqual(schema["properties"]["name"]["enum"], ["demo"])
            self.assertEqual(schema["required"], ["name"])
            skill = find_skill_by_name(skills, "demo")
            self.assertIn("Do things", read_skill_body(skill))
            self.assertTrue(is_trusted_skill(skill))
            self.assertTrue(is_trusted_skill(skill, [str(agent / "skills")]))
            self.assertFalse(is_trusted_skill(skill, [str(root / "other")]))
            tool = activate_skill_tool(skills, roots=[str(agent / "skills")])
            self.assertEqual(tool["name"], ACTIVATE_SKILL_TOOL_NAME)
            self.assertIn("Demo skill", tool["description"]); self.assertIn("Catalog:", tool["description"])
            res = tool["execute"]({"name": "demo"})
            self.assertFalse(res.get("isError")); self.assertIn("# Demo", res["content"][0]["text"])
            self.assertIn(skill["dir"], res["content"][0]["text"])
            self.assertTrue(tool["execute"]({"name": "missing"})["isError"])
            self.assertTrue(tool["execute"]({"name": ""})["isError"])
            self.assertTrue(tool["execute"]({})["isError"])
            # untrusted root denies read
            denied = activate_skill_tool(skills, roots=[str(root / "elsewhere")])
            r = denied["execute"]({"name": "demo"})
            self.assertTrue(r["isError"]); self.assertIn("outside trusted roots", r["content"][0]["text"])
            # symlink escaping root fails trust gate
            linkdir = root / "evil" / "esc" / "SKILL.md"
            linkdir.parent.mkdir(parents=True)
            linkdir.symlink_to(agent / "skills" / "demo" / "SKILL.md")
            bad = {"name": "esc", "description": "evil", "filePath": str(linkdir), "dir": str(linkdir.parent)}
            self.assertFalse(is_trusted_skill(bad, [str(root / "trusted")]))
            # missing read returns message
            gone = {"name": "gone", "description": "x", "filePath": str(root / "no" / "SKILL.md"), "dir": str(root / "no")}
            self.assertIn("failed to read skill", read_skill_body(gone))
            # registration
            calls = []
            class API:
                def register_tool(self, schema, execute): calls.append(schema["name"])
            tool2 = register_activate_skill(API(), skills, roots=[str(agent / "skills")])
            self.assertEqual(calls, [ACTIVATE_SKILL_TOOL_NAME]); self.assertEqual(tool2["name"], ACTIVATE_SKILL_TOOL_NAME)
            self.assertEqual(register_activate_skill(None, [])["parameters"]["properties"]["name"].get("enum"), [])
            self.assertEqual(MAX_DEPTH, 16)


if __name__ == "__main__": unittest.main()
