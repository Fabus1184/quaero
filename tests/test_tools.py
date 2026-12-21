import json
import os
import shutil

import pytest

from quaero import mcp, tools
from quaero.claude import tool_args, tool_id
from quaero.content import search_links
from quaero.render import render_tool


def _sandbox_works():
    if not tools.LOCAL_TOOLS["python"].available():
        return False
    out, err = tools.run_tool("python", {"code": "print('ok')"})
    return not err and out == "ok"


sandbox = pytest.mark.skipif(not _sandbox_works(), reason="bubblewrap sandbox not usable here")


@pytest.mark.skipif(shutil.which("qalc") is None, reason="qalc not installed")
def test_calculator():
    out, err = tools.run_tool("calculator", {"expression": "2 + 2"})
    assert (out, err) == ("4", False)


@sandbox
def test_python_runs_code():
    out, err = tools.run_tool("python", {"code": "print(sum(range(10)))"})
    assert (out, err) == ("45", False)


@sandbox
def test_python_sandbox_has_no_network_and_no_home():
    out, _ = tools.run_tool("python", {"code": (
        "import os, socket\n"
        "print(os.path.exists('/home'))\n"
        "try:\n    socket.create_connection(('1.1.1.1', 443), 2)\n"
        "except OSError:\n    print('blocked')\n"
    )})
    assert out.splitlines() == ["False", "blocked"]


def test_unknown_tool_and_bad_arguments():
    assert tools.run_tool("rm_rf", {})[1] is True
    assert tools.run_tool("calculator", {"wrong": 1})[1] is True or shutil.which("qalc") is None


def test_specs():
    spec = tools.openai_specs(["calculator", "web"])
    assert [s["function"]["name"] for s in spec] == ["calculator"]
    assert tools.mcp_specs(["python"])[0]["inputSchema"]["required"] == ["code"]


def test_mcp_server_protocol():
    init = mcp.handle({"method": "initialize", "params": {"protocolVersion": "2025-06-18"}}, ["calculator"])
    assert init["capabilities"] == {"tools": {}}
    listed = mcp.handle({"method": "tools/list"}, ["calculator"])
    assert [t["name"] for t in listed["tools"]] == ["calculator"]
    with pytest.raises(LookupError):
        mcp.handle({"method": "tools/call", "params": {"name": "python"}}, ["calculator"])
    with pytest.raises(LookupError):
        mcp.handle({"method": "nope"}, [])


def test_claude_tool_flags():
    assert tool_args([]) == ["--tools", ""]
    args = tool_args(["web", "calculator"])
    assert args[:2] == ["--tools", "WebSearch"]
    server = json.loads(args[args.index("--mcp-config") + 1])["mcpServers"]["quaero"]
    assert server["args"][-2:] == ["quaero.mcp", "calculator"]
    assert args[args.index("--allowedTools") + 1:args.index("--permission-prompts")] == [
        "WebSearch", "mcp__quaero__calculator"]
    assert (tool_id("WebSearch"), tool_id("mcp__quaero__python")) == ("web", "python")


def test_search_links_from_claude_websearch_result():
    text = 'Web search results for query: "x"\n\nLinks: [{"title":"A","url":"https://a.org"},' \
           '{"title":"A again","url":"https://a.org"}]\n\nSummary…'
    assert search_links(text) == [{"url": "https://a.org", "title": "A"}]


def test_tool_block_escapes_and_drops_unsafe_links():
    html = render_tool({"id": "1", "tool": "web", "name": "WebSearch", "status": "done",
                        "input": {"query": "<b>x</b>"},
                        "sources": [{"url": "javascript:alert(1)", "title": "bad"},
                                    {"url": "https://ok.org/p", "title": "<i>ok</i>"}]})
    assert "javascript:" not in html and "<b>x</b>" not in html and "<i>ok</i>" not in html
    assert "1 source<" in html and "ok.org" in html


def test_openrouter_search_prices():
    from quaero.openrouter import DEFAULT_SEARCH_PARAMS, search_price

    assert search_price(DEFAULT_SEARCH_PARAMS) == 0.001
    assert search_price({"engine": "exa"}) == 0.007
    assert search_price({"engine": "parallel"}) == 0.005
    assert search_price({"engine": "native"}) is None


def test_local_web_search_formats_results_and_links(monkeypatch):
    tool = tools.WebSearch("tavily", "tvly-test")
    monkeypatch.setattr(tool, "search", lambda _query: [
        {"title": "Result A", "url": "https://a.org/x", "snippet": "about a"},
        {"title": "Result B", "url": "https://b.org", "snippet": "about b"}])
    text, err = tools.run_tool("web_search", {"query": "q"}, {"web_search": tool})
    assert not err and text.startswith("[1] Result A\nURL: https://a.org/x\nabout a")
    assert tools.result_links(text) == [{"url": "https://a.org/x", "title": "Result A"},
                                        {"url": "https://b.org", "title": "Result B"}]


