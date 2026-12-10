# Copyright 2026 RootKnow Global Inc.
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at http://www.apache.org/licenses/LICENSE-2.0
"""Bi-temporal epistemic claim/TTL ledger and integer-cent accounting firewall."""

from __future__ import annotations

from typing import Any

from .schema import (
    ALLOWED_EPISTEMIC_STATES,
    ALLOWED_PLANES,
    INT64_SAFE_CAP,
    parse_utc_iso,
    to_strict_int,
)

FORBIDDEN_ACCOUNTING_EQUIVALENCES = frozenset({
    ("gmv", "revenue"),
    ("gmv", "gva"),
    ("gmv", "gdp"),
    ("gmv", "cash"),
    ("gva", "revenue"),
    ("gva", "cash"),
    ("revenue", "cash"),
    ("commitment", "revenue"),
    ("commitment", "cash"),
    ("pledge", "revenue"),
    ("pledge", "cash"),
    ("forecast", "observed"),
    ("synthetic", "observed"),
})


def audit_epistemic_claims(
    claims: list[dict[str, Any]],
    *,
    as_of: str,
    include_fixtures: bool = False,
    accounting_statements: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Audit bi-temporal claim TTLs, falsifiability, quarantine, and accounting separation.

    `ttl_days=0` permits same-day claims (`age_days == 0`) and marks any claim
    older than 24 hours (`age_days >= 1`) as stale.
    """
    as_of_dt = parse_utc_iso(as_of)

    evaluated: list[dict[str, Any]] = []
    quarantined_excluded: list[str] = []
    stale_claim_ids: list[str] = []
    future_claim_ids: list[str] = []
    missing_timestamp_claim_ids: list[str] = []
    unfalsifiable_claim_ids: list[str] = []
    unknown_claim_ids: list[str] = []
    conflicted_claim_ids: list[str] = []
    firewall_violations: list[dict[str, Any]] = []

    weighted_conf_num = 0
    weighted_conf_den = 0

    for idx, claim in enumerate(claims):
        if not isinstance(claim, dict):
            firewall_violations.append({"claim_index": idx, "code": "INVALID_CLAIM_OBJECT"})
            continue
        cid = str(claim.get("id") or f"claim_{idx + 1}")
        plane = str(claim.get("plane") or "historical_observed")
        epistemic = str(claim.get("epistemic") or "assumed")
        if plane not in ALLOWED_PLANES:
            firewall_violations.append({"claim_id": cid, "code": "INVALID_PLANE", "detail": plane})
            continue
        if epistemic not in ALLOWED_EPISTEMIC_STATES:
            firewall_violations.append({"claim_id": cid, "code": "INVALID_EPISTEMIC", "detail": epistemic})
            continue

        if plane == "quarantined_fixtures" and not include_fixtures:
            quarantined_excluded.append(cid)
            continue

        raw_ttl = claim.get("ttl_days")
        ttl_days = 90 if raw_ttl is None else to_strict_int(raw_ttl, field_name=f"{cid}.ttl_days", min_val=0)

        observed_at_raw = claim.get("observed_at")
        age_days: int | None = None
        is_stale = False
        is_future_violation = False
        missing_ts = False

        if observed_at_raw:
            obs_dt = parse_utc_iso(str(observed_at_raw))
            delta_sec = (as_of_dt - obs_dt).total_seconds()
            if delta_sec < 0 and epistemic == "observed":
                is_future_violation = True
                future_claim_ids.append(cid)
            age_days = max(0, int(delta_sec // 86400))
            if age_days > ttl_days:
                is_stale = True
                stale_claim_ids.append(cid)
        elif epistemic == "observed":
            missing_ts = True
            missing_timestamp_claim_ids.append(cid)

        falsifier = claim.get("falsifier")
        has_falsifier = bool(
            isinstance(falsifier, dict)
            and str(falsifier.get("metric") or "").strip()
            and falsifier.get("kill_threshold") is not None
            and str(falsifier.get("review_by") or "").strip()
        )
        if epistemic in ("assumed", "predicted") and not has_falsifier:
            unfalsifiable_claim_ids.append(cid)
        if epistemic == "unknown":
            unknown_claim_ids.append(cid)
        if epistemic == "conflicted":
            conflicted_claim_ids.append(cid)

        default_conf = 9000 if epistemic == "observed" else (0 if epistemic in ("unknown", "conflicted") else 5000)
        raw_conf = claim.get("confidence_bps")
        base_conf = (
            default_conf
            if raw_conf is None
            else to_strict_int(raw_conf, field_name=f"{cid}.confidence_bps", min_val=0, max_val=10_000)
        )
        eff_conf = base_conf
        if is_stale:
            eff_conf = eff_conf // 2
        if is_future_violation or missing_ts or epistemic in ("unknown", "conflicted"):
            eff_conf = 0

        raw_wt = claim.get("importance_weight")
        weight = 1 if raw_wt is None else to_strict_int(raw_wt, field_name=f"{cid}.importance_weight", min_val=1)
        weighted_conf_num += eff_conf * weight
        weighted_conf_den += weight

        evaluated.append({
            "id": cid,
            "plane": plane,
            "epistemic": epistemic,
            "age_days": age_days,
            "ttl_days": ttl_days,
            "is_stale": is_stale,
            "is_future_violation": is_future_violation,
            "missing_timestamp": missing_ts,
            "has_falsifier": has_falsifier,
            "effective_confidence_bps": eff_conf,
        })

    for st in (accounting_statements or []):
        if not isinstance(st, dict):
            firewall_violations.append({"code": "INVALID_ACCOUNTING_STATEMENT"})
            continue
        sid = str(st.get("id") or "stmt")
        declared_kind = str(st.get("measure_kind") or "").strip().lower()
        claimed_as = str(st.get("claimed_as") or "").strip().lower()
        if (declared_kind, claimed_as) in FORBIDDEN_ACCOUNTING_EQUIVALENCES:
            firewall_violations.append({
                "statement_id": sid,
                "code": "ACCOUNTING_FIREWALL_EQUIVALENCE_VIOLATION",
                "detail": f"Cannot present `{declared_kind}` as `{claimed_as}`",
            })

    total_eval = len(evaluated)
    observed_cnt = sum(
        1
        for e in evaluated
        if e["epistemic"] == "observed"
        and not e["is_stale"]
        and not e["is_future_violation"]
        and not e["missing_timestamp"]
    )
    evidence_coverage_bps = (observed_cnt * 10_000 // total_eval) if total_eval else 0
    weighted_confidence_bps = (weighted_conf_num // weighted_conf_den) if weighted_conf_den else 0

    clean = (
        len(future_claim_ids) == 0
        and len(missing_timestamp_claim_ids) == 0
        and len(unfalsifiable_claim_ids) == 0
        and len(unknown_claim_ids) == 0
        and len(conflicted_claim_ids) == 0
        and len(firewall_violations) == 0
    )

    return {
        "ok": clean,
        "as_of_utc": as_of_dt.isoformat(),
        "include_fixtures": include_fixtures,
        "evaluated_count": total_eval,
        "quarantined_excluded_count": len(quarantined_excluded),
        "quarantined_excluded_ids": quarantined_excluded,
        "evidence_coverage_bps": evidence_coverage_bps,
        "weighted_confidence_bps": weighted_confidence_bps,
        "stale_claim_ids": stale_claim_ids,
        "future_claim_ids": future_claim_ids,
        "missing_timestamp_claim_ids": missing_timestamp_claim_ids,
        "unfalsifiable_claim_ids": unfalsifiable_claim_ids,
        "unknown_claim_ids": unknown_claim_ids,
        "conflicted_claim_ids": conflicted_claim_ids,
        "firewall_violations": firewall_violations,
        "claims": evaluated,
    }


def verify_double_entry_ledger(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Verify exact integer-cent double-entry conservation per entry and across all accounts."""
    if not isinstance(entries, list):
        return {
            "ok": False,
            "entry_count": 0,
            "line_count": 0,
            "max_residual_cents": 0,
            "violations": [{"code": "INVALID_LEDGER_ENTRIES"}],
            "totals_by_currency": {},
            "trial_balance_by_currency": {},
        }

    violations: list[dict[str, Any]] = []
    totals_by_currency: dict[str, dict[str, int]] = {}
    trial_balance_by_currency: dict[str, dict[str, int]] = {}
    seen_entry_ids: set[str] = set()
    line_count = 0
    max_residual_cents = 0

    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            violations.append({"entry_index": idx, "code": "INVALID_ENTRY_OBJECT"})
            continue
        eid = str(entry.get("id") or f"entry_{idx + 1}")
        if eid in seen_entry_ids:
            violations.append({"entry_id": eid, "code": "DUPLICATE_ENTRY_ID"})
            continue
        seen_entry_ids.add(eid)

        declared_kind = str(entry.get("measure_kind") or "").strip().lower()
        claimed_as = str(entry.get("claimed_as") or "").strip().lower()
        if declared_kind and claimed_as and (declared_kind, claimed_as) in FORBIDDEN_ACCOUNTING_EQUIVALENCES:
            violations.append({
                "entry_id": eid,
                "code": "ACCOUNTING_FIREWALL_EQUIVALENCE_VIOLATION",
                "detail": f"Cannot present `{declared_kind}` as `{claimed_as}`",
            })

        lines = entry.get("lines")
        if not isinstance(lines, list) or len(lines) < 2:
            violations.append({"entry_id": eid, "code": "DOUBLE_ENTRY_REQUIRES_AT_LEAST_TWO_LINES"})
            continue

        entry_cur_totals: dict[str, tuple[int, int]] = {}
        entry_valid = True
        for l_idx, line in enumerate(lines):
            if not isinstance(line, dict):
                violations.append({"entry_id": eid, "line_index": l_idx, "code": "INVALID_LINE_OBJECT"})
                entry_valid = False
                continue
            account = str(line.get("account") or "").strip()
            if not account:
                violations.append({"entry_id": eid, "line_index": l_idx, "code": "MISSING_ACCOUNT"})
                entry_valid = False
                continue
            currency = str(line.get("currency") or "USD").strip().upper()
            try:
                debit_cents = to_strict_int(
                    line.get("debit_cents", 0),
                    field_name=f"{eid}.lines[{l_idx}].debit_cents",
                    min_val=0,
                    max_val=INT64_SAFE_CAP,
                )
                credit_cents = to_strict_int(
                    line.get("credit_cents", 0),
                    field_name=f"{eid}.lines[{l_idx}].credit_cents",
                    min_val=0,
                    max_val=INT64_SAFE_CAP,
                )
            except ValueError as exc:
                violations.append({"entry_id": eid, "line_index": l_idx, "code": "INVALID_AMOUNT", "detail": str(exc)})
                entry_valid = False
                continue

            if debit_cents > 0 and credit_cents > 0:
                violations.append({"entry_id": eid, "line_index": l_idx, "code": "AMBIGUOUS_DUAL_SIDED_LINE"})
                entry_valid = False
                continue
            if debit_cents == 0 and credit_cents == 0:
                violations.append({"entry_id": eid, "line_index": l_idx, "code": "ZERO_AMOUNT_LINE"})
                entry_valid = False
                continue

            line_count += 1
            prev_d, prev_c = entry_cur_totals.get(currency, (0, 0))
            entry_cur_totals[currency] = (prev_d + debit_cents, prev_c + credit_cents)

            cur_tb = trial_balance_by_currency.setdefault(currency, {})
            cur_tb[account] = cur_tb.get(account, 0) + debit_cents - credit_cents

        for currency, (d_sum, c_sum) in entry_cur_totals.items():
            cur_tot = totals_by_currency.setdefault(currency, {"debits_cents": 0, "credits_cents": 0, "residual_cents": 0})
            cur_tot["debits_cents"] += d_sum
            cur_tot["credits_cents"] += c_sum
            residual = abs(d_sum - c_sum)
            if residual > max_residual_cents:
                max_residual_cents = residual
            if residual != 0:
                violations.append({
                    "entry_id": eid,
                    "currency": currency,
                    "code": "ENTRY_IMBALANCE",
                    "debits_cents": d_sum,
                    "credits_cents": c_sum,
                    "residual_cents": residual,
                })
        _ = entry_valid

    for currency, cur_tot in totals_by_currency.items():
        cur_tot["residual_cents"] = abs(cur_tot["debits_cents"] - cur_tot["credits_cents"])
        if cur_tot["residual_cents"] > max_residual_cents:
            max_residual_cents = cur_tot["residual_cents"]

    return {
        "ok": len(violations) == 0 and max_residual_cents == 0,
        "entry_count": len(entries),
        "line_count": line_count,
        "max_residual_cents": max_residual_cents,
        "totals_by_currency": totals_by_currency,
        "trial_balance_by_currency": trial_balance_by_currency,
        "violations": violations,
    }
