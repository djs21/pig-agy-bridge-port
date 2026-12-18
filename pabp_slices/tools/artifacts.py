"""Read-only artifact scan over one agy conversation's brain directory."""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

EXT_TO_MEDIA = {
    "png": "image", "jpg": "image", "jpeg": "image", "gif": "image", "webp": "image", "svg": "image", "bmp": "image",
    "mp3": "audio", "wav": "audio", "ogg": "audio", "m4a": "audio", "flac": "audio",
    "mp4": "video", "mov": "video", "webm": "video", "mkv": "video",
    "pdf": "pdf", "md": "markdown", "markdown": "markdown", "txt": "text", "csv": "text", "json": "text",
}
SCAN_ROOTS = [(None, "conversation"), (".tempmediaStorage", "generated"), (".user_uploaded", "uploaded")]


def media_type_for(name: str) -> str:
    ext = Path(name).suffix[1:].lower()
    return EXT_TO_MEDIA.get(ext, "other")


def is_skipped_name(name: str) -> bool:
    return name.startswith(".") or name.endswith(".metadata.json")


def contained_in(root: str, candidate: str) -> bool:
    try:
        rel = os.path.relpath(candidate, root)
    except ValueError:
        return False
    return rel == "." or (not rel.startswith("..") and not os.path.isabs(rel))


def list_agy_artifacts(conversation_dir: str | Path) -> list[dict[str, Any]]:
    try:
        root = os.path.realpath(str(conversation_dir))
    except OSError:
        return []
    if not os.path.isdir(root):
        return []
    by_path: dict[str, dict[str, Any]] = {}
    for sub, kind in SCAN_ROOTS:
        directory = root if sub is None else os.path.join(root, sub)
        try:
            names = os.listdir(directory)
        except OSError:
            continue
        for name in names:
            if is_skipped_name(name):
                continue
            full = os.path.join(directory, name)
            try:
                if os.path.islink(full) or not os.path.isfile(full):
                    continue
                canonical = os.path.realpath(full)
                if not contained_in(root, canonical):
                    continue
                st = os.stat(canonical)
                if not os.path.isfile(canonical):
                    continue
            except OSError:
                continue
            if canonical in by_path:
                continue
            by_path[canonical] = {"name": name, "absolutePath": canonical, "kind": kind,
                                  "mediaType": media_type_for(name), "bytes": st.st_size,
                                  "modifiedMs": st.st_mtime * 1000}
    return sorted(by_path.values(), key=lambda a: a["modifiedMs"], reverse=True)


def artifact_open_command(platform: str | None = None, env: dict[str, str] | None = None) -> dict[str, str] | None:
    import os
    e = os.environ if env is None else env
    # Never open documents inside the PiG cells/extension runtime (headless/test
    # sessions): that can launch desktop apps like OnlyOffice on the user's seat.
    if e.get("PIG_CELL") or e.get("PI_CELL") or e.get("PIG_TEST") or e.get("PYTEST_CURRENT_TEST"):
        return None
    plat = platform or sys.platform
    if plat == "darwin":
        return {"cmd": "open"}
    if plat.startswith("linux"):
        if not (e.get("DISPLAY") or e.get("WAYLAND_DISPLAY")):
            return None
        return {"cmd": "xdg-open"}
    return None


def human_bytes(n: int | float) -> str:
    n = float(n or 0)
    if n < 1024: return f"{int(n)}B"
    if n < 1024 * 1024: return f"{n / 1024:.1f}KB"
    return f"{n / (1024 * 1024):.1f}MB"


def artifact_items(artifacts: list[dict[str, Any]]) -> list[dict[str, str]]:
    import time
    out = []
    for i, a in enumerate(artifacts):
        tm = time.localtime(a.get("modifiedMs", 0) / 1000.0)
        stamp = time.strftime("%Y-%m-%d %H:%M", tm)
        out.append({"value": str(i), "label": a["name"],
                    "description": f"{a['kind']} · {a['mediaType']} · {human_bytes(a['bytes'])} · {stamp}"})
    return out
