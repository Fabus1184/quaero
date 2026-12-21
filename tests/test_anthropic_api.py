from quaero.anthropic_api import compact, cost, web_search_tool

MODEL = {
    "id": "claude-opus-5-5",
    "display_name": "Claude Opus 5.5",
    "created_at": "2026-10-01T00:00:00Z",
    "max_input_tokens": 1000000,
    "max_tokens": 128000,
    "capabilities": {
        "image_input": {"supported": True},
        "thinking": {"supported": True, "types": {"adaptive": {"supported": True}}},
        "effort": {"supported": True, "low": {"supported": True}, "medium": {"supported": True},
                   "high": {"supported": True}, "xhigh": {"supported": False}, "max": {"supported": True}},
    },
}


def test_compact_model_fields():
    m = compact(MODEL)
    assert (m["name"], m["ctx"], m["max_out"]) == ("Claude Opus 5.5", 1000000, 128000)
    assert m["img"] and m["adaptive"]
    assert m["efforts"] == ["low", "medium", "high", "max"]
    assert (m["in"], m["out"]) == (4, 20)


def test_model_without_effort_or_price():
    m = compact({"id": "claude-haiku-4-5", "display_name": "Haiku 4.5",
                 "capabilities": {"effort": {"supported": False}}})
    assert m["efforts"] == [] and not m["adaptive"]
    assert compact({"id": "claude-new-9"})["in"] is None


def test_web_search_tool_version():
    assert web_search_tool("claude-opus-5-5")["type"] == "web_search_20260209"
    assert web_search_tool("claude-sonnet-4-6")["type"] == "web_search_20260209"
    assert web_search_tool("claude-haiku-4-5")["type"] == "web_search_20250305"


def test_cost():
    usage = {"input_tokens": 1_000_000, "output_tokens": 100_000,
             "server_tool_use": {"web_search_requests": 2}}
    assert round(cost("claude-opus-5-5", usage), 4) == 4 + 2 + 0.02
    assert cost("claude-unknown", usage) is None


def test_answered_by_other_only_when_another_model_ran():
    from quaero.anthropic_api import answered_by_other

    plain = {"model": "claude-opus-5-5", "content": [{"type": "text"}]}
    assert answered_by_other("claude-opus-5-5", plain) is None
    assert answered_by_other("claude-opus-5-5", {**plain, "model": "claude-opus-5-5-20261001"}) is None
    switched = {"model": "claude-opus-4-8", "content": [{"type": "fallback"}, {"type": "text"}]}
    assert answered_by_other("claude-opus-5-5", switched) == "claude-opus-4-8"
    sticky = {"model": "claude-opus-4-8", "content": [],
              "usage": {"iterations": [{"type": "fallback_message"}]}}
    assert answered_by_other("claude-opus-5-5", sticky) == "claude-opus-4-8"


def test_dated_snapshot_uses_alias_price():
    from quaero.anthropic_api import price_of

    assert price_of("claude-haiku-4-5-20251001") == (1, 5)
    assert price_of("claude-opus-5-5") == (4, 20)
    assert price_of("claude-opus-5") == (5, 25)  # not confused with opus-5-5
    assert price_of("claude-unknown-9") is None
    assert price_of("claude-fable-5-2") is None  # a newer version is not the old one


def test_default_effort():
    assert compact(MODEL)["default_effort"] == "medium"  # Opus 5.5
    assert compact({**MODEL, "id": "claude-sonnet-5-5"})["default_effort"] == "high"
    assert compact({**MODEL, "id": "claude-fable-5-2"})["default_effort"] is None  # not documented
