# Copyright 2026 RootKnow Global Inc.
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at http://www.apache.org/licenses/LICENSE-2.0
"""CLI entrypoint (`agent-assurance-kernel`) for deterministic assurance workflows."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

from . import __version__
from .dmn import evaluate_dmn_table
from .epistemic import audit_epistemic_claims, verify_double_entry_ledger
from .mcp_server import serve_stdio
from .schema import INT64_SAFE_CAP
from .solver import optimize_portfolio, run_cashflow_monte_carlo


def _load_json_input(path: str) -> Any:
    if path == "-":
        return json.load(sys.stdin)
    return json.loads(Path(path).read_text(encoding="utf-8"))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-assurance-kernel",
        description="Deterministic DMN 1.3, bi-temporal epistemic, conservation ledger, and integer optimization kernel.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_dmn = sub.add_parser("dmn", help="Evaluate a DMN 1.3 decision table JSON payload.")
    p_dmn.add_argument("--input", required=True, help="Path to JSON payload (`table`, `context`) or `-` for stdin.")

    p_audit = sub.add_parser("audit", help="Audit bi-temporal epistemic claims and accounting firewall.")
    p_audit.add_argument("--input", required=True, help="Path to JSON payload (`claims`, `as_of`, ...) or `-`.")

    p_ledger = sub.add_parser("ledger", help="Verify exact integer-cent double-entry conservation.")
    p_ledger.add_argument("--input", required=True, help="Path to JSON payload (`entries` or list) or `-`.")

    p_opt = sub.add_parser("optimize", help="Optimize an integer-cent portfolio with DAG prerequisites and conflicts.")
    p_opt.add_argument("--input", required=True, help="Path to JSON payload (`items`, `cap_minutes`, ...) or `-`.")

    p_sim = sub.add_parser("simulate", help="Run exact integer-cent Stock-Flow Monte Carlo simulation.")
    p_sim.add_argument("--input", required=True, help="Path to JSON simulation config or `-`.")

    sub.add_parser("mcp", help="Start zero-dependency MCP JSON-RPC 2.0 stdio server.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "mcp":
        return serve_stdio()

    payload = _load_json_input(args.input)

    if args.command == "dmn":
        result = evaluate_dmn_table(payload["table"], payload["context"])
    elif args.command == "audit":
        result = audit_epistemic_claims(
            payload["claims"],
            as_of=payload["as_of"],
            include_fixtures=bool(payload.get("include_fixtures", False)),
            accounting_statements=payload.get("accounting_statements"),
        )
    elif args.command == "ledger":
        entries = payload if isinstance(payload, list) else payload["entries"]
        result = verify_double_entry_ledger(entries)
    elif args.command == "optimize":
        result = optimize_portfolio(
            payload["items"],
            cap_minutes=payload["cap_minutes"],
            cap_cash_cents=payload.get("cap_cash_cents", INT64_SAFE_CAP),
            cap_risk_bps=payload.get("cap_risk_bps", 10_000),
            prefer_stdlib=bool(payload.get("prefer_stdlib", False)),
        )
    elif args.command == "simulate":
        cfg = payload.get("config", payload)
        result = run_cashflow_monte_carlo(cfg)
    else:
        parser.error(f"Unknown command: {args.command}")
        return 2

    print(json.dumps(result, indent=2))
    return 0 if result.get("ok", False) else 1


if __name__ == "__main__":
    raise SystemExit(main())
