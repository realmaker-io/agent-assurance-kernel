# Copyright 2026 RootKnow Global Inc.
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at http://www.apache.org/licenses/LICENSE-2.0
"""Executable OMG DMN 1.3 deterministic decision table evaluator.

Supports all five standard DMN hit policies (`UNIQUE`, `FIRST`, `PRIORITY`,
`ANY`, `COLLECT`) plus `COLLECT` aggregators (`list`, `sum`, `count`, `min`,
`max` and shorthand `COLLECT_SUM`, `COLLECT_COUNT`, `COLLECT_MIN`, `COLLECT_MAX`),
fail-closed FEEL predicates, strict bool/int separation, exact Decimal
comparisons/aggregations, and complete rule-by-rule evaluation traces.
"""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
import math
from typing import Any

from .schema import ALLOWED_COLLECT_OPS, ALLOWED_HIT_POLICIES, to_strict_int

ALLOWED_FEEL_OPS = frozenset({"eq", "ne", "in", "not_in", "gte", "lte", "gt", "lt", "exists"})
_MISSING = object()


def _strict_eq(a: Any, b: Any) -> bool:
    """Strict equality preventing Python's bool/int conflation (True == 1)."""
    if isinstance(a, bool) != isinstance(b, bool):
        return False
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_strict_eq(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_strict_eq(x, y) for x, y in zip(a, b))
    return a == b


def _is_strict_number(val: Any) -> bool:
    if isinstance(val, bool):
        return False
    if isinstance(val, int):
        return True
    if isinstance(val, float):
        return math.isfinite(val)
    if isinstance(val, Decimal):
        return val.is_finite()
    return False


def _match_condition(present: bool, actual: Any, cond: Any) -> tuple[bool, str | None]:
    """Evaluate a declarative FEEL-compatible predicate (fail-closed on unknown ops)."""
    if cond == "*":
        return True, None
    if cond is None:
        return (present and actual is None), None
    if isinstance(cond, dict):
        if not cond:
            return False, "DMN_EMPTY_OPERATOR_DICT"
        unknown_ops = sorted(set(cond.keys()) - ALLOWED_FEEL_OPS)
        if unknown_ops:
            return False, f"DMN_UNKNOWN_OPERATORS:{','.join(unknown_ops)}"
        if "exists" in cond:
            want_exists = bool(cond["exists"])
            if (present and actual is not None) != want_exists:
                return False, None
        if not present:
            if set(cond.keys()) == {"exists"}:
                return True, None
            return False, None
        if "eq" in cond and not _strict_eq(actual, cond["eq"]):
            return False, None
        if "ne" in cond and _strict_eq(actual, cond["ne"]):
            return False, None
        if "in" in cond:
            seq = cond["in"]
            if not isinstance(seq, (list, tuple, set)) or not any(_strict_eq(actual, item) for item in seq):
                return False, None
        if "not_in" in cond:
            seq = cond["not_in"]
            if not isinstance(seq, (list, tuple, set)) or any(_strict_eq(actual, item) for item in seq):
                return False, None
        for op in ("gte", "lte", "gt", "lt"):
            if op in cond:
                bound = cond[op]
                if not (_is_strict_number(actual) and _is_strict_number(bound)):
                    return False, None
                a_dec = Decimal(str(actual))
                b_dec = Decimal(str(bound))
                if op == "gte" and a_dec < b_dec:
                    return False, None
                if op == "lte" and a_dec > b_dec:
                    return False, None
                if op == "gt" and a_dec <= b_dec:
                    return False, None
                if op == "lt" and a_dec >= b_dec:
                    return False, None
        return True, None
    if not present:
        return False, None
    return _strict_eq(actual, cond), None


