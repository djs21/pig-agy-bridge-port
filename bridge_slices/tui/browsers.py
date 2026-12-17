"""Headless-safe artifacts and tasks browser overlays."""
from __future__ import annotations

from typing import Any

from bridge_slices.tools.artifacts import artifact_items, human_bytes as art_bytes
from bridge_slices.tools.tasks import task_items, human_bytes as task_bytes


def _overlay_custom(ctx: Any, title: str, items: list[dict[str, str]], hint: str, *, width: int,
                    liveness_unknown: bool = False, decorate: Any = None) -> dict[str, Any] | None:
    """Render using ctx.custom when provided, else fallback to ctx.select/inputs."""
    custom = getattr(ctx, "custom", None)
    if callable(custom):
        try:
            def factory(tui: Any, theme: Any, keybindings: Any, done: Any) -> dict[str, Any]:
                raw_done = done
                def done(action: Any) -> Any:
                    return raw_done(decorate(action) if callable(decorate) else action)
                state = {"selected": 0}
                def render(width: int) -> list[str]:
                    lines = [f"Antigravity ({len(items)})", title]
                    if liveness_unknown:
                        lines.append("lsof not found; liveness unknown (install lsof for ACTIVE/idle)")
                    for i, it in enumerate(items):
                        mark = ">" if i == state["selected"] else " "
                        lines.append(f"{mark} {it['label']}  {it['description']}")
                    lines.append(hint)
                    return lines
                def handle_input(data: str) -> None:
                    d = (data or "").strip().lower()
                    if d == "r":
                        done({"type": "rescan"}); return
                    if d == "\x1b":
                        done({"type": "close"}); return
                    if d in ("\r", "\n", "enter", " "):
                        if items:
                            idx = state["selected"]
                            if "artifacts" in title.lower():
                                done({"type": "open", "value": items[idx]["value"]})
                            else:
                                done({"type": "close"})
                        return
                    if d in ("j", "\x1b[B", "down"):
                        state["selected"] = min(max(0, len(items) - 1), state["selected"] + 1); return
                    if d in ("k", "\x1b[A", "up"):
                        state["selected"] = max(0, state["selected"] - 1); return
                return {"render": render, "invalidate": lambda: None, "handleInput": handle_input}
            return custom(factory, {"overlay": True, "overlayOptions": {"anchor": "center", "width": width, "maxHeight": "85%", "margin": 1}})
        except Exception:
            return None
    return None


def show_artifacts_browser(ctx: Any, artifacts: list[dict[str, Any]]) -> dict[str, Any]:
    items = artifact_items(artifacts)
    def decorate(action: Any) -> Any:
        if isinstance(action, dict) and action.get("type") == "open":
            try:
                idx = int(action.get("value", "0"))
                if 0 <= idx < len(artifacts):
                    return {**action, "artifact": artifacts[idx]}
            except Exception:
                pass
        return action
    res = _overlay_custom(ctx, f"Antigravity artifacts ({len(artifacts)})", items,
                          "↑↓ navigate · enter open · r rescan · esc close", width=84, decorate=decorate)
    if res and res.get("type") == "open":
        idx = int(res.get("value", "0"))
        if 0 <= idx < len(artifacts):
            res["artifact"] = artifacts[idx]
    if res is not None:
        return res
    # headless fallback: select if supported
    if callable(getattr(ctx, "select", None)) and items:
        picked = ctx.select("Antigravity artifacts", [i["label"] for i in items])
        if picked:
            idx = next((n for n, i in enumerate(items) if i["label"] == picked), None)
            if idx is not None:
                return {"type": "open", "artifact": artifacts[idx], "value": items[idx]["value"]}
    return {"type": "close"}


def show_tasks_browser(ctx: Any, tasks: list[dict[str, Any]], liveness_known: bool) -> dict[str, Any]:
    items = task_items(tasks)
    res = _overlay_custom(ctx, f"Antigravity tasks ({len(tasks)})", items,
                          "↑↓ navigate · r rescan · esc close · /agy tasks tail <id> for a log", width=72,
                          liveness_unknown=not liveness_known)
    if res is not None:
        return res
    return {"type": "close"}


def artifacts_browser_dispatch(ctx: Any, conversation_dir: str) -> dict[str, Any]:
    from bridge_slices.tools.artifacts import list_agy_artifacts
    while True:
        artifacts = list_agy_artifacts(conversation_dir)
        action = show_artifacts_browser(ctx, artifacts)
        if action.get("type") == "rescan":
            continue
        return action


def tasks_browser_dispatch(ctx: Any, conversation_dir: str) -> dict[str, Any]:
    from bridge_slices.tools.tasks import list_agy_tasks
    while True:
        tasks = list_agy_tasks(conversation_dir)
        liveness = all(t.get("livenessKnown") for t in tasks) if tasks else False
        action = show_tasks_browser(ctx, tasks, liveness)
        if action.get("type") == "rescan":
            continue
        return action
