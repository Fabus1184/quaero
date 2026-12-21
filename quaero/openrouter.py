"""OpenRouter backend: model catalog, speed stats and streaming chat.

Network work runs on daemon threads (so closing the app never waits on it);
results come back to the GTK main loop, so callers only see main-thread callbacks.
"""

import contextlib
import json
import threading
import time
import urllib.error
import urllib.request

from gi.repository import GLib

API = "https://openrouter.ai/api/v1"
CATALOG_TTL = 6 * 3600
STATS_TTL = 15 * 60
HEADERS = {"HTTP-Referer": "https://github.com/Fabus1184/quaero", "X-Title": "quaero"}


def _on_main(fn, *args):
    """Run fn(*args) on the GTK main loop."""
    GLib.idle_add(lambda: (fn(*args), False)[1])


def _background(fn, *args):
    threading.Thread(target=fn, args=args, daemon=True).start()


def _get_json(url, key=None, timeout=15):
    req = urllib.request.Request(url, headers=dict(HEADERS))
    if key:
        req.add_header("Authorization", f"Bearer {key}")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _per_million(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f < 0 else round(f * 1e6, 4)


def _num(v):
    if isinstance(v, dict):
        v = v.get("p50", v.get("median"))
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _clip(text, limit):
    """Text up to `limit` characters, cut at a word boundary and marked with "…" if longer."""
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;:.") + "…"


def _rates(p):
    """USD per 1M tokens from an OpenRouter pricing entry, or None without input/output prices."""
    r = {k: _per_million(p.get(f)) for k, f in (("in", "prompt"), ("out", "completion"),
         ("cache_read", "input_cache_read"), ("cache_write", "input_cache_write"),
         ("cache_write_1h", "input_cache_write_1h"))}
    return {k: v for k, v in r.items() if v is not None} if r["in"] is not None and r["out"] is not None \
        else None


def _compact(m):
    """The fields the model picker needs."""
    p = m.get("pricing") or {}
    inp, out = _per_million(p.get("prompt")), _per_million(p.get("completion"))
    arch = m.get("architecture") or {}
    r = m.get("reasoning")
    return {
        "id": m["id"],
        "name": m.get("name") or m["id"],
        "desc": _clip(m.get("description") or "", 600),
        "ctx": m.get("context_length") or 0,
        "in": inp,
        "out": out,
        "free": m["id"].endswith(":free") or (inp == 0 and out == 0),
        "created": m.get("created") or 0,
        "details": (m.get("links") or {}).get("details"),
        "text": "text" in (arch.get("output_modalities") or ["text"]),
        "img": "image" in (arch.get("input_modalities") or []),
        "tools": "tools" in (m.get("supported_parameters") or []),
        # Reasoning options: the levels the model supports, or just on/off.
        "reasoning": r and {
            "efforts": r.get("supported_efforts") or [],
            "mandatory": bool(r.get("mandatory")),
            "default": r.get("default_effort"),
        },
    }


# Parallel's fast mode: ~$0.001 per search, and fresher results than Exa in our tests.
DEFAULT_SEARCH_PARAMS = {"engine": "parallel", "mode": "fast"}
# OpenRouter's per-search prices (USD), https://openrouter.ai/docs/features/web-search
SEARCH_PRICES = {
    ("parallel", "turbo"): 0.001, ("parallel", "fast"): 0.001,
    ("parallel", "basic"): 0.005, ("parallel", "advanced"): 0.005,
    ("exa", "instant"): 0.007, ("exa", "fast"): 0.007, ("exa", "auto"): 0.007,
    ("exa", "deep-lite"): 0.012, ("exa", "deep"): 0.012, ("exa", "deep-reasoning"): 0.015,
    ("perplexity", None): 0.005,
}


# Engine choices offered in the Tools menu: (engine, mode, label)
SEARCH_ENGINES = [("parallel", "fast", "Parallel · fast"), ("parallel", "basic", "Parallel"),
                  ("exa", "auto", "Exa")]


def web_search_tool(params):
    return {"type": "openrouter:web_search", "parameters": params}


def search_price(params):
    """Estimated USD per search for the server tool parameters, or None if unknown."""
    engine = params.get("engine", "auto")
    default_mode = {"parallel": "basic", "exa": "auto"}.get(engine)
    return SEARCH_PRICES.get((engine, params.get("mode", default_mode)))


def reasoning_params(model_info, effort):
    """Request body fields for a picker reasoning level ("" = model default)."""
    if effort == "off":
        efforts = ((model_info or {}).get("reasoning") or {}).get("efforts") or []
        return {"reasoning": {"effort": "none"} if "none" in efforts else {"enabled": False}}
    if effort == "on":
        return {"reasoning": {"enabled": True}}
    if effort:
        return {"reasoning": {"effort": effort}}
    return {}


class Catalog:
    """All OpenRouter text models, cached on disk and refreshed in the background.

    Models are kept in OpenRouter's weekly popularity order ("pop" rank); each
    also gets a "fast" rank from OpenRouter's throughput ordering.
    """

    def __init__(self, cache_dir, key, on_update):
        self.path = cache_dir / "openrouter-models.json"
        self.stats_path = cache_dir / "openrouter-stats.json"
        self.key = key
        self.on_update = on_update
        self.models = []
        self.by_id = {}
        self.anthropic_prices = {}
        self._slots = threading.Semaphore(6)
        try:
            self.stats = json.loads(self.stats_path.read_text())  # id -> {"tps", "lat", "t"}
        except (OSError, ValueError):
            self.stats = {}
        try:
            self._set(json.loads(self.path.read_text()))
            fresh = time.time() - self.path.stat().st_mtime < CATALOG_TTL
        except (OSError, ValueError, KeyError):
            fresh = False
        if not fresh:
            _background(self._refresh)

    def _set(self, cached):
        fast = {mid: i for i, mid in enumerate(cached["fast_order"])}
        self.models = []
        for i, m in enumerate(cached["data"]):
            c = _compact(m)
            if c["text"]:
                c["pop"] = i + 1
                c["fast"] = fast.get(c["id"], len(fast))
                self.models.append(c)
        self.by_id = {m["id"]: m for m in self.models}
        # Anthropic's own prices: "anthropic/claude-opus-5.6" → "claude-opus-5-6" (no ":batch" etc.)
        self.anthropic_prices = {}
        for m in cached["data"]:
            mid = m.get("id", "")
            rates = _rates(m.get("pricing") or {})
            if mid.startswith("anthropic/") and ":" not in mid and rates:
                rates["over"] = [{**_rates(o), "min": o["min_prompt_tokens"]}
                                 for o in (m.get("pricing") or {}).get("overrides") or []
                                 if o.get("min_prompt_tokens") and _rates(o)]
                self.anthropic_prices[mid.removeprefix("anthropic/").replace(".", "-")] = rates

    def refresh(self):
        """Fetch the catalog now, whatever its age."""
        _background(self._refresh)

    def _refresh(self):
        try:
            popular = _get_json(f"{API}/models?sort=top-weekly")
            fastest = _get_json(f"{API}/models?sort=throughput-high-to-low")
        except (OSError, ValueError):
            return
        cached = {"data": popular["data"], "fast_order": [m["id"] for m in fastest["data"]]}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(cached))
        except OSError:
            pass

        def apply():
            self._set(cached)
            self.on_update()
        _on_main(apply)

    def known_stats(self):
        return {k: v for k, v in self.stats.items() if "tps" in v}

    def fetch_stats(self, ids, on_stats):
        """Look up 30-minute throughput/latency for the given models."""
        now = time.time()
        for mid in ids:
            if mid in self.by_id and now - self.stats.get(mid, {}).get("t", 0) > STATS_TTL:
                self.stats[mid] = {"t": now}  # mark in flight
                _background(self._fetch_one, mid, on_stats)

    def _fetch_one(self, mid, on_stats):
        tps = lat = None
        path = self.by_id[mid].get("details")
        if path:
            with self._slots:
                try:
                    eps = _get_json("https://openrouter.ai" + path, self.key)["data"]["endpoints"]
                except (OSError, ValueError, KeyError, TypeError):
                    eps = []
            tputs = [t for t in (_num(e.get("throughput_last_30m")) for e in eps) if t]
            lats = [x for x in (_num(e.get("latency_last_30m")) for e in eps) if x]
            tps = max(tputs) if tputs else None
            if lats:
                lat = min(lats)
                lat = lat / 1000 if lat > 50 else lat  # tolerate milliseconds
        entry = {"tps": tps, "lat": lat, "t": time.time()}

        def apply():
            self.stats[mid] = entry
            with contextlib.suppress(OSError):
                self.stats_path.write_text(json.dumps(self.known_stats()))
            on_stats({mid: entry})
        _on_main(apply)


