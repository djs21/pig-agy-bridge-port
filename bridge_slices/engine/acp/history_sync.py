"""Per-turn ACP history sync orchestration (framed digest + deduped images)."""
from __future__ import annotations

from typing import Any

from bridge_slices.engine.acp.frame_pack import HISTORY_URI, pack_prompt_frame, to_frame_images
from bridge_slices.session.history_projection import project_history, serialize_history
from bridge_slices.session.history_sync import SessionSyncCoordinator


class AcpHistorySync:
    def __init__(self, messages: list[Any], existing: dict[str, Any] | None = None,
                 options: dict[str, Any] | None = None) -> None:
        self._messages = list(messages)
        self._options = options or {}
        self._coordinator = SessionSyncCoordinator((existing or {}).get("sync"))
        self._plan = self._coordinator.prepare(self._projection(), self._options)
        self._conversation_id: str | None = None if self._plan["kind"] == "rebuild" else (
            existing or {}).get("conversationId")

    def _projection(self, messages: list[Any] | None = None) -> dict[str, Any]:
        return project_history(self._messages if messages is None else messages)

    @property
    def plan(self) -> dict[str, Any]:
        return self._plan

    @property
    def fresh_conversation(self) -> bool:
        return self._plan["kind"] == "rebuild"

    @property
    def bound_conversation_id(self) -> str | None:
        return None if self._plan["kind"] == "rebuild" else self._conversation_id

    @property
    def snapshot(self) -> dict[str, Any]:
        return self._coordinator.snapshot

    def prepare(self) -> dict[str, Any]:
        self._plan = self._coordinator.prepare(self._projection(), self._options)
        return self._plan

    def bound(self, turn_id: str) -> None:
        self._coordinator.bound(turn_id)

    def adopt_binding(self, session_id: str) -> None:
        if not self._conversation_id:
            self._conversation_id = session_id

    def load_failed(self, request: dict[str, Any]) -> dict[str, Any]:
        self._coordinator.invalidate("session-load-failed")
        self._conversation_id = None
        opts = dict(self._options)
        opts["continuation"] = False
        self._plan = self._coordinator.prepare(self._projection(), opts)
        return self.input_for(request)

    def dispatching(self) -> None:
        self._coordinator.dispatching()

    def park(self, messages: list[Any], assistant: dict[str, Any]) -> None:
        self._coordinator.park(project_history(messages), assistant)

    def terminal(self, messages: list[Any], assistant: dict[str, Any], conversation_id: str | None = None) -> None:
        self._coordinator.terminal(project_history(messages), assistant)
        if conversation_id:
            self._conversation_id = conversation_id

    def invalidate(self, reason: str) -> None:
        self._coordinator.invalidate(reason)

    def mark_digest_fallback(self) -> None:
        self._coordinator.mark_digest_fallback()

    def _context_block(self, staged: dict[str, Any] | None = None) -> dict[str, Any] | None:
        plan = self._plan
        if not plan["history"]:
            return None
        text = serialize_history(plan["history"], staged) if staged else plan.get("embeddedContext")
        return {"uri": HISTORY_URI, "text": text} if text else None

    def input_for(self, request: dict[str, Any]) -> dict[str, Any]:
        request_images = request.get("images") or []
        seen = {(img["mimeType"], img["data"]) for img in request_images}
        images = to_frame_images(request_images, "request")
        for image in self._plan["historyImages"]:
            key = (image["mimeType"], image["data"])
            if key in seen:
                continue
            seen.add(key)
            images.append({"data": image["data"], "mimeType": image["mimeType"],
                           "sha256": image["sha256"], "origin": "history"})
        packed = pack_prompt_frame(
            prompt=request["prompt"], images=images, context_block=self._context_block(),
            can_read_files=self._options.get("canReadFiles", True) is not False,
            render_context_block=lambda refs: self._context_block_refs(refs),
        )
        out: dict[str, Any] = {"prompt": packed.prompt}
        if packed.images:
            out["images"] = [{"data": img.data, "mimeType": img.mimeType} for img in packed.images]
        if packed.context_block:
            out["contextBlock"] = packed.context_block
        return out

    def _context_block_refs(self, refs: dict[str, Any]) -> dict[str, Any] | None:
        plan = self._plan
        if not plan["history"]:
            return None
        norm = {sha: ({"stagedPath": v.get("stagedPath")} if isinstance(v, dict) and v.get("stagedPath")
                       else {"omitted": True}) for sha, v in refs.items()}
        text = serialize_history(plan["history"], norm) if norm else plan.get("embeddedContext")
        return {"uri": HISTORY_URI, "text": text} if text else None

    def finish(self, outcome: dict[str, Any], assistant: dict[str, Any], messages: list[Any],
               prior_conversation_id: str | None = None) -> dict[str, Any]:
        cid = outcome.get("conversationId")
        known = None if self.fresh_conversation else (prior_conversation_id or self._conversation_id)
        if cid and known and cid != known:
            self._coordinator.invalidate("unexpected-session-change")
            return {"settled": "invalidated", "reason": "unexpected-session-change"}
        if cid and self._conversation_id != cid:
            self._conversation_id = cid
        if outcome.get("aborted"):
            self._coordinator.invalidate("interrupted")
            return {"settled": "invalidated", "reason": "interrupted"}
        if outcome.get("ok") and outcome.get("promptTerminal") and self._coordinator.settleable:
            self._coordinator.terminal(project_history(messages), assistant)
            return {"settled": "terminal"}
        if outcome.get("ok") and outcome.get("promptTerminal"):
            self._coordinator.invalidate("unsettled-terminal")
            return {"settled": "invalidated", "reason": "unsettled-terminal"}
        reason = "delivery-unknown" if outcome.get("promptAttempted") and not outcome.get("promptTerminal") else "unconfirmed-turn"
        self._coordinator.invalidate(reason)
        return {"settled": "invalidated", "reason": reason}

    def record(self) -> dict[str, Any]:
        return {"conversationId": self._conversation_id, "lastStepIdx": -1,
                "lastMessageCount": 0, "sync": self._coordinator.snapshot}
