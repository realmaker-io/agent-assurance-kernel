# agent-assurance-kernel

[![CI](https://github.com/realmaker-io/agent-assurance-kernel/actions/workflows/ci.yml/badge.svg)](https://github.com/realmaker-io/agent-assurance-kernel/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)

A zero-dependency deterministic assurance kernel for autonomous agents and agentic commerce.

LLMs should propose; deterministic kernels should gate, price, and conserve. `agent-assurance-kernel` gives Python 3.10+ agents four verifiable, pure-stdlib building blocks plus an MCP stdio server and CLI:

1. **OMG DMN 1.3 Decision Tables (`dmn.py`):** Evaluates `UNIQUE`, `FIRST`, `PRIORITY`, `ANY`, and `COLLECT` (`list`, `sum`, `count`, `min`, `max`) hit policies with fail-closed FEEL predicates, strict `bool`/`int` separation, exact `Decimal` arithmetic, and rule-by-rule execution traces.
2. **Bi-Temporal Epistemic Ledger & Accounting Firewall (`epistemic.py`):** Enforces explicit UTC `as_of` evaluation, required timestamps and TTL expiration (including `ttl_days=0`), falsifiability contracts on `assumed`/`predicted` claims, fixture quarantine, forbidden accounting-equivalence checks (e.g., never conflating GMV or pledges with cash), and exact integer-cent double-entry trial-balance conservation.
3. **Exact Integer-Cent Portfolio Optimizer & Cashflow Simulator (`solver.py`):** Solves resource-constrained selection with DAG prerequisites and mutual-exclusion conflicts via zero-dependency density-ordered Branch-and-Bound (or optional Apache-2.0 Google OR-Tools CP-SAT), computes non-dominated Pareto frontiers, and runs Stock-Flow payment-lag Monte Carlo sweeps verifying `cash_residual == 0` and `ar_residual == 0`.
4. **Zero-Dependency MCP Stdio Server & CLI (`mcp_server.py`, `cli.py`):** Exposes all assurance tools directly to any MCP client or shell pipeline over JSON-RPC 2.0 stdio (`NDJSON` and `Content-Length` framing).

---

## Installation

```bash
pip install agent-assurance-kernel
```

For local development or running the test suite:

```bash
pip install -e ".[dev]"
pytest -v
```

Optional extras:

- `pip install "agent-assurance-kernel[ortools]"` — enable Google OR-Tools CP-SAT backend for large integer portfolios.
- `pip install "agent-assurance-kernel[e2b]"` — run isolated cloud sandbox verification via [E2B](https://e2b.dev).

---

## Quickstart

### 1. Deterministic DMN 1.3 Table Evaluation

```python
from agent_assurance_kernel import evaluate_dmn_table

table = {
    "id": "payout_release_gate",
    "hit_policy": "PRIORITY",
    "rules": [
        {
            "id": "block_imbalance",
            "priority": 1,
            "when": {"residual_cents": {"gt": 0}},
            "then": {"release": False, "reason": "conservation_violation"},
        },
        {
            "id": "allow_verified",
            "priority": 2,
            "when": {"residual_cents": 0, "evidence_bps": {"gte": 8000}},
            "then": {"release": True, "reason": "verified"},
        },
    ],
    "default": {"release": False, "reason": "insufficient_evidence"},
}

res = evaluate_dmn_table(table, {"residual_cents": 0, "evidence_bps": 9200})
assert res["ok"] is True
assert res["result"]["release"] is True
```

### 2. Bi-Temporal Epistemic Audit & Double-Entry Conservation

```python
from agent_assurance_kernel import audit_epistemic_claims, verify_double_entry_ledger

audit = audit_epistemic_claims(
    [
        {
            "id": "settlement_feed",
            "plane": "historical_observed",
            "epistemic": "observed",
            "observed_at": "2026-06-01T10:00:00Z",
            "ttl_days": 7,
        }
    ],
    as_of="2026-06-03T10:00:00Z",
)
assert audit["ok"] is True

ledger = verify_double_entry_ledger([
    {
        "id": "escrow_settlement_01",
        "lines": [
            {"account": "buyer_escrow", "debit_cents": 250_000},
            {"account": "practitioner_payable", "credit_cents": 225_000},
            {"account": "platform_fee_revenue", "credit_cents": 25_000},
        ],
    }
])
assert ledger["ok"] is True
assert ledger["max_residual_cents"] == 0
```

### 3. Exact Integer-Cent Portfolio Optimization

```python
from agent_assurance_kernel import optimize_portfolio

items = [
    {"id": "audit_data", "gross_value_cents": 400_000, "effort_minutes": 60},
    {"id": "deploy_gate", "gross_value_cents": 900_000, "effort_minutes": 90, "prereqs": ["audit_data"]},
    {"id": "legacy_patch", "gross_value_cents": 500_000, "effort_minutes": 90, "conflicts": ["deploy_gate"]},
]

opt = optimize_portfolio(items, cap_minutes=150, prefer_stdlib=True)
assert opt["selected_ids"] == ["audit_data", "deploy_gate"]
assert opt["total_net_value_cents"] == 1_300_000
```

---

## CLI & MCP Stdio Server

Run checks from the command line:

```bash
agent-assurance-kernel --version
agent-assurance-kernel dmn --input payload.json
agent-assurance-kernel audit --input claims.json
agent-assurance-kernel ledger --input entries.json
agent-assurance-kernel optimize --input portfolio.json
agent-assurance-kernel simulate --input sim.json
```

Start the zero-dependency MCP stdio server:

```bash
agent-assurance-kernel mcp
```

Exposed MCP tools:
- `evaluate_dmn_table`
- `audit_epistemic_claims`
- `verify_double_entry_ledger`
- `optimize_portfolio`
- `run_cashflow_monte_carlo`

---

## E2B Cloud Sandbox Example

Run deterministic assurance verification inside an isolated microVM sandbox using [examples/run_in_e2b.py](examples/run_in_e2b.py):

```bash
pip install "agent-assurance-kernel[e2b]"
python examples/run_in_e2b.py
```

---

## License

Copyright 2026 RootKnow Global Inc. Licensed under the [Apache License 2.0](LICENSE).