class ChatStream:
    """One streamed /chat/completions request (one round of a tool loop).

    While streaming it calls on_delta(text), on_reasoning() and on_sources(list of
    {url, title}) for web-search citations; then exactly one on_done(error, usage,
    tool_calls), where tool_calls are the function calls the model wants run
    ([{id, name, arguments}], arguments still a JSON string). All on the main loop.
    """

    def __init__(self, key, model, messages, on_delta, on_reasoning, on_sources, on_done, extra=None):
        body = {"model": model, "messages": messages, "stream": True,
                "usage": {"include": True}, **(extra or {})}
        self.req = urllib.request.Request(
            f"{API}/chat/completions",
            data=json.dumps(body).encode(),
            headers={**HEADERS, "Authorization": f"Bearer {key}",
                     "Content-Type": "application/json"},
        )
        self.on_delta = on_delta
        self.on_reasoning = on_reasoning
        self.on_sources = on_sources
        self.on_done = on_done
        self.calls = {}  # index -> {"id", "name", "arguments"}
        self.stopped = False
        self._resp = None
        _background(self._run)

    def stop(self):
        self.stopped = True
        try:
            if self._resp:
                self._resp.close()
        except OSError:
            pass

    def _run(self):
        try:
            usage = self._stream()
        except urllib.error.HTTPError as e:
            return _on_main(self.on_done, _http_error(e), None, [])
        except Exception as e:  # network errors, timeouts, or closed by stop()
            if self.stopped:
                return _on_main(self.on_done, None, None, [])
            return _on_main(self.on_done, f"OpenRouter request failed: {e}", None, [])
        calls = [] if self.stopped else [self.calls[i] for i in sorted(self.calls)]
        _on_main(self.on_done, None, usage, calls)

    def _stream(self):
        usage = None
        with urllib.request.urlopen(self.req, timeout=120) as self._resp:
            for raw in self._resp:
                if self.stopped:
                    break
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue  # SSE comments / keep-alives
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except ValueError:
                    continue
                if chunk.get("error"):
                    raise RuntimeError(describe_error(chunk["error"]))
                usage = chunk.get("usage") or usage
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    if delta.get("reasoning"):
                        _on_main(self.on_reasoning)
                    if delta.get("annotations"):
                        sources = [{"url": a["url_citation"].get("url", ""),
                                    "title": a["url_citation"].get("title", "")}
                                   for a in delta["annotations"] if a.get("type") == "url_citation"]
                        if sources:
                            _on_main(self.on_sources, sources)
                    if delta.get("content"):
                        _on_main(self.on_delta, delta["content"])
                    for tc in delta.get("tool_calls") or []:
                        call = self.calls.setdefault(tc.get("index", 0),
                                                     {"id": "", "name": "", "arguments": ""})
                        call["id"] = tc.get("id") or call["id"]
                        fn = tc.get("function") or {}
                        call["name"] = fn.get("name") or call["name"]
                        call["arguments"] += fn.get("arguments") or ""
        return usage


