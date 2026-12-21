"""Minimal MCP server (JSON-RPC over stdio) exposing the local tools to Claude Code.

Started by the claude CLI via --mcp-config as `python -m quaero.mcp <tool>...`.
"""

import json
import os
import sys

from .tools import LOCAL_TOOLS, mcp_specs, run_tool

PROTOCOL_VERSION = "2025-06-18"


def handle(msg, names):
    method, params = msg.get("method"), msg.get("params") or {}
    if method == "initialize":
        return {
            "protocolVersion": params.get("protocolVersion", PROTOCOL_VERSION),
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "quaero", "version": "1"},
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": mcp_specs(names)}
    if method == "tools/call":
        name = params.get("name")
        if name not in names:
            raise LookupError(f"unknown tool {name}")
        text, is_error = run_tool(name, params.get("arguments") or {})
        return {"content": [{"type": "text", "text": text}], "isError": is_error}
    raise LookupError(f"method not found: {method}")


def serve(names):
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if "id" not in msg:
            continue  # notifications need no reply
        reply = {"jsonrpc": "2.0", "id": msg["id"]}
        try:
            reply["result"] = handle(msg, names)
        except LookupError as e:
            reply["error"] = {"code": -32601, "message": str(e)}
        sys.stdout.write(json.dumps(reply) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    # The conversation's folder for the Python tool, passed by quaero via the MCP config.
    LOCAL_TOOLS["python"].workspace = os.environ.get("QUAERO_WORKSPACE") or None
    serve([n for n in sys.argv[1:] if n in LOCAL_TOOLS])
