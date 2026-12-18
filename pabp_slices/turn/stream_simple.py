"""stream_simple callback: bridges PiG provider turns to the ACP driver."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any

from pabp_slices.engine.acp.driver import AcpDriver
from pabp_slices.engine.acp.history_sync import AcpHistorySync
from pabp_slices.engine.types import TurnOutcome, TurnRequest, AgyUsage
from pabp_slices.profile.paths import active_profile
from pabp_slices.session.binding import session_key
from pabp_slices.session.store import SessionStore
from pabp_slices.turn.stream_adapter import make_emitter
from pabp_slices.turn.turn_channel import TurnChannel


@dataclass
class _ParkedTurn:
    channel: TurnChannel
    handle: Any
    driver: Any
    sync: AcpHistorySync
    store: SessionStore
    key: str
    cwd: str
    model: dict[str, Any]
    messages: list[dict[str, Any]]
    attempt: int


def _field(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    values = getattr(obj, "values", None)
    if isinstance(values, dict) and name in values:
        return values[name]
    return getattr(obj, name, default)


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
            parts.append(block["text"])
    return "\n".join(parts)


def _images_of(content: Any) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    if not isinstance(content, list):
        return out
    for block in content:
        if (isinstance(block, dict) and block.get("type") == "image"
                and isinstance(block.get("data"), str) and isinstance(block.get("mimeType"), str)):
            out.append({"data": block["data"], "mimeType": block["mimeType"]})
    return out


def extract_messages(context: Any) -> list[dict[str, Any]]:
    messages = _field(context, "messages", None)
    if messages is None and isinstance(context, dict):
        messages = context.get("messages")
    return [m for m in (messages or []) if isinstance(m, dict)]


def last_user_request(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, str]]]:
    for message in reversed(messages):
        if message.get("role") == "user":
            content = message.get("content")
            return _text_of(content), _images_of(content)
    return "", []


def _usage_from_outcome(outcome: TurnOutcome) -> AgyUsage | dict[str, Any] | None:
    usage = outcome.usage
    if isinstance(usage, (AgyUsage, dict)):
        return usage
    return None


def _context_block_and_prompt(sync: AcpHistorySync, prompt: str,
                              images: list[dict[str, str]]) -> dict[str, Any]:
    inp = sync.input_for({"prompt": prompt, "images": images})
    return {"prompt": inp["prompt"], "images": inp.get("images", []),
            "context_block": inp.get("contextBlock")}


def _session_id_for(context: Any, options: Any) -> str | None:
    for candidate in (_field(options, "sessionId"), _field(options, "session_id"),
                      _field(context, "sessionId"), _field(context, "session_id")):
        if isinstance(candidate, str) and candidate:
            return candidate
    return None


def build_session_key(context: Any, options: Any, runtime: Any, cwd: str) -> str:
    opts = {"sessionId": _session_id_for(context, options)}
    cfg = getattr(runtime, "config", None)
    profile = active_profile(getattr(cfg, "profile", None) if cfg is not None else None)
    return session_key(opts, cwd, engine="acp", lean=bool(getattr(cfg, "leanAgentOptIn", False)),
                       profile=profile)


def _native_active(runtime: Any, ctx: Any = None) -> Any:
    candidate = ctx if ctx is not None else getattr(runtime, "ctx", None)
    getter = getattr(candidate, "get_active_tools", None) if candidate is not None else None
    if not callable(getter):
        return None
    try:
        active = set(getter() or [])
    except Exception:
        return None
    return lambda name: name in active


def _channels(runtime: Any) -> list[Any]:
    items = getattr(runtime, "active_channels", None)
    if not isinstance(items, list):
        items = []
        try:
            runtime.active_channels = items
        except Exception:
            pass
    return items


def _register_channel(runtime: Any, channel: TurnChannel) -> None:
    items = _channels(runtime)
    if channel not in items:
        items.append(channel)


def _unregister_channel(runtime: Any, channel: TurnChannel) -> None:
    items = _channels(runtime)
    if channel in items:
        items.remove(channel)
    channel.close()


def _parked_map(runtime: Any) -> dict[str, _ParkedTurn]:
    items = getattr(runtime, "parked_turns", None)
    if not isinstance(items, dict):
        items = {}
        try:
            runtime.parked_turns = items
        except Exception:
            pass
    return items


def _drain_channel(channel: TurnChannel, handle: Any, emitter: Any) -> str:
    outcome = handle.outcome
    while True:
        items = channel.take(outcome)
        for index, item in enumerate(items):
            if emitter.activity(item) == "parked":
                channel.prepend(items[index + 1:])
                return "parked"
        if outcome.done():
            tail = channel.take_now()
            for index, item in enumerate(tail):
                if emitter.activity(item) == "parked":
                    channel.prepend(tail[index + 1:])
                    return "parked"
            return "done"


def _make_driver(runtime: Any, holder: dict[str, Any], model: dict[str, Any],
                 cwd: str) -> AcpDriver:
    factory = getattr(runtime, "driver_factory", None)
    cfg = getattr(runtime, "config", None)
    if callable(factory):
        return factory(cwd=cwd, on_activity=lambda item: holder["channel"].push(item), model=model)
    driver = AcpDriver(
        bin=getattr(runtime, "agy_bin", None) or "agy",
        binArgs=["acp"],
        cwd=cwd,
        catalog=getattr(runtime, "catalog", None) or [],
        defaultModel=getattr(cfg, "defaultModel", None) if cfg is not None else None,
        usageEstimate=getattr(cfg, "acp_usage_estimate", "estimate") if cfg is not None else "estimate",
        onActivity=lambda item: holder["channel"].push(item),
        log=getattr(runtime, "debug", None),
    )
    return driver


def _store_for(runtime: Any, cwd: str) -> SessionStore:
    stores = getattr(runtime, "stores", None)
    if isinstance(stores, dict):
        if cwd not in stores:
            stores[cwd] = SessionStore()
        return stores[cwd]
    return SessionStore()


def create_stream_simple(runtime: Any):
    def stream_simple(ctx_or_model: Any, *args: Any) -> Any:
        # PiG SDK invokes provider stream_simple callbacks as
        # (ctx, model, context, options); direct/legacy callers use (model, context, options).
        if len(args) == 3:
            ctx, model, context, options = ctx_or_model, args[0], args[1], args[2]
        elif len(args) == 2:
            ctx = None
            model, context, options = ctx_or_model, args[0], args[1]
        else:
            raise TypeError("streamSimple expects (ctx, model, context, options) or (model, context, options)")
        stream, emitter = make_emitter(
            model, provider=getattr(runtime, "provider_id", None) or "antigravity",
            replay=getattr(runtime, "replay", None), round_trips=getattr(runtime, "round_trips", None),
            native_active=_native_active(runtime, ctx), log=getattr(runtime, "debug", None))
        holder = {"ctx": ctx}
        thread = threading.Thread(target=_run_turn, args=(runtime, model, context, options, stream, emitter, holder),
                                  daemon=True)
        thread.start()
        return stream
    return stream_simple


def _run_turn(runtime: Any, model: dict[str, Any], context: Any, options: Any, stream: Any,
              emitter: Any, holder: dict[str, Any]) -> None:
    messages = extract_messages(context)
    round_trips = getattr(runtime, "round_trips", None)
    if round_trips is not None and messages and messages[-1].get("role") == "toolResult":
        from pabp_slices.turn.tool_bridge import resolve_trailing_tool_results
        resolve_trailing_tool_results(round_trips, messages)
    prompt, images = last_user_request(messages)
    cwd = _field(options, "cwd") or _field(context, "cwd") or getattr(runtime, "cwd", None) or "."
    store = _store_for(runtime, cwd)
    key = build_session_key(context, options, runtime, cwd)
    parked = _parked_map(runtime).pop(key, None)
    if parked is not None:
        holder["channel"] = parked.channel
        if isinstance(getattr(parked.driver, "opts", None), dict):
            parked.driver.opts["onActivity"] = lambda item: parked.channel.push(item)
        try:
            status = _drain_channel(parked.channel, parked.handle, emitter)
            if status == "parked":
                parked.sync.park(parked.messages, emitter.message)
                _parked_map(runtime)[key] = parked
                return
            outcome = parked.handle.outcome.result()
            _unregister_channel(runtime, parked.channel)
            _finish_turn(runtime, emitter, parked.model, parked.messages, parked.sync,
                         parked.store, parked.key, outcome, parked.attempt, allow_retry=False)
            return
        except Exception as exc:
            _unregister_channel(runtime, parked.channel)
            emitter.finish(error=str(exc))
            return
    sync_opts = {"canReadFiles": True}
    driver = None
    channel: TurnChannel | None = None
    parked_now = False
    try:
        for attempt in range(2):
            existing = store.get(key)
            sync = AcpHistorySync(messages, existing, sync_opts)
            inp = _context_block_and_prompt(sync, prompt, images)
            if attempt == 1:
                sync.invalidate("dead-binding-retry")
                sync_opts = {"canReadFiles": True}
                inp = _context_block_and_prompt(sync, prompt, images)
            channel = TurnChannel()
            holder["channel"] = channel
            _register_channel(runtime, channel)
            driver = _get_driver(runtime, cwd, model, holder)
            conv_id = sync.bound_conversation_id
            cfg = getattr(runtime, "config", None)
            req = TurnRequest(cwd=cwd, model=str(model.get("id", "")), prompt=inp["prompt"],
                              images=inp.get("images", []), context_block=inp.get("context_block"),
                              conversation_id=conv_id, signal=_field(options, "signal"),
                              mode=getattr(cfg, "mode", "accept-edits"),
                              skip_permissions=bool(getattr(cfg, "skip_permissions", True)))
            turn_id = f"turn-{int(time.time() * 1000)}"
            sync.bound(turn_id)
            sync.dispatching()
            handle = driver.run_turn(req)
            signal = _field(options, "signal")
            if signal is not None:
                if hasattr(signal, "subscribe"):
                    try:
                        signal.subscribe(lambda: handle.cancel())
                    except Exception:
                        pass
                elif hasattr(signal, "is_set"):
                    def watch(sig=signal, h=handle):
                        while not sig.is_set() and not h.outcome.done():
                            time.sleep(0.02)
                        if sig.is_set() and not h.outcome.done():
                            h.cancel()
                    threading.Thread(target=watch, daemon=True).start()
            status = _drain_channel(channel, handle, emitter)
            if status == "parked":
                parked_now = True
                try:
                    sync.park(messages, emitter.message)
                except Exception:
                    pass
                _parked_map(runtime)[key] = _ParkedTurn(
                    channel=channel, handle=handle, driver=driver, sync=sync, store=store,
                    key=key, cwd=cwd, model=model, messages=messages, attempt=attempt)
                return
            outcome = handle.outcome.result()
            _unregister_channel(runtime, channel)
            channel = None
            retry = _finish_turn(runtime, emitter, model, messages, sync, store, key, outcome, attempt)
            if retry:
                continue
            return
    except Exception as exc:
        if channel is not None:
            _unregister_channel(runtime, channel)
            channel = None
        emitter.finish(error=str(exc))
    finally:
        if (driver is not None and not parked_now
                and getattr(driver, "opts", {}).get("ephemeral")):
            driver.close()


def _finish_turn(runtime: Any, emitter: Any, model: dict[str, Any], messages: list[dict[str, Any]],
                 sync: AcpHistorySync, store: SessionStore, key: str, outcome: TurnOutcome,
                 attempt: int, *, allow_retry: bool = True) -> bool:
    assistant = dict(emitter.message)
    if outcome.usage is not None:
        from pabp_slices.engine.acp.usage import calculate_cost
        if isinstance(outcome.usage, AgyUsage):
            assistant["usage"] = outcome.usage.to_pi_usage(assistant["usage"])
        elif isinstance(outcome.usage, dict):
            for key_name in ("input", "output", "cacheRead", "cacheWrite", "totalTokens"):
                if isinstance(outcome.usage.get(key_name), (int, float)):
                    assistant["usage"][key_name] = outcome.usage[key_name]
        calculate_cost(model, assistant["usage"])
    final_messages = messages + ([assistant] if messages and messages[-1].get("role") != "assistant" else [])
    result = sync.finish({"ok": outcome.status == "OK", "promptTerminal": True,
                          "promptAttempted": True, "aborted": outcome.aborted,
                          "conversationId": outcome.conversation_id}, assistant, final_messages)
    if allow_retry and result.get("reason") == "unexpected-session-change" and attempt == 0:
        store.delete(key)
        if not emitter.message["content"]:
            return True
    _persist_binding(store, key, sync, outcome, result, runtime)
    emitter.finish(outcome, usage=_usage_from_outcome(outcome))
    return False


def _get_driver(runtime: Any, cwd: str, model: dict[str, Any], holder: dict[str, Any]) -> AcpDriver:
    drivers = getattr(runtime, "drivers", None)
    ephemeral = True
    if isinstance(drivers, dict):
        driver = drivers.get(cwd)
        if driver is None or not driver.snapshot().alive:
            driver = _make_driver(runtime, holder, model, cwd)
            drivers[cwd] = driver
        else:
            driver.opts["onActivity"] = lambda item: holder["channel"].push(item)
        ephemeral = False
    else:
        driver = _make_driver(runtime, holder, model, cwd)
    driver.opts["ephemeral"] = ephemeral
    return driver


def _persist_binding(store: SessionStore, key: str, sync: AcpHistorySync, outcome: TurnOutcome,
                     result: dict[str, Any], runtime: Any) -> None:
    if result.get("settled") != "terminal":
        if result.get("reason") in ("unexpected-session-change", "interrupted", "dead-binding-retry"):
            store.delete(key)
        else:
            record = sync.record()
            if record.get("conversationId"):
                store.set(key, record)
        return
    record = sync.record()
    if not record.get("conversationId"):
        return
    cfg = getattr(runtime, "config", None)
    record["engine"] = "acp"
    profile = active_profile(getattr(cfg, "profile", None) if cfg is not None else None)
    if profile:
        record["profile"] = profile
    store.set(key, record)
