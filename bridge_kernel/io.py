"""Atomic and safe filesystem helpers shared by all slices."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any


def _resolve_target(file_path: Path) -> Path:
    """Follow an existing symlink to its target; dangling links resolve one hop."""
    try:
        return file_path.resolve(strict=True)
    except FileNotFoundError:
        pass
    except OSError:
        raise
    try:
        if file_path.is_symlink():
            return (file_path.parent / os.readlink(file_path)).resolve(strict=False)
    except OSError:
        pass
    return file_path


def _atomic_write(file_path: Path, data: bytes, mode: int, dir_mode: int | None = None) -> None:
    target = _resolve_target(Path(file_path))
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True, mode=dir_mode if dir_mode is not None else 0o777)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(parent))
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def atomic_write_text(file_path: str | Path, text: str, mode: int = 0o600, dir_mode: int | None = None) -> None:
    _atomic_write(Path(file_path), text.encode("utf-8"), mode, dir_mode)


def atomic_write_json(file_path: str | Path, value: Any, mode: int = 0o600, dir_mode: int | None = None) -> None:
    payload = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    atomic_write_text(file_path, payload, mode, dir_mode)


def read_json(file_path: str | Path, default: Any = None) -> Any:
    try:
        with open(file_path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def safe_join(root: str | Path, *parts: str) -> Path:
    """Join under root and reject traversal/symlink escapes."""
    base = Path(root).resolve()
    candidate = base.joinpath(*parts)
    resolved = candidate.resolve(strict=False)
    if resolved != base and base not in resolved.parents:
        raise ValueError(f"path escapes root: {candidate}")
    if candidate.is_symlink():
        target = candidate.resolve(strict=False)
        if target != base and base not in target.parents:
            raise ValueError(f"symlink escapes root: {candidate}")
    return candidate


def bounded_read(file_path: str | Path, max_bytes: int) -> bytes:
    with open(file_path, "rb") as handle:
        return handle.read(max_bytes + 1)[:max_bytes]


def cleanup_tree(path: str | Path, root: str | Path) -> bool:
    """Remove path only when it is inside root; ignores missing files."""
    try:
        target = safe_join(root, str(Path(path).relative_to(Path(root))))
    except (ValueError, OSError):
        return False
    try:
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        elif target.exists() or target.is_symlink():
            target.unlink()
        else:
            return False
        return True
    except OSError:
        return False
