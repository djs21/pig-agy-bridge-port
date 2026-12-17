"""Outbound ACP session/prompt frame packing and byte budget."""
from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Callable

HISTORY_URI = "urn:pi-bridge:history:v1"
OUTBOUND_FRAME_BUDGET_BYTES = 3 * 1024 * 1024
FRAME_MARGIN_BYTES = 16 * 1024


class OutboundFrameBudgetError(Exception):
    pass


@dataclass
class PromptImage:
    data: str
    mimeType: str


@dataclass
class PromptContextBlock:
    uri: str
    text: str


@dataclass
class FrameImage(PromptImage):
    sha256: str = ""
    origin: str = "request"


@dataclass
class PackedPromptFrame:
    prompt: str
    images: list[PromptImage] = field(default_factory=list)
    context_block: PromptContextBlock | None = None
    offloaded: int = 0
    omitted: int = 0


def build_prompt_blocks(text: str, images: list[Any] | None = None,
                        context_block: Any = None) -> list[dict[str, Any]]:
    images = images or []
    request_first = bool(context_block and (context_block.get("uri") if isinstance(context_block, dict) else context_block.uri) == HISTORY_URI)
    request_block = {"type": "text", "text": text}
    blocks: list[dict[str, Any]] = []
    for image in images:
        if isinstance(image, dict):
            blocks.append({"type": "image", "data": image.get("data", ""), "mimeType": image.get("mimeType", "")})
        else:
            blocks.append({"type": "image", "data": image.data, "mimeType": image.mimeType})
    if request_first:
        blocks.append(request_block)
    if context_block:
        if isinstance(context_block, dict):
            uri, ctx_text = context_block.get("uri", ""), context_block.get("text", "")
        else:
            uri, ctx_text = context_block.uri, context_block.text
        blocks.append({"type": "resource", "resource": {"uri": uri, "mimeType": "text/markdown", "text": ctx_text}})
    if not request_first:
        blocks.append(request_block)
    return blocks


def measure_prompt_frame(*, prompt: str, images: list[Any] | None = None,
                         context_block: Any = None) -> int:
    frame = {"jsonrpc": "2.0", "id": 1_000_000, "method": "session/prompt",
             "params": {"sessionId": "", "prompt": build_prompt_blocks(prompt, images, context_block)}}
    return len(json.dumps(frame, ensure_ascii=False).encode("utf-8")) + FRAME_MARGIN_BYTES


def to_frame_images(images: list[Any], origin: str = "request") -> list[FrameImage]:
    out = []
    for image in images:
        if isinstance(image, dict):
            data, mime = image.get("data", ""), image.get("mimeType", "")
        else:
            data, mime = image.data, image.mimeType
        try:
            digest = hashlib.sha256(base64.b64decode(data)).hexdigest()
        except Exception:
            digest = hashlib.sha256(data.encode()).hexdigest()
        out.append(FrameImage(data=data, mimeType=mime, sha256=digest, origin=origin))
    return out


def pack_prompt_frame(*, prompt: str, images: list[FrameImage] | None = None,
                      context_block: Any = None,
                      can_read_files: bool = False,
                      stage_image: Callable[[FrameImage], str | None] | None = None,
                      render_context_block: Callable[[dict[str, Any]], Any] | None = None) -> PackedPromptFrame:
    inline = [FrameImage(i.data, i.mimeType, i.sha256, i.origin) for i in (images or [])]
    refs: dict[str, Any] = {}
    staged_paths: list[str] = []
    note_paths: list[str] = []
    offloaded = omitted = 0
    ctx = context_block

    def compose() -> PackedPromptFrame:
        notes = []
        if note_paths:
            notes.append("Staged image files: " + ", ".join(note_paths))
        if omitted:
            notes.append(f"[{omitted} image(s) omitted: the outbound frame budget is exhausted and no file-reading tool is bridged to deliver them.]")
        full_prompt = prompt + "".join(f"\n\n{n}" for n in notes)
        return PackedPromptFrame(full_prompt, [PromptImage(i.data, i.mimeType) for i in inline], ctx,
                                 offloaded, omitted)

    def next_removable() -> FrameImage | None:
        for img in inline:
            if img.origin == "history":
                return img
        return inline[0] if inline else None

    measured = measure_prompt_frame(prompt=compose().prompt, images=inline, context_block=ctx)
    if measured <= OUTBOUND_FRAME_BUDGET_BYTES:
        untouched = compose()
        untouched.offloaded = untouched.omitted = 0
        return untouched
    while True:
        while measured > OUTBOUND_FRAME_BUDGET_BYTES and inline:
            nxt = next_removable()
            if nxt is None:
                break
            measured -= len(nxt.data)
            inline.remove(nxt)
            staged = stage_image(nxt) if (can_read_files and stage_image) else None
            if staged:
                offloaded += 1
                staged_paths.append(staged)
                if nxt.origin == "request":
                    note_paths.append(staged)
                refs[nxt.sha256] = {"stagedPath": staged}
            else:
                omitted += 1
                refs[nxt.sha256] = {"omitted": True}
        if render_context_block:
            ctx = render_context_block(refs) or ctx
        packed = compose()
        exact = measure_prompt_frame(prompt=packed.prompt, images=inline, context_block=ctx)
        if exact <= OUTBOUND_FRAME_BUDGET_BYTES:
            return packed
        measured = exact
        if not inline:
            break
    for path in staged_paths:
        try:
            import os
            os.unlink(path)
        except OSError:
            pass
    raise OutboundFrameBudgetError(
        f"turn exceeds the outbound frame budget ({measured} bytes, limit {OUTBOUND_FRAME_BUDGET_BYTES}) with every image removed; compact the session to shrink history, or shorten the prompt, then retry"
    )
