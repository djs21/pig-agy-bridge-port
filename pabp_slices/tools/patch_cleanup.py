"""Legacy pi.invokeTool patch status and version-guarded restore."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

PACKAGE_NAME = "@earendil-works/pi-coding-agent"

INVOKE_METHOD = '''    /**
     * LOCAL PATCH (pi-antigravity-bridge): invoke a registered tool by name
     * out-of-band and return its result. The tool wrapper synthesizes ctx via
     * its ctxFactory when none is passed. Not upstream pi (yet).
     */
    async invokeTool(name, args = {}, options = {}) {
        const tool = this._toolRegistry.get(name);
        if (!tool) {
            throw new Error(`invokeTool: tool "${name}" not found in registry`);
        }
        const toolCallId = options.toolCallId ?? `invokeTool:${name}:${Date.now()}`;
        return tool.execute(toolCallId, args, options.signal ?? undefined, options.onUpdate);
    }
'''

PATCH_FILES: list[dict[str, Any]] = [
    {"file": "core/agent-session.js", "sites": [
        {"file": "core/agent-session.js",
         "anchor": "    getToolDefinition(name) {\n        return this._toolDefinitions.get(name)?.definition;\n    }\n",
         "insertion": INVOKE_METHOD, "sentinel": "async invokeTool(name, args = {}, options = {}) {"},
        {"file": "core/agent-session.js", "anchor": "            refreshTools: () => this._refreshToolRegistry(),\n",
         "insertion": "            invokeTool: (name, args, options) => this.invokeTool(name, args, options),\n",
         "sentinel": "invokeTool: (name, args, options) => this.invokeTool(name, args, options),"},
    ]},
    {"file": "core/extensions/runner.js", "sites": [
        {"file": "core/extensions/runner.js", "anchor": "        this.runtime.refreshTools = actions.refreshTools;\n",
         "insertion": "        this.runtime.invokeTool = actions.invokeTool;\n",
         "sentinel": "this.runtime.invokeTool = actions.invokeTool;"},
        {"file": "core/extensions/runner.js",
         "anchor": "    getActiveTools() {\n        this.assertActive();\n        return this.runtime.getActiveTools();\n    }\n",
         "insertion": "    invokeTool(name, args, options) {\n        this.assertActive();\n        return this.runtime.invokeTool(name, args, options);\n    }\n",
         "sentinel": "return this.runtime.invokeTool(name, args, options);"},
    ]},
    {"file": "core/extensions/types.d.ts", "sites": [
        {"file": "core/extensions/types.d.ts", "anchor": "    getAllTools(): ToolInfo[];\n",
         "insertion": ("    /**\n     * LOCAL PATCH (pi-antigravity-bridge): invoke a registered tool by name\n"
                       "     * out-of-band and return { content, details, isError? }. ctx is synthesized.\n"
                       "     */\n    invokeTool(name: string, args?: Record<string, unknown>, options?: "
                       "{ toolCallId?: string; signal?: AbortSignal; onUpdate?: (update: unknown) => void }): "
                       "Promise<{ content: unknown[]; details: unknown; isError?: boolean }>;\n"),
         "sentinel": "invokeTool(name: string, args?: Record<string, unknown>"},
    ]},
    {"file": "core/extensions/loader.js", "sites": [
        {"file": "core/extensions/loader.js",
         "anchor": "        getAllTools() {\n            assertActive();\n            return runtime.getAllTools();\n        },\n",
         "insertion": "        invokeTool(name, args, options) {\n            assertActive();\n            return runtime.invokeTool(name, args, options);\n        },\n",
         "sentinel": "return runtime.invokeTool(name, args, options);"},
    ]},
]

ENTRY_REDIRECT = {
    "file": "bundle/cli.js", "probe": "chunks/", "sentinel": 'import "../cli.js";',
    "content": ('#!/usr/bin/env node\n// LOCAL PATCH (pi-antigravity-bridge): redirect pi\'s bundled entry to the\n'
                '// modular runtime under dist/, where the invokeTool patch sites take effect.\n'
                '// Restore via /agy patch restore. See docs/PI-INVOKETOOL-PATCH.md.\n'
                'import "../cli.js";\nimport "../cli.js";\n'),
}
ALL_SITES = [s for f in PATCH_FILES for s in f["sites"]]


def patch_backup_dir() -> Path:
    env = os.environ.get("AGY_BRIDGE_DIR")
    base = Path(env) if env else Path.home() / ".pi" / "agent" / "antigravity-bridge"
    return base / "pi-patch-backup"


def list_sites() -> list[dict[str, Any]]:
    return [dict(s) for s in ALL_SITES]


def _read_version(root: Path) -> str | None:
    try:
        pkg = json.loads((root / "package.json").read_text(encoding="utf-8"))
        if isinstance(pkg, dict) and pkg.get("name") == PACKAGE_NAME and isinstance(pkg.get("version"), str):
            return pkg["version"]
    except Exception:
        pass
    return None


def verify_root(root: str | Path | None) -> dict[str, str] | None:
    if not root:
        return None
    r = Path(root)
    version = _read_version(r)
    if not version:
        return None
    probe = r / "dist" / "core" / "agent-session.js"
    try:
        if "getToolDefinition(name)" not in probe.read_text(encoding="utf-8"):
            return None
    except Exception:
        return None
    for f in PATCH_FILES:
        if not (r / "dist" / f["file"]).exists():
            return None
    return {"root": str(r), "version": version}


def _candidate_argv(argv: list[str] | None = None) -> str | None:
    args = argv if argv is not None else __import__("sys").argv
    if len(args) < 2 or not args[1]:
        return None
    try:
        real = Path(os.path.realpath(args[1]))
        if real.parent.name == "dist":
            return str(real.parent.parent)
        if real.parent.name == "bundle" and real.parent.parent.name == "dist":
            return str(real.parent.parent.parent)
    except OSError:
        pass
    return None


def _candidate_npm_global() -> str | None:
    try:
        out = subprocess.check_output(["npm", "root", "-g"], stderr=subprocess.DEVNULL, text=True, timeout=10).strip()
        return str(Path(out) / PACKAGE_NAME)
    except Exception:
        return None


def _known_candidates() -> list[str]:
    out: list[str] = []
    if os.environ.get("PI_PACKAGE_ROOT"):
        out.append(os.environ["PI_PACKAGE_ROOT"])
    home = Path.home()
    out += [str(home / ".npm-global" / "lib" / "node_modules" / PACKAGE_NAME),
            f"/usr/local/lib/node_modules/{PACKAGE_NAME}", f"/usr/lib/node_modules/{PACKAGE_NAME}"]
    if os.environ.get("NVM_DIR"):
        out.append(str(Path(os.environ["NVM_DIR"]) / "lib" / "node_modules" / PACKAGE_NAME))
    return out


def find_pi_root(*, argv: list[str] | None = None, skip_npm: bool = False) -> dict[str, str] | None:
    tried: set[str] = set()
    def attempt(c: str | None) -> dict[str, str] | None:
        if not c or c in tried:
            return None
        tried.add(c)
        return verify_root(c)
    v = attempt(_candidate_argv(argv))
    if v: return v
    if not skip_npm:
        v = attempt(_candidate_npm_global())
        if v: return v
    for c in _known_candidates():
        v = attempt(c)
        if v: return v
    return None


def atomic_write(file_path: Path, content: str) -> None:
    mode = 0o644
    try:
        mode = file_path.stat().st_mode & 0o777
    except OSError:
        pass
    tmp = Path(f"{file_path}.{os.getpid()}.tmp")
    tmp.write_text(content, encoding="utf-8")
    os.chmod(tmp, mode)
    os.replace(tmp, file_path)


def _find_newest_backup(base: Path, prefer_version: str | None = None) -> dict[str, Any] | None:
    try:
        entries = list(base.iterdir())
    except OSError:
        return None
    best: dict[str, Any] | None = None
    for d in entries:
        ver_file = d / "VERSION"
        try:
            st = ver_file.stat()
            manifest = json.loads(ver_file.read_text(encoding="utf-8"))
            version = manifest.get("version") if isinstance(manifest, dict) else None
            if not isinstance(version, str):
                continue
            if prefer_version and version == prefer_version:
                return {"dir": str(d), "version": version}
            if best is None or st.st_mtime > best["mtime"]:
                best = {"dir": str(d), "version": version, "mtime": st.st_mtime}
        except Exception:
            continue
    return best


def patch_status(*, root: str | None = None, backup_base: str | None = None) -> dict[str, Any]:
    found = verify_root(root) if root else find_pi_root()
    if not found:
        return {"present": False, "missing": ["pi-root-not-found"]}
    missing: list[str] = []
    for f in PATCH_FILES:
        p = Path(found["root"]) / "dist" / f["file"]
        try:
            txt = p.read_text(encoding="utf-8")
        except OSError:
            missing.append(f["file"]); continue
        for site in f["sites"]:
            if site["sentinel"] not in txt:
                missing.append(f"{f['file']}:{site['sentinel'][:40]}")
    entry = Path(found["root"]) / "dist" / ENTRY_REDIRECT["file"]
    if entry.exists():
        try:
            if ENTRY_REDIRECT["sentinel"] not in entry.read_text(encoding="utf-8"):
                missing.append(ENTRY_REDIRECT["file"])
        except OSError:
            pass
    backup = _find_newest_backup(Path(backup_base) if backup_base else patch_backup_dir(), found["version"])
    out: dict[str, Any] = {"present": len(missing) == 0, "root": found["root"], "version": found["version"], "missing": missing}
    if backup:
        out["backupDir"] = backup["dir"]; out["backupVersion"] = backup["version"]
    return out


def apply_patch(*, root: str | None = None, backup_base: str | None = None) -> dict[str, Any]:
    found = verify_root(root) if root else find_pi_root()
    if not found:
        return {"present": False, "patched": False, "alreadyPresent": False, "changedFiles": [],
                "errors": ["pi-root-not-found"]}
    r = Path(found["root"]); version = found["version"]
    originals: dict[str, str] = {}
    planned: dict[str, str] = {}
    errors: list[str] = []
    for f in PATCH_FILES:
        rel = f["file"]
        p = r / "dist" / rel
        try:
            txt = p.read_text(encoding="utf-8"); originals[rel] = txt
        except OSError as exc:
            errors.append(f"{rel}: {exc}"); continue
        new = txt
        for site in f["sites"]:
            if site["sentinel"] in new:
                continue
            idx = new.find(site["anchor"])
            if idx < 0:
                errors.append(f"{rel}: anchor not found"); continue
            new = new[: idx + len(site["anchor"])] + site["insertion"] + new[idx + len(site["anchor"]):]
        planned[rel] = new
    entry_p = r / "dist" / ENTRY_REDIRECT["file"]
    entry_orig = None
    if entry_p.exists():
        try:
            entry_orig = entry_p.read_text(encoding="utf-8")
            originals[ENTRY_REDIRECT["file"]] = entry_orig
            if ENTRY_REDIRECT["sentinel"] not in entry_orig:
                planned[ENTRY_REDIRECT["file"]] = ENTRY_REDIRECT["content"]
        except OSError as exc:
            errors.append(f"{ENTRY_REDIRECT['file']}: {exc}")
    if errors:
        return {"present": False, "patched": False, "alreadyPresent": False, "root": str(r), "version": version,
                "changedFiles": [], "errors": errors}
    changed = []
    for rel, new in planned.items():
        p = r / "dist" / rel
        cur = p.read_text(encoding="utf-8")
        if cur != new:
            changed.append(rel)
    if not changed:
        return {"present": True, "patched": False, "alreadyPresent": True, "root": str(r), "version": version,
                "changedFiles": [], "errors": []}
    base = Path(backup_base) if backup_base else patch_backup_dir()
    bdir = base / f"pi-{version}-{int(__import__('time').time() * 1000)}"
    bdir.mkdir(parents=True, exist_ok=True)
    (bdir / "VERSION").write_text(json.dumps({"version": version, "package": PACKAGE_NAME}), encoding="utf-8")
    for rel, orig in originals.items():
        dst = bdir / rel; dst.parent.mkdir(parents=True, exist_ok=True); dst.write_text(orig, encoding="utf-8")
    try:
        for rel in changed:
            if rel == ENTRY_REDIRECT["file"]:
                continue
            atomic_write(r / "dist" / rel, planned[rel])
        if ENTRY_REDIRECT["file"] in changed:
            atomic_write(r / "dist" / ENTRY_REDIRECT["file"], planned[ENTRY_REDIRECT["file"]])
    except OSError as exc:
        return {"present": False, "patched": False, "alreadyPresent": False, "root": str(r), "version": version,
                "changedFiles": changed, "backupDir": str(bdir), "errors": [str(exc)]}
    return {"present": True, "patched": True, "alreadyPresent": False, "root": str(r), "version": version,
            "changedFiles": changed, "backupDir": str(bdir), "errors": []}


def restore_patch(*, root: str | None = None, backup_base: str | None = None) -> dict[str, Any]:
    found = verify_root(root) if root else find_pi_root()
    if not found:
        return {"ok": False, "restoredFiles": [], "reason": "could not locate the running pi package root to restore into."}
    r = Path(found["root"]); version = found["version"]
    backup = _find_newest_backup(Path(backup_base) if backup_base else patch_backup_dir(), version)
    if not backup:
        return {"ok": False, "restoredFiles": [], "reason": "no backup found; nothing to restore."}
    if backup["version"] != version:
        return {"ok": False, "restoredFiles": [], "backupDir": backup["dir"],
                "reason": (f"refusing restore: backup is from pi {backup['version']} but installed pi is {version}. "
                           "Restoring across versions would downgrade pi's shipped core files.")}
    restored = []
    for rel in [f["file"] for f in PATCH_FILES] + [ENTRY_REDIRECT["file"]]:
        src = Path(backup["dir"]) / rel; dst = r / "dist" / rel
        if not src.exists():
            continue
        try:
            atomic_write(dst, src.read_text(encoding="utf-8")); restored.append(rel)
        except OSError as exc:
            return {"ok": False, "restoredFiles": restored, "backupDir": backup["dir"],
                    "reason": f"failed restoring {rel}: {exc}"}
    return {"ok": True, "restoredFiles": restored, "backupDir": backup["dir"]}


def patch_action(kind: str) -> dict[str, str]:
    return {"kind": kind}


def session_start_patch_action(*, missing: bool, live: bool, declined: bool, has_ui: bool) -> dict[str, str]:
    if live: return {"kind": "proceed"}
    if not missing: return {"kind": "notify-restart"}
    if declined: return {"kind": "silent"}
    if has_ui: return {"kind": "ask"}
    return {"kind": "headless-skip"}
