"""Anthropic API backend (Claude Platform, billed per token to your API key).

Network work runs on daemon threads; callbacks come back on the GTK main loop.
The SDK is imported lazily so it doesn't slow down opening the window.
"""

import contextlib
import json
import re
import threading
import time

from gi.repository import GLib

CATALOG_TTL = 6 * 3600
EFFORTS = ["low", "medium", "high", "xhigh", "max"]
# USD per 1M tokens (input, output); models not listed show "price varies".
PRICES = {
    "claude-fable-5-1": (10, 50), "claude-fable-5": (10, 50),
    "claude-opus-5-5": (4, 20), "claude-opus-5": (5, 25), "claude-opus-4-8": (5, 25),
    "claude-opus-4-7": (5, 25), "claude-opus-4-6": (5, 25),
    "claude-sonnet-5-5": (2, 10), "claude-sonnet-5": (2, 10), "claude-sonnet-4-6": (3, 15),
    "claude-haiku-5-5": (0.1, 0.5), "claude-haiku-4-5": (1, 5),
}
# Effort used when the request sets none, per Anthropic's docs. The models API doesn't
# report it; models not listed here show plain "Default".
DEFAULT_EFFORT = {
    "claude-opus-5-5": "medium", "claude-haiku-5-5": "medium",
    "claude-fable-5-1": "high", "claude-fable-5": "high", "claude-opus-5": "high",
    "claude-opus-4-8": "high", "claude-opus-4-7": "high", "claude-opus-4-6": "high",
    "claude-sonnet-5-5": "high", "claude-sonnet-5": "high", "claude-sonnet-4-6": "high",
}
SEARCH_PRICE = 0.01  # $10 per 1,000 searches
# Models that take the server-side refusal fallback ("default" routing).
FALLBACK_MODELS = {"claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"}
FALLBACK_BETA = "server-side-fallback-2026-07-01"


def _on_main(fn, *args):
    GLib.idle_add(lambda: (fn(*args), False)[1])


def _background(fn, *args):
    threading.Thread(target=fn, args=args, daemon=True).start()


def _client(key):
    import anthropic

    return anthropic.Anthropic(api_key=key, max_retries=1)


def _supported(caps, *path):
    node = caps or {}
    for p in path:
        node = node.get(p) if isinstance(node, dict) else None
    return bool(isinstance(node, dict) and node.get("supported"))


def compact(m):
    """The fields the model picker needs, from a /v1/models entry (dict)."""
    caps = m.get("capabilities") or {}
    efforts = [e for e in EFFORTS if _supported(caps, "effort", e)] if _supported(caps, "effort") else []
    created = m.get("created_at") or ""
    inp, out = price_of(m["id"]) or (None, None)
    return {
        "id": m["id"],
        "name": m.get("display_name") or m["id"],
        "ctx": m.get("max_input_tokens") or 0,
        "max_out": m.get("max_tokens") or 0,
        "img": _supported(caps, "image_input") or not caps,
        "adaptive": _supported(caps, "thinking", "types", "adaptive"),
        "efforts": efforts,
        "default_effort": DEFAULT_EFFORT.get(re.sub(r"-\d{8}$", "", m["id"])) if efforts else None,
        "created": created,
        "in": inp,
        "out": out,
    }


def web_search_tool(model_id):
    """Newer Opus/Sonnet take the dynamic-filtering variant; the rest the basic one."""
    newer = re.search(r"(opus|sonnet)-(4-[6-9]|[5-9])", model_id) or "fable" in model_id
    return {"type": "web_search_20260209" if newer else "web_search_20250305",
            "name": "web_search", "max_uses": 5}


def tool_spec(tool):
    return {"name": tool.name, "description": tool.description, "input_schema": tool.schema}


