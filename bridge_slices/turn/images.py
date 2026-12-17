"""Prompt image staging helpers shared by stream-json and ACP engines."""
from __future__ import annotations

import base64
import os
import shutil
import stat
import tempfile
import time
from pathlib import Path
from typing import Any

STAGE_DIR_PREFIX = "pi-bridge-img-"
STAGE_STORE_DIR = f"{STAGE_DIR_PREFIX}store"
STAGE_MAX_AGE_MS = 24 * 60 * 60 * 1000
EXT_BY_MIME = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif",
               "image/webp": ".webp", "image/bmp": ".bmp"}


def mime_ext(mime_type: str) -> str:
    return EXT_BY_MIME.get(mime_type, ".bin")


def sweep_stale_images(root: str | Path, *, max_age_ms: int = STAGE_MAX_AGE_MS, now: float | None = None) -> int:
    now_ms = time.time() * 1000 if now is None else now
    cutoff = now_ms - max_age_ms
    removed = 0
    for base in (Path(root), Path(root) / STAGE_STORE_DIR):
        try:
            entries = list(base.iterdir())
        except OSError:
            continue
        for entry in entries:
            if not entry.name.startswith(STAGE_DIR_PREFIX):
                continue
            try:
                st = entry.lstat()
                if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
                    continue
                if st.st_mtime * 1000 < cutoff:
                    if stat.S_ISDIR(st.st_mode):
                        shutil.rmtree(entry, ignore_errors=True)
                    else:
                        entry.unlink(missing_ok=True)
                    removed += 1
            except OSError:
                pass
    return removed


def _private_store(base: str | Path) -> str | None:
    store = Path(base) / STAGE_STORE_DIR
    try:
        os.mkdir(store, 0o700)
    except FileExistsError:
        try:
            st = store.lstat()
            if not stat.S_ISDIR(st.st_mode):
                return None
            if hasattr(os, "getuid") and st.st_uid != os.getuid():
                return None
            if st.st_mode & 0o077:
                return None
        except OSError:
            return None
    except OSError:
        return None
    return str(store)


def stage_content_addressed_image(image: dict[str, Any], root: str | Path | None = None) -> str | None:
    base = str(root) if root is not None else tempfile.gettempdir()
    try:
        sweep_stale_images(base)
        try:
            raw = base64.b64decode(image["data"], validate=True)
        except Exception:
            return None
        if not raw:
            return None
        store = _private_store(base)
        if not store:
            return None
        file = Path(store) / f"{STAGE_DIR_PREFIX}{image['sha256'][:16]}{mime_ext(image['mimeType'])}"
        try:
            fd = os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(raw)
        except FileExistsError:
            try:
                if not file.is_file():
                    return None
                if file.stat().st_size != len(raw):
                    file.unlink(missing_ok=True)
                    fd = os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(fd, "wb") as handle:
                        handle.write(raw)
            except OSError:
                return None
        return str(file)
    except OSError:
        return None


def stage_prompt_images(images: list[dict[str, Any]], root: str | Path | None = None) -> dict[str, Any] | None:
    base = str(root) if root is not None else tempfile.gettempdir()
    directory: str | None = None
    try:
        sweep_stale_images(base)
        directory = tempfile.mkdtemp(prefix=STAGE_DIR_PREFIX, dir=base)
        paths: list[str] = []
        for index, image in enumerate(images):
            try:
                raw = base64.b64decode(image["data"], validate=True)
            except Exception:
                raise ValueError("invalid image payload")
            if not raw:
                raise ValueError("empty image payload")
            file = Path(directory) / f"image-{index + 1}{mime_ext(image.get('mimeType', ''))}"
            file.write_bytes(raw)
            os.chmod(file, 0o600)
            paths.append(str(file))
        return {"dir": directory, "paths": paths}
    except Exception:
        if directory:
            shutil.rmtree(directory, ignore_errors=True)
        return None


def build_image_note(paths: list[str]) -> str:
    listing = "\n".join(f"- {p}" for p in paths)
    return (f"[The user attached {len(paths)} image(s) to this message. They are staged at:\n{listing}\n"
            "View them by calling the pi read tool on these exact paths; the image content is delivered to you directly.]")
