"""Cleanup of detected old managed agy-acp installer artifacts."""
from __future__ import annotations

import os
import shutil
from pathlib import Path


def default_managed_acp_root() -> Path:
    return Path(os.path.expanduser("~")) / ".local" / "opt" / "agy-acp"


def _is_regular_file(path: Path) -> bool:
    try:
        return path.is_file() and not path.is_symlink()
    except OSError:
        return False


def _is_real_dir(path: Path) -> bool:
    try:
        return path.is_dir() and not path.is_symlink()
    except OSError:
        return False


def cleanup_managed_acp_install(root: str | Path | None = None) -> dict[str, object]:
    root_path = Path(root) if root is not None else default_managed_acp_root()
    try:
        if not _is_real_dir(root_path):
            return {"removedBuilds": [], "rootRemoved": False}
    except OSError:
        return {"removedBuilds": [], "rootRemoved": False}
    entries = list(root_path.iterdir())
    interrupted: set[str] = set()
    for entry in entries:
        if entry.name.startswith(".download-") and entry.name.endswith(".zip"):
            suffix = entry.name[len(".download-"):-len(".zip")]
            if suffix and _is_regular_file(entry):
                interrupted.add(suffix)
                try:
                    entry.unlink()
                except FileNotFoundError:
                    pass
    removed: list[str] = []
    for entry in entries:
        if not _is_real_dir(entry):
            continue
        if not _is_regular_file(entry / "agy_acp_server.par"):
            if entry.name in interrupted:
                try:
                    if not any(entry.iterdir()):
                        entry.rmdir()
                except OSError:
                    pass
            continue
        marked = (_is_regular_file(entry / "zip.sha256")
                  or _is_real_dir(entry / "localharness_external")
                  or entry.name in interrupted)
        if not marked:
            continue
        try:
            shutil.rmtree(entry)
            removed.append(entry.name)
        except FileNotFoundError:
            pass
    current = root_path / "current"
    try:
        if current.is_symlink():
            target = (root_path / os.readlink(current)).resolve()
            if target.parent == root_path.resolve() and target.name in removed:
                current.unlink()
    except OSError:
        pass
    root_removed = False
    try:
        if not any(root_path.iterdir()):
            root_path.rmdir()
            root_removed = True
    except FileNotFoundError:
        root_removed = True
    except OSError:
        pass
    return {"removedBuilds": removed, "rootRemoved": root_removed}