class Catalog:
    """Models your API key can use, cached on disk and refreshed in the background."""

    def __init__(self, cache_dir, on_update):
        self.path = cache_dir / "anthropic-models.json"
        self.on_update = on_update
        self.models = []
        self.by_id = {}
        self.error = ""
        self.key = ""
        with contextlib.suppress(OSError, ValueError, KeyError):
            self._set(json.loads(self.path.read_text()))

    def _set(self, data):
        self.models = sorted((compact(m) for m in data), key=lambda m: m["created"], reverse=True)
        self.by_id = {m["id"]: m for m in self.models}

    def set_key(self, key):
        """Use this key; refresh unless the cache is fresh for it."""
        changed = key != self.key
        self.key = key
        if not key:
            self.models, self.by_id, self.error = [], {}, ""
            return
        try:
            fresh = time.time() - self.path.stat().st_mtime < CATALOG_TTL
        except OSError:
            fresh = False
        if changed or not fresh or not self.models:
            _background(self._refresh, key)

    def refresh(self):
        """Fetch the model list now, whatever its age."""
        if self.key:
            _background(self._refresh, self.key)

    def _refresh(self, key):
        try:
            # mode="json" turns created_at into a string, so the list can be cached.
            data = [m.to_dict(mode="json") for m in _client(key).models.list(limit=100)]
            err = ""
        except Exception as e:  # auth, network: keep the cache, show why
            data, err = None, _error_text(e)

        def apply():
            if key != self.key:
                return
            self.error = err
            if data is not None:
                self._set(data)
                with contextlib.suppress(OSError):
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    self.path.write_text(json.dumps(data))
            self.on_update()
        _on_main(apply)


class ChatStream:
    """One streamed Messages API request (one round of a tool loop).

    Calls on_delta(text), on_reasoning(), on_server_tool(id, query) when web search
    starts and on_sources(id, [{url, title}]) when it returns; then exactly one
    on_done(error, usage, message) where message is the assistant message as a dict
    ({"content", "stop_reason", "model", "fallback"}) or None. All on the main loop.
    "fallback" names the model that answered when the requested one declined.
    """

    def __init__(self, key, params, on_delta, on_reasoning, on_server_tool, on_sources, on_done):
        self.key, self.params = key, params
        self.on_delta, self.on_reasoning = on_delta, on_reasoning
        self.on_server_tool, self.on_sources, self.on_done = on_server_tool, on_sources, on_done
        self.stopped = False
        self._stream = None
        _background(self._run)

    def stop(self):
        self.stopped = True
        try:
            if self._stream:
                self._stream.close()
        except Exception:
            pass

    def _run(self):
        try:
            msg = self._consume()
        except Exception as e:
            if self.stopped:
                return _on_main(self.on_done, None, None, None)
            return _on_main(self.on_done, _error_text(e), None, None)
        if self.stopped:
            return _on_main(self.on_done, None, None, None)
        usage = msg.get("usage") or {}
        _on_main(self.on_done, None, usage, msg)

    def _consume(self):
        client = _client(self.key)
        params = dict(self.params)
        if params["model"] in FALLBACK_MODELS:
            manager = client.beta.messages.stream(**params, betas=[FALLBACK_BETA], fallbacks="default")
        else:
            manager = client.messages.stream(**params)
        searches = {}  # server_tool_use id -> query json so far
        with manager as stream:
            self._stream = stream
            for ev in stream:
                if self.stopped:
                    break
                kind = ev.type
                if kind == "content_block_start":
                    block = ev.content_block
                    if block.type == "server_tool_use" and block.name == "web_search":
                        searches[ev.index] = block.id
                        _on_main(self.on_server_tool, block.id, (block.input or {}).get("query", ""))
                    elif block.type == "web_search_tool_result":
                        content = block.content
                        links = ([{"url": r.url, "title": r.title} for r in content]
                                 if isinstance(content, list) else [])
                        _on_main(self.on_sources, block.tool_use_id, links)
                elif kind == "content_block_delta":
                    d = ev.delta
                    if d.type == "text_delta":
                        _on_main(self.on_delta, d.text)
                    elif d.type == "thinking_delta":
                        _on_main(self.on_reasoning)
            if self.stopped:
                return {}
            final = stream.get_final_message().to_dict()
        final["fallback"] = answered_by_other(params["model"], final)
        if final.get("stop_reason") == "refusal":
            details = final.get("stop_details") or {}
            why = details.get("explanation") or details.get("category") or ""
            final["refusal"] = "Claude declined to answer this." + (f" ({why})" if why else "")
        return final


