# Copyright 2026 RootKnow Global Inc.
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at http://www.apache.org/licenses/LICENSE-2.0
"""Zero-dependency MCP stdio JSON-RPC 2.0 server for agent-assurance-kernel."""

from __future__ import annotations

import json
import sys
from typing import Any, BinaryIO

from . import __version__
from .dmn import evaluate_dmn_table
from .epistemic import audit_epistemic_claims, verify_double_entry_ledger
from .schema import INT64_SAFE_CAP
from .solver import optimize_portfolio, run_cashflow_monte_carlo

PROTOCOL_VERSION = "2025-03-26"

TOOLS_SPEC: list[dict[str, Any]] = [
    {
        "name": "evaluate_dmn_table",
        "description": "Deterministically evaluate an OMG DMN 1.3 decision table (UNIQUE, FIRST, PRIORITY, ANY, COLLECT).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "table": {"type": "object", "description": "DMN decision table definition."},
                "context": {"type": "object", "description": "Input context key-value map."},
            },
            "required": ["table", "context"],
        },
    },
    {
        "name": "audit_epistemic_claims",
        "description": "Audit bi-temporal claim TTLs, falsifiability, fixture quarantine, and accounting firewalls.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "claims": {"type": "array", "items": {"type": "object"}},
                "as_of": {"type": "string", "description": "Explicit ISO-8601 UTC timestamp."},
                "include_fixtures": {"type": "boolean", "default": False},
                "accounting_statements": {"type": "array", "items": {"type": "object"}},
            },
            "required": ["claims", "as_of"],
        },
    },
    {
        "name": "verify_double_entry_ledger",
        "description": "Verify exact integer-cent double-entry conservation per entry and across trial balances.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "entries": {"type": "array", "items": {"type": "object"}},
            },
            "required": ["entries"],
        },
    },
    {
        "name": "optimize_portfolio",
        "description": "Solve exact integer-cent portfolio selection under effort, cash, risk, DAG prerequisite, and conflict constraints.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "items": {"type": "array", "items": {"type": "object"}},
                "cap_minutes": {"type": "integer", "minimum": 0},
                "cap_cash_cents": {"type": "integer", "minimum": 0},
                "cap_risk_bps": {"type": "integer", "minimum": 0, "maximum": 10000},
                "prefer_stdlib": {"type": "boolean", "default": False},
            },
            "required": ["items", "cap_minutes"],
        },
    },
    {
        "name": "run_cashflow_monte_carlo",
        "description": "Run exact integer-cent Stock-Flow and payment-lag Monte Carlo simulation verifying cash and AR conservation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "config": {"type": "object"},
            },
            "required": ["config"],
        },
    },
]


def _call_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "evaluate_dmn_table":
        return evaluate_dmn_table(args["table"], args["context"])
    if name == "audit_epistemic_claims":
        return audit_epistemic_claims(
            args["claims"],
            as_of=args["as_of"],
            include_fixtures=bool(args.get("include_fixtures", False)),
            accounting_statements=args.get("accounting_statements"),
        )
    if name == "verify_double_entry_ledger":
        return verify_double_entry_ledger(args["entries"])
    if name == "optimize_portfolio":
        return optimize_portfolio(
            args["items"],
            cap_minutes=args["cap_minutes"],
            cap_cash_cents=args.get("cap_cash_cents", INT64_SAFE_CAP),
            cap_risk_bps=args.get("cap_risk_bps", 10_000),
            prefer_stdlib=bool(args.get("prefer_stdlib", False)),
        )
    if name == "run_cashflow_monte_carlo":
        return run_cashflow_monte_carlo(args["config"])
    raise KeyError(f"Unknown tool: {name}")


def handle_jsonrpc_message(message: dict[str, Any]) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 request or notification and return a response (or None for notifications)."""
    if not isinstance(message, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}

    req_id = message.get("id")
    method = message.get("method")
    params = message.get("params") or {}

    if not isinstance(method, str):
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32600, "message": "Missing method"}}

    if method.startswith("notifications/") or req_id is None and method == "initialized":
        return None

    if method == "initialize":
        client_ver = params.get("protocolVersion") if isinstance(params, dict) else None
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": str(client_ver or PROTOCOL_VERSION),
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "agent-assurance-kernel", "version": __version__},
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS_SPEC}}

    if method == "tools/call":
        if not isinstance(params, dict) or not isinstance(params.get("name"), str):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Invalid params"}}
        tool_name = params["name"]
        tool_args = params.get("arguments") or {}
        if not isinstance(tool_args, dict):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Tool arguments must be an object"}}
        try:
            payload = _call_tool(tool_name, tool_args)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(payload, separators=(",", ":"))}],
                    "structuredContent": payload,
                    "isError": False,
                },
            }
        except KeyError as exc:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(exc)}}
        except Exception as exc:
            err_payload = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(err_payload)}],
                    "structuredContent": err_payload,
                    "isError": True,
                },
            }

    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def _write_framed(stdout: BinaryIO, payload: dict[str, Any], *, framed: bool) -> None:
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    if framed:
        header = f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii")
        stdout.write(header + raw)
    else:
        stdout.write(raw + b"\n")
    stdout.flush()


def serve_stdio(stdin: BinaryIO | None = None, stdout: BinaryIO | None = None) -> int:
    """Run blocking MCP JSON-RPC 2.0 stdio loop supporting NDJSON and Content-Length framing."""
    in_stream = stdin or sys.stdin.buffer
    out_stream = stdout or sys.stdout.buffer

    while True:
        line = in_stream.readline()
        if not line:
            return 0
        stripped = line.strip()
        if not stripped:
            continue

        framed = False
        if stripped.lower().startswith(b"content-length:"):
            framed = True
            headers = [stripped]
            while True:
                h_line = in_stream.readline()
                if not h_line or not h_line.strip():
                    break
                headers.append(h_line.strip())
            content_len = 0
            for hdr in headers:
                if hdr.lower().startswith(b"content-length:"):
                    content_len = int(hdr.split(b":", 1)[1].strip())
                    break
            body = in_stream.read(content_len)
        else:
            body = stripped

        try:
            msg = json.loads(body.decode("utf-8"))
        except Exception as exc:
            _write_framed(
                out_stream,
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}},
                framed=framed,
            )
            continue

        resp = handle_jsonrpc_message(msg)
        if resp is not None:
            _write_framed(out_stream, resp, framed=framed)
