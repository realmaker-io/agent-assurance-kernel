# Copyright 2026 RootKnow Global Inc.
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at http://www.apache.org/licenses/LICENSE-2.0
"""agent-assurance-kernel: Zero-dependency deterministic assurance primitives for autonomous agents."""

from .dmn import ALLOWED_FEEL_OPS, evaluate_dmn_table
from .epistemic import (
    FORBIDDEN_ACCOUNTING_EQUIVALENCES,
    audit_epistemic_claims,
    verify_double_entry_ledger,
)
from .schema import (
    ALLOWED_EPISTEMIC_STATES,
    ALLOWED_HIT_POLICIES,
    ALLOWED_PLANES,
    INT64_SAFE_CAP,
    MAX_WEEKLY_MINUTES,
    mul_bps_round,
    parse_utc_iso,
    to_int_bps,
    to_int_cents,
    to_strict_int,
    validate_dag_acyclic,
)
from .solver import (
    compute_net_value_cents,
    compute_pareto_frontier,
    optimize_portfolio,
    run_cashflow_monte_carlo,
)

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "ALLOWED_EPISTEMIC_STATES",
    "ALLOWED_FEEL_OPS",
    "ALLOWED_HIT_POLICIES",
    "ALLOWED_PLANES",
    "FORBIDDEN_ACCOUNTING_EQUIVALENCES",
    "INT64_SAFE_CAP",
    "MAX_WEEKLY_MINUTES",
    "audit_epistemic_claims",
    "compute_net_value_cents",
    "compute_pareto_frontier",
    "evaluate_dmn_table",
    "mul_bps_round",
    "optimize_portfolio",
    "parse_utc_iso",
    "run_cashflow_monte_carlo",
    "to_int_bps",
    "to_int_cents",
    "to_strict_int",
    "validate_dag_acyclic",
    "verify_double_entry_ledger",
]
