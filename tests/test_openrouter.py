from quaero.openrouter import _compact, reasoning_params

MODEL = {
    "id": "acme/fast-1:free",
    "name": "Acme: Fast 1 (free)",
    "context_length": 131072,
    "created": 1700000000,
    "pricing": {"prompt": "0", "completion": "0"},
    "architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]},
    "reasoning": {"supported_efforts": ["high", "low", "none"], "mandatory": False,
                  "default_effort": "low"},
    "links": {"details": "/api/v1/models/acme/fast-1/endpoints"},
}


def test_compact_model_fields():
    m = _compact(MODEL)
    assert m["free"] is True
    assert m["img"] is True and m["text"] is True
    assert m["ctx"] == 131072
    assert m["reasoning"] == {"efforts": ["high", "low", "none"], "mandatory": False, "default": "low"}


def test_prices_are_per_million_tokens():
    m = _compact({**MODEL, "id": "acme/paid", "pricing": {"prompt": "0.00000015", "completion": "0.0000006"}})
    assert (m["in"], m["out"], m["free"]) == (0.15, 0.6, False)


def test_negative_price_means_variable():
    m = _compact({**MODEL, "id": "openrouter/auto", "pricing": {"prompt": "-1", "completion": "-1"}})
    assert m["in"] is None and m["free"] is False


def test_reasoning_params():
    info = _compact(MODEL)
    assert reasoning_params(info, "") == {}
    assert reasoning_params(info, "high") == {"reasoning": {"effort": "high"}}
    assert reasoning_params(info, "off") == {"reasoning": {"effort": "none"}}
    no_none = {"reasoning": {"efforts": ["low", "high"]}}
    assert reasoning_params(no_none, "off") == {"reasoning": {"enabled": False}}
    assert reasoning_params(None, "on") == {"reasoning": {"enabled": True}}


def test_describe_error_includes_provider_detail():
    from quaero.openrouter import describe_error

    err = {"message": "Provider returned error", "code": 400, "metadata": {
        "raw": '{"status":400,"title":"Bad Request","detail":"DEGRADED function cannot be invoked"}',
        "provider_name": "Nvidia"}}
    assert describe_error(err) == "Provider returned error\nNvidia: DEGRADED function cannot be invoked"
    generic = {"message": "Model call failed", "metadata": {"provider_name": None}}
    assert describe_error(generic) == "Model call failed"
    flagged = {"message": "Flagged", "metadata": {"reasons": ["violence"]}}
    assert describe_error(flagged) == "Flagged\nReasons: violence"
    plain_raw = {"message": "x", "metadata": {"raw": "upstream timeout"}}
    assert describe_error(plain_raw) == "x\nProvider: upstream timeout"


def test_long_descriptions_are_clipped_visibly():
    from quaero.openrouter import _clip

    assert _clip("  short  ", 600) == "short"
    assert _clip("one two three four", 12) == "one two…"