def test_python_tool_hidden_when_sandbox_blocked(monkeypatch):
    monkeypatch.setattr(tools, "sandbox_works", lambda: False)
    assert not tools.LOCAL_TOOLS["python"].available()
    assert "python" not in tools.available_ids()


def test_webkit_sandbox_opt_out_sets_env(monkeypatch):
    from quaero import app, config

    class Stub:
        def run(self, argv):
            return 0

    monkeypatch.delenv("WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS", raising=False)
    monkeypatch.setattr(app, "Quaero", Stub)
    monkeypatch.setattr(app, "migrate_old_dirs", lambda: None)  # never touch the real folders
    monkeypatch.setattr(app, "load_config", lambda: {**config.DEFAULT_CONFIG, "webkit_sandbox": True})
    app.main()
    assert "WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS" not in os.environ
    monkeypatch.setattr(app, "load_config", lambda: {**config.DEFAULT_CONFIG, "webkit_sandbox": False})
    app.main()
    assert os.environ["WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS"] == "1"


def test_claude_code_default_effort():
    from quaero.claude import default_effort

    assert default_effort("haiku") == default_effort("claude-opus-5-5") == "medium"
    assert default_effort("claude-opus-4-7") == "xhigh"
    assert default_effort("claude-sonnet-4-6") == default_effort("fable") == "high"


def test_subscription_model_list_from_claude_code():
    from quaero.claude import model_list

    cli = [
        {"value": "default", "resolvedModel": "claude-opus-5-5", "displayName": "Default (recommended)"},
        {"value": "fable", "resolvedModel": "claude-fable-5-1", "displayName": "Fable 5.1",
         "description": "Most capable", "supportsEffort": True, "supportedEffortLevels": ["low", "max"]},
        {"value": "claude-haiku-4-5-20251001", "displayName": "Haiku 4.5", "description": "Fastest"},
    ]
    fable, haiku = model_list(cli)
    assert fable == {"id": "fable", "name": "Claude Fable 5.1", "desc": "Most capable",
                     "resolved": "claude-fable-5-1", "efforts": ["low", "max"], "default_effort": "high"}
    assert (haiku["efforts"], haiku["default_effort"], haiku["resolved"]) == ([], None, haiku["id"])


def test_sandbox_mounts_conversation_folder(tmp_path):
    argv = tools.sandbox_argv(tmp_path)
    i = argv.index("--bind")
    assert argv[i + 1:i + 3] == [str(tmp_path), "/work"] and argv[argv.index("--chdir") + 1] == "/work"
    assert "/work" not in tools.sandbox_argv()  # without a folder: throwaway /tmp only


def test_shown_files_only_lists_what_the_model_named(tmp_path):
    (tmp_path / "chart.png").write_bytes(b"x")
    (tmp_path / "draft.png").write_bytes(b"x")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "data.csv").write_text("a,b")
    (tmp_path.parent / "outside.png").write_bytes(b"x")
    found, missing = tools.shown_files(tmp_path, ["chart.png", "/work/sub/data.csv", "nope.png",
                                                  "../outside.png", "chart.png"])
    assert [p.name for p in found] == ["chart.png", "data.csv"]  # draft.png was never named
    assert missing == ["nope.png", "../outside.png"]
    assert tools.shown_files(tmp_path, None) == ([], []) and tools.shown_files(None, ["a"]) == ([], [])


def test_render_shows_files_as_code_style_blocks():
    from quaero.render import render_tool

    out = render_tool({"type": "tool", "id": "t1", "tool": "python", "name": "python", "status": "done",
                       "input": {"code": "x"}, "files": [
                           {"name": "a<b.png", "size": 10, "image": True, "url": "quaero-work:///a%3Cb.png?v=1"},
                           {"name": "data.csv", "size": 2048, "image": False}]})
    assert ('<div class="code file image"><div class="code-h"><span class="label">'
            '<span class="fname">a&lt;b.png <small>10 B') in out
    assert '<img src="quaero-work:///a%3Cb.png?v=1" alt="a&lt;b.png" data-zoom' in out
    assert 'data-copy-image="a&lt;b.png"' in out and 'data-reveal-file="a&lt;b.png"' in out
    assert ('<div class="code file"><div class="code-h"><span class="label">'
            '<span class="fname">data.csv') in out
    assert 'data-copy-image="data.csv"' not in out  # only images can be copied