def answered_by_other(requested, msg):
    """The model that answered instead of the requested one after a refusal fallback, else None.

    The switch shows as a "fallback" content block, or only in usage.iterations on
    later turns that stick to the fallback model; the response then names that model.
    """
    switched = any(b.get("type") == "fallback" for b in msg.get("content") or []) or any(
        i.get("type") == "fallback_message" for i in (msg.get("usage") or {}).get("iterations") or [])
    model = msg.get("model") or ""
    # Responses may name a dated snapshot of the requested alias; that's the same model.
    if not switched or model.startswith(requested):
        return None
    return model or "another model"


# Anthropic's prices as OpenRouter lists them (the API itself reports none), USD per 1M tokens:
# {"in", "out", "cache_read", "cache_write", "cache_write_1h", "over": [{"min": prompt tokens, …}]}.
# Set by the app from OpenRouter's public catalog, so new models get a price without an update.
LIVE_PRICES = {}


def _rates(model_id):
    """Per-1M-token rates for a model; dated snapshots ("…-4-5-20251001") use their alias."""
    alias = re.sub(r"-\d{8}$", "", model_id)
    if alias in LIVE_PRICES:
        return LIVE_PRICES[alias]
    if alias in PRICES:  # the built-in table: Anthropic's usual cache multipliers
        inp, out = PRICES[alias]
        return {"in": inp, "out": out, "cache_read": 0.1 * inp, "cache_write": 1.25 * inp,
                "cache_write_1h": 2 * inp}
    return None


def price_of(model_id):
    """(input, output) USD per 1M tokens, or None if unknown."""
    r = _rates(model_id)
    return (r["in"], r["out"]) if r else None


def cost(model_id, usage):
    """Estimated USD for a response's usage, or None if the price is unknown."""
    r = _rates(model_id)
    if not r or not usage:
        return None
    fresh, read = usage.get("input_tokens") or 0, usage.get("cache_read_input_tokens") or 0
    written = usage.get("cache_creation_input_tokens") or 0
    split = usage.get("cache_creation") or {}
    hour = split.get("ephemeral_1h_input_tokens") or 0
    for o in sorted(r.get("over") or [], key=lambda o: o["min"]):  # long prompts cost more on some models
        if fresh + read + written > o["min"]:
            r = {**r, **o}
    usd = (fresh * r["in"] + (usage.get("output_tokens") or 0) * r["out"]
           + read * r.get("cache_read", 0.1 * r["in"])
           + (written - hour) * r.get("cache_write", 1.25 * r["in"])
           + hour * r.get("cache_write_1h", 2 * r["in"])) / 1e6
    searches = (usage.get("server_tool_use") or {}).get("web_search_requests") or 0
    return usd + searches * SEARCH_PRICE


def _error_text(e):
    status = getattr(e, "status_code", None)
    msg = getattr(e, "message", None) or str(e)
    body = getattr(e, "body", None)
    if isinstance(body, dict):
        msg = (body.get("error") or {}).get("message") or msg
    hint = {
        401: " — check your Anthropic API key (model picker → Anthropic API).",
        402: " — out of API credits; add some at platform.claude.com.",
        403: " — this key can't use that model.",
        429: " — rate limited; try again in a moment.",
        529: " — Anthropic is overloaded; try again in a moment.",
    }.get(status, "")
    return f"Anthropic API {status}: {msg}{hint}" if status else f"Anthropic API request failed: {msg}"