def describe_error(err):
    """OpenRouter's error message plus what the provider behind it said, if anything.

    Provider errors come as metadata.raw (often JSON with a detail/message field) and
    metadata.provider_name; the top-level message alone is usually generic.
    """
    if not isinstance(err, dict):
        return str(err)
    msg = err.get("message") or "unknown error"
    meta = err.get("metadata") or {}
    raw = meta.get("raw")
    if isinstance(raw, str):
        with contextlib.suppress(ValueError):
            raw = json.loads(raw)
    if isinstance(raw, dict):
        inner = raw.get("error") if isinstance(raw.get("error"), dict) else raw
        raw = inner.get("detail") or inner.get("message") or inner.get("title") or json.dumps(raw)
    if raw:
        msg += f"\n{meta.get('provider_name') or 'Provider'}: {str(raw).strip()[:600]}"
    elif meta.get("reasons"):  # moderation
        msg += "\nReasons: " + ", ".join(map(str, meta["reasons"]))
    return msg


def _http_error(e):
    msg = e.reason
    with contextlib.suppress(ValueError, AttributeError, OSError):
        body = json.load(e)
        msg = describe_error(body.get("error")) if body.get("error") else json.dumps(body)[:600]
    hint = {
        401: " — check your OpenRouter key (model picker → OpenRouter).",
        402: " — out of OpenRouter credits.",
        429: (" — rate limited. Free models share capacity and are often busy;"
              " try again in a moment or pick another model."),
    }.get(e.code, "")
    first, _, rest = msg.partition("\n")
    return f"OpenRouter {e.code}: {first}{hint}" + (f"\n{rest}" if rest else "")