def _decimal_to_scalar(dv: Decimal, *, all_int: bool) -> int | float:
    if all_int or dv == dv.to_integral_value():
        return int(dv.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return float(dv)


def _aggregate_collect(
    matched: list[tuple[int, int, str, dict[str, Any]]],
    *,
    table_id: str,
    hit_policy: str,
    collect_op: str,
    matched_ids: list[str],
    trace: list[dict[str, Any]],
) -> dict[str, Any]:
    outputs = [dict(m[3]) for m in matched]
    if collect_op == "list":
        return {
            "ok": True,
            "table_id": table_id,
            "hit_policy": hit_policy,
            "collect_op": collect_op,
            "matched_rule_ids": matched_ids,
            "used_default": False,
            "collected_outputs": outputs,
            "result": {"items": outputs, "count": len(outputs)},
            "trace": trace,
        }
    if collect_op == "count":
        return {
            "ok": True,
            "table_id": table_id,
            "hit_policy": hit_policy,
            "collect_op": collect_op,
            "matched_rule_ids": matched_ids,
            "used_default": False,
            "collected_outputs": outputs,
            "result": {"count": len(outputs)},
            "trace": trace,
        }

    # Numeric Decimal reduction for sum / min / max
    vals_by_key: dict[str, list[Decimal]] = {}
    all_int: dict[str, bool] = {}
    for then in outputs:
        for k, v in then.items():
            if not _is_strict_number(v):
                return {
                    "ok": False,
                    "table_id": table_id,
                    "hit_policy": hit_policy,
                    "collect_op": collect_op,
                    "error": f"DMN_COLLECT_{collect_op.upper()}_NON_NUMERIC_KEY:{k}",
                    "matched_rule_ids": matched_ids,
                    "result": {},
                    "trace": trace,
                }
            vals_by_key.setdefault(k, []).append(Decimal(str(v)))
            all_int[k] = all_int.get(k, True) and isinstance(v, int)

    agg_out: dict[str, int | float] = {}
    for k, decs in vals_by_key.items():
        if collect_op == "sum":
            reduced = sum(decs, Decimal("0"))
        elif collect_op == "min":
            reduced = min(decs)
        else:
            reduced = max(decs)
        agg_out[k] = _decimal_to_scalar(reduced, all_int=all_int.get(k, False))

    return {
        "ok": True,
        "table_id": table_id,
        "hit_policy": hit_policy,
        "collect_op": collect_op,
        "matched_rule_ids": matched_ids,
        "used_default": False,
        "collected_outputs": outputs,
        "result": agg_out,
        "trace": trace,
    }


def evaluate_dmn_table(table: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """Deterministically evaluate a DMN 1.3 decision table against an input context."""
    if not isinstance(table, dict):
        return {"ok": False, "error": "DMN_TABLE_MUST_BE_OBJECT", "matched_rule_ids": [], "result": {}}
    if not isinstance(context, dict):
        return {"ok": False, "error": "DMN_CONTEXT_MUST_BE_OBJECT", "matched_rule_ids": [], "result": {}}

    table_id = str(table.get("id") or "dmn_table")
    hit_policy = str(table.get("hit_policy", "UNIQUE")).upper()
    if hit_policy not in ALLOWED_HIT_POLICIES:
        return {
            "ok": False,
            "table_id": table_id,
            "error": f"UNSUPPORTED_HIT_POLICY:{hit_policy}",
            "matched_rule_ids": [],
            "result": {},
        }

    collect_op = str(table.get("collect_op") or "").lower()
    if hit_policy == "COLLECT":
        collect_op = collect_op or "list"
        if collect_op not in ALLOWED_COLLECT_OPS:
            return {
                "ok": False,
                "table_id": table_id,
                "hit_policy": hit_policy,
                "error": f"UNSUPPORTED_COLLECT_OP:{collect_op}",
                "matched_rule_ids": [],
                "result": {},
            }
    elif hit_policy.startswith("COLLECT_"):
        collect_op = hit_policy.split("_", 1)[1].lower()

    rules = list(table.get("rules") or [])
    matched: list[tuple[int, int, str, dict[str, Any]]] = []
    trace: list[dict[str, Any]] = []

    for idx, rule in enumerate(rules):
        if not isinstance(rule, dict):
            return {
                "ok": False,
                "table_id": table_id,
                "error": f"DMN_INVALID_RULE_AT_{idx}",
                "matched_rule_ids": [],
                "result": {},
            }
        rid = str(rule.get("id") or f"rule_{idx + 1}")
        raw_prio = rule.get("priority")
        if raw_prio is None:
            prio = idx + 1
        else:
            try:
                prio = to_strict_int(raw_prio, field_name=f"{rid}.priority")
            except ValueError as exc:
                return {
                    "ok": False,
                    "table_id": table_id,
                    "error": f"DMN_INVALID_PRIORITY:{exc}",
                    "matched_rule_ids": [],
                    "result": {},
                }
        when = rule.get("when") or {}
        if not isinstance(when, dict):
            return {
                "ok": False,
                "table_id": table_id,
                "error": f"DMN_INVALID_WHEN_AT_{rid}",
                "matched_rule_ids": [],
                "result": {},
            }
        then = dict(rule.get("then") or {})

        ok_rule = True
        for k, pred in when.items():
            present = k in context
            val = context[k] if present else _MISSING
            m_ok, m_err = _match_condition(present, val, pred)
            if m_err:
                return {
                    "ok": False,
                    "table_id": table_id,
                    "hit_policy": hit_policy,
                    "error": m_err,
                    "rule_id": rid,
                    "matched_rule_ids": [],
                    "result": {},
                }
            if not m_ok:
                ok_rule = False
                break
        trace.append({"rule_id": rid, "priority": prio, "matched": ok_rule})
        if ok_rule:
            matched.append((idx, prio, rid, then))

    if not matched:
        if hit_policy == "COLLECT" and collect_op == "list" and "default" not in table:
            default_res: dict[str, Any] = {"items": [], "count": 0}
        elif hit_policy in ("COLLECT", "COLLECT_COUNT") and collect_op == "count" and "default" not in table:
            default_res = {"count": 0}
        else:
            default_res = dict(table.get("default") or {})
        out: dict[str, Any] = {
            "ok": True,
            "table_id": table_id,
            "hit_policy": hit_policy,
            "matched_rule_ids": [],
            "used_default": True,
            "result": default_res,
            "trace": trace,
        }
        if hit_policy.startswith("COLLECT"):
            out["collect_op"] = collect_op
            out["collected_outputs"] = []
        return out

    matched_ids = [m[2] for m in matched]

    if hit_policy == "UNIQUE":
        if len(matched) > 1:
            return {
                "ok": False,
                "table_id": table_id,
                "hit_policy": hit_policy,
                "error": "DMN_UNIQUE_CONFLICT",
                "matched_rule_ids": matched_ids,
                "result": {},
                "trace": trace,
            }
        return {
            "ok": True,
            "table_id": table_id,
            "hit_policy": hit_policy,
            "matched_rule_ids": matched_ids,
            "used_default": False,
            "result": dict(matched[0][3]),
            "trace": trace,
        }

    if hit_policy == "FIRST":
        return {
            "ok": True,
            "table_id": table_id,
            "hit_policy": hit_policy,
            "matched_rule_ids": [matched[0][2]],
            "all_matching_ids": matched_ids,
            "used_default": False,
            "result": dict(matched[0][3]),
            "trace": trace,
        }

    if hit_policy == "PRIORITY":
        ranked = sorted(matched, key=lambda x: (x[1], x[0]))
        return {
            "ok": True,
            "table_id": table_id,
            "hit_policy": hit_policy,
            "matched_rule_ids": [ranked[0][2]],
            "all_matching_ids": matched_ids,
            "used_default": False,
            "result": dict(ranked[0][3]),
            "trace": trace,
        }

    if hit_policy == "ANY":
        first_then = matched[0][3]
        if any(not _strict_eq(m[3], first_then) for m in matched[1:]):
            return {
                "ok": False,
                "table_id": table_id,
                "hit_policy": hit_policy,
                "error": "DMN_ANY_INCONSISTENT_OUTPUTS",
                "matched_rule_ids": matched_ids,
                "result": {},
                "trace": trace,
            }
        return {
            "ok": True,
            "table_id": table_id,
            "hit_policy": hit_policy,
            "matched_rule_ids": matched_ids,
            "used_default": False,
            "result": dict(first_then),
            "trace": trace,
        }

    return _aggregate_collect(
        matched,
        table_id=table_id,
        hit_policy=hit_policy,
        collect_op=collect_op,
        matched_ids=matched_ids,
        trace=trace,
    )
