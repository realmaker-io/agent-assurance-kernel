# Copyright 2026 RootKnow Global Inc.
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at http://www.apache.org/licenses/LICENSE-2.0
"""Core deterministic invariants and strict numeric/temporal validators."""

from __future__ import annotations

import datetime as dt
import graphlib
from typing import Any

ALLOWED_EPISTEMIC_STATES = frozenset({"observed", "assumed", "predicted", "unknown", "conflicted"})
ALLOWED_PLANES = frozenset({"historical_observed", "live_in_flight", "quarantined_fixtures", "derived_scenarios"})
ALLOWED_COLLECT_OPS = frozenset({"list", "sum", "count", "min", "max"})
ALLOWED_HIT_POLICIES = frozenset({
    "UNIQUE",
    "FIRST",
    "PRIORITY",
    "ANY",
    "COLLECT",
    "COLLECT_SUM",
    "COLLECT_COUNT",
    "COLLECT_MIN",
    "COLLECT_MAX",
})
MAX_WEEKLY_MINUTES = 7 * 24 * 60
INT64_SAFE_CAP = 10**15  # Exact safe integer bound well below 2**63 so CP-SAT never coerces to float


def parse_utc_iso(ts: str) -> dt.datetime:
    """Parse an explicit ISO-8601 UTC timestamp strictly without ambient clock fallback."""
    if not isinstance(ts, str) or not ts.strip():
        raise ValueError("Explicit ISO-8601 UTC timestamp (`as_of`) is required.")
    raw = ts.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    parsed = dt.datetime.fromisoformat(raw)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def to_strict_int(
    value: Any,
    *,
    field_name: str,
    min_val: int | None = None,
    max_val: int | None = None,
) -> int:
    """Coerce an exact integer while rejecting bools and floats."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} must be an exact integer, got {type(value).__name__}")
    if min_val is not None and value < min_val:
        raise ValueError(f"{field_name}={value} below minimum {min_val}")
    if max_val is not None and value > max_val:
        raise ValueError(f"{field_name}={value} above maximum {max_val}")
    return value


def to_int_cents(value: Any, *, field_name: str = "amount_cents") -> int:
    """Coerce an exact integer minor-unit amount (cents) within safe int64 bounds."""
    return to_strict_int(value, field_name=field_name, min_val=-INT64_SAFE_CAP, max_val=INT64_SAFE_CAP)


def to_int_bps(
    value: Any,
    *,
    field_name: str = "rate_bps",
    min_bps: int = -100_000,
    max_bps: int = 100_000,
) -> int:
    """Coerce an exact integer basis-points rate (10,000 bps == 100%)."""
    return to_strict_int(value, field_name=field_name, min_val=min_bps, max_val=max_bps)


def mul_bps_round(amount_cents: int, rate_bps: int) -> int:
    """Symmetric half-away-from-zero integer multiplication by basis points."""
    prod = amount_cents * rate_bps
    if prod >= 0:
        return (prod + 5_000) // 10_000
    return -((-prod + 5_000) // 10_000)


def validate_dag_acyclic(nodes: list[str], deps_by_node: dict[str, list[str]]) -> list[str]:
    """Return topological order or raise graphlib.CycleError on circular dependencies."""
    if len(nodes) != len(set(nodes)):
        raise ValueError("Duplicate node identifiers detected in DAG")
    node_set = set(nodes)
    graph: dict[str, set[str]] = {n: set() for n in nodes}
    for node_id, deps in deps_by_node.items():
        if node_id not in node_set:
            raise ValueError(f"Unknown node in dependency map: {node_id}")
        for dep in deps:
            if dep not in node_set:
                raise ValueError(f"Node '{node_id}' references missing prerequisite '{dep}'")
            graph[node_id].add(dep)
    sorter = graphlib.TopologicalSorter(graph)
    return list(sorter.static_order())
