"""Tests for zero-dependency MCP stdio JSON-RPC server and CLI entrypoint."""

from __future__ import annotations

import json
import subprocess
import sys

from agent_assurance_kernel.cli import main as cli_main
from agent_assurance_kernel.mcp_server import handle_jsonrpc_message


def test_mcp_jsonrpc_direct_dispatch() -> None:
    init_resp = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init_resp is not None
    assert init_resp["result"]["serverInfo"]["name"] == "agent-assurance-kernel"

    notif = handle_jsonrpc_message({"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert notif is None

    tools_resp = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert tools_resp is not None
    tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
    assert tool_names == {
        "evaluate_dmn_table",
        "audit_epistemic_claims",
        "verify_double_entry_ledger",
        "optimize_portfolio",
        "run_cashflow_monte_carlo",
    }

    call_resp = handle_jsonrpc_message({
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {
            "name": "verify_double_entry_ledger",
            "arguments": {
                "entries": [
                    {
                        "id": "e1",
                        "lines": [
                            {"account": "cash", "debit_cents": 1000},
                            {"account": "rev", "credit_cents": 1000},
                        ],
                    }
                ]
            },
        },
    })
    assert call_resp is not None
    assert call_resp["result"]["isError"] is False
    assert call_resp["result"]["structuredContent"]["ok"] is True
    assert call_resp["result"]["structuredContent"]["max_residual_cents"] == 0


def test_mcp_stdio_subprocess_ndjson_and_content_length() -> None:
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "evaluate_dmn_table",
                "arguments": {
                    "table": {
                        "id": "gate",
                        "hit_policy": "UNIQUE",
                        "rules": [{"id": "ok", "when": {"residual": 0}, "then": {"pass": True}}],
                    },
                    "context": {"residual": 0},
                },
            },
        },
    ]
    ndjson_in = "\n".join(json.dumps(r) for r in requests) + "\n"
    proc = subprocess.run(
        [sys.executable, "-m", "agent_assurance_kernel.cli", "mcp"],
        input=ndjson_in.encode("utf-8"),
        capture_output=True,
        check=True,
    )
    lines = [json.loads(line) for line in proc.stdout.decode("utf-8").splitlines() if line.strip()]
    assert len(lines) == 2
    assert lines[0]["id"] == 1
    assert lines[1]["id"] == 2
    assert lines[1]["result"]["structuredContent"]["result"] == {"pass": True}

    # Content-Length framing verification
    msg = json.dumps({"jsonrpc": "2.0", "id": 9, "method": "ping"}).encode("utf-8")
    framed_in = f"Content-Length: {len(msg)}\r\n\r\n".encode("ascii") + msg
    proc_framed = subprocess.run(
        [sys.executable, "-m", "agent_assurance_kernel.cli", "mcp"],
        input=framed_in,
        capture_output=True,
        check=True,
    )
    out = proc_framed.stdout.decode("utf-8")
    assert out.startswith("Content-Length: ")
    body = out.split("\r\n\r\n", 1)[1]
    assert json.loads(body) == {"jsonrpc": "2.0", "id": 9, "result": {}}


def test_cli_subcommands(tmp_path, capsys) -> None:
    payload_path = tmp_path / "opt.json"
    payload_path.write_text(
        json.dumps({
            "items": [{"id": "step1", "gross_value_cents": 50_000, "effort_minutes": 30}],
            "cap_minutes": 60,
            "prefer_stdlib": True,
        }),
        encoding="utf-8",
    )
    rc = cli_main(["optimize", "--input", str(payload_path)])
    assert rc == 0
    captured = json.loads(capsys.readouterr().out)
    assert captured["selected_ids"] == ["step1"]
    assert captured["total_net_value_cents"] == 50_000

    dmn_path = tmp_path / "dmn.json"
    dmn_path.write_text(
        json.dumps({
            "table": {"id": "t", "hit_policy": "UNIQUE", "rules": [{"id": "r1", "when": {"k": "v"}, "then": {"ok": True}}]},
            "context": {"k": "v"},
        }),
        encoding="utf-8",
    )
    assert cli_main(["dmn", "--input", str(dmn_path)]) == 0
    assert json.loads(capsys.readouterr().out)["result"] == {"ok": True}

    sim_path = tmp_path / "sim.json"
    sim_path.write_text(json.dumps({"seed": 7, "sweeps": 20, "months": 6, "unit_price_cents": 1000}), encoding="utf-8")
    assert cli_main(["simulate", "--input", str(sim_path)]) == 0
    assert json.loads(capsys.readouterr().out)["conservation_max_residual_cents"] == 0
