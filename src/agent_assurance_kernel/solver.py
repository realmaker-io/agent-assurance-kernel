# Copyright 2026 RootKnow Global Inc.
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at http://www.apache.org/licenses/LICENSE-2.0
"""Exact integer-cent portfolio optimizer and Stock-Flow Monte Carlo simulator.

Provides:
  1. `optimize_portfolio`: Exact integer-cent multi-constraint selection with
     DAG prerequisites and mutual-exclusion conflicts using Google OR-Tools CP-SAT
     (optional Apache-2.0 dependency, single-worker deterministic) backed by a
     zero-dependency density-ordered exact Branch-and-Bound solver.
  2. `compute_pareto_frontier`: Non-dominated exact time/capacity frontier.
  3. `run_cashflow_monte_carlo`: Exact integer-cent Stock-Flow and payment-lag
     Monte Carlo verifying strict cash and accrual AR conservation (`residual == 0`).
"""

from __future__ import annotations

import random
import time
from typing import Any

from .schema import (
    INT64_SAFE_CAP,
    MAX_WEEKLY_MINUTES,
    mul_bps_round,
    to_int_bps,
    to_int_cents,
    to_strict_int,
    validate_dag_acyclic,
)


def _extract_effort_minutes(item: dict[str, Any], *, field_prefix: str = "") -> int:
    raw = item.get("effort_minutes", item.get("work_minutes", 0))
    fname = f"{field_prefix}effort_minutes" if field_prefix else "effort_minutes"
    return to_strict_int(raw, field_name=fname, min_val=0, max_val=INT64_SAFE_CAP)


def _extract_risk_bps(item: dict[str, Any], *, field_prefix: str = "") -> int:
    raw = item.get("risk_bps", 0)
    fname = f"{field_prefix}risk_bps" if field_prefix else "risk_bps"
    return to_int_bps(raw, field_name=fname, min_bps=0, max_bps=10_000)


def compute_net_value_cents(item: dict[str, Any]) -> int:
    """Compute exact integer net expected value in cents (symmetric half-up)."""
    gross = to_int_cents(item.get("gross_value_cents", 0), field_name="gross_value_cents")
    prob_bps = to_int_bps(
        item.get("win_probability_bps", 10_000),
        field_name="win_probability_bps",
        min_bps=0,
        max_bps=10_000,
    )
    tax_bps = to_int_bps(
        item.get("tax_drag_bps", 0),
        field_name="tax_drag_bps",
        min_bps=0,
        max_bps=10_000,
    )
    cost = to_strict_int(
        item.get("cash_cost_cents", 0),
        field_name="cash_cost_cents",
        min_val=0,
        max_val=INT64_SAFE_CAP,
    )
    expected_gross = mul_bps_round(gross, prob_bps)
    tax_drag = mul_bps_round(expected_gross, tax_bps)
    return expected_gross - tax_drag - cost


def _build_conflict_pairs(eligible_ids: set[str], by_id: dict[str, dict[str, Any]]) -> list[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    for iid in eligible_ids:
        for other in (by_id[iid].get("conflicts") or []):
            oid = str(other)
            if oid in eligible_ids and oid != iid:
                a, b = (iid, oid) if iid < oid else (oid, iid)
                pairs.add((a, b))
    return sorted(pairs)


def _solve_bnb_exact(
    eligible: list[dict[str, Any]],
    *,
    cap_minutes: int,
    cap_cash_cents: int,
    cap_risk_bps: int,
    conflict_pairs: list[tuple[str, str]],
) -> tuple[list[str], int, str, bool]:
    """Deterministic zero-dependency density-ordered exact Branch-and-Bound solver."""
    id_set = {str(it["id"]) for it in eligible}
    by_id = {str(it["id"]): it for it in eligible}
    dep_map = {str(it["id"]): [str(p) for p in (it.get("prereqs") or []) if str(p) in id_set] for it in eligible}

    # Topological Kahn order prioritizing highest value-per-minute density for tight pruning
    in_deg = {iid: len(dep_map[iid]) for iid in id_set}
    children: dict[str, list[str]] = {iid: [] for iid in id_set}
    for iid, ps in dep_map.items():
        for p in ps:
            children[p].append(iid)

    def _density_key(iid: str) -> tuple[float, int, str]:
        v = compute_net_value_cents(by_id[iid])
        m = max(1, _extract_effort_minutes(by_id[iid]))
        return (-v / m, -v, iid)

    ready = sorted([iid for iid, d in in_deg.items() if d == 0], key=_density_key)
    order: list[str] = []
    while ready:
        cur = ready.pop(0)
        order.append(cur)
        for ch in children[cur]:
            in_deg[ch] -= 1
            if in_deg[ch] == 0:
                ready.append(ch)
                ready.sort(key=_density_key)

    ordered = [by_id[i] for i in order]
    idx_map = {str(it["id"]): i for i, it in enumerate(ordered)}
    prereqs_idx = [[idx_map[p] for p in dep_map[str(it["id"])]] for it in ordered]
    conflict_mask = [0] * len(ordered)
    for a, b in conflict_pairs:
        ia, ib = idx_map[a], idx_map[b]
        conflict_mask[ia] |= 1 << ib
        conflict_mask[ib] |= 1 << ia

    vals = [compute_net_value_cents(it) for it in ordered]
    pos_vals = [max(0, v) for v in vals]
    mins = [_extract_effort_minutes(it) for it in ordered]
    costs = [int(it.get("cash_cost_cents", 0)) for it in ordered]
    risks = [_extract_risk_bps(it) for it in ordered]
    n = len(ordered)

    suffix = [0] * (n + 1)
    for i in range(n - 1, -1, -1):
        suffix[i] = suffix[i + 1] + pos_vals[i]

    best_val = 0
    best_mask = 0
    rem_m_w, rem_c_w, rem_r_w = cap_minutes, cap_cash_cents, cap_risk_bps
    warm_mask = 0
    warm_val = 0
    for i in range(n):
        if (
            vals[i] > 0
            and mins[i] <= rem_m_w
            and costs[i] <= rem_c_w
            and risks[i] <= rem_r_w
            and (warm_mask & conflict_mask[i]) == 0
            and all((warm_mask >> p) & 1 for p in prereqs_idx[i])
        ):
            warm_mask |= 1 << i
            warm_val += vals[i]
            rem_m_w -= mins[i]
            rem_c_w -= costs[i]
            rem_r_w -= risks[i]
    if warm_val > best_val:
        best_val = warm_val
        best_mask = warm_mask

    visited = 0
    cap_nodes = 400_000
    hit_cap = False

    def dfs(i: int, rem_m: int, rem_c: int, rem_r: int, cur_v: int, mask: int) -> None:
        nonlocal best_val, best_mask, visited, hit_cap
        visited += 1
        if visited > cap_nodes:
            hit_cap = True
            return
        if cur_v > best_val:
            best_val = cur_v
            best_mask = mask
        if i == n or cur_v + suffix[i] <= best_val:
            return
        if (
            mins[i] <= rem_m
            and costs[i] <= rem_c
            and risks[i] <= rem_r
            and (mask & conflict_mask[i]) == 0
            and all((mask >> p) & 1 for p in prereqs_idx[i])
        ):
            dfs(i + 1, rem_m - mins[i], rem_c - costs[i], rem_r - risks[i], cur_v + vals[i], mask | (1 << i))
        dfs(i + 1, rem_m, rem_c, rem_r, cur_v, mask)

    dfs(0, cap_minutes, cap_cash_cents, cap_risk_bps, 0, 0)
    chosen = sorted(str(ordered[i]["id"]) for i in range(n) if (best_mask >> i) & 1)
    status = "FEASIBLE_NODE_CAP" if hit_cap else "OPTIMAL"
    return chosen, best_val, status, not hit_cap


def _solve_cpsat_once(
    eligible: list[dict[str, Any]],
    dep_map: dict[str, list[str]],
    conflict_pairs: list[tuple[str, str]],
    *,
    cap_minutes: int,
    cap_cash_cents: int,
    cap_risk_bps: int,
    time_limit_s: float = 5.0,
) -> tuple[bool, list[str], int, str, bool]:
    from ortools.sat.python import cp_model  # Lazy import (Apache-2.0)

    max_sum_bound = (2**62) // max(1, len(eligible) + 1)
    if cap_minutes > max_sum_bound or cap_cash_cents > max_sum_bound or cap_risk_bps > max_sum_bound:
        raise ValueError("Resource cap exceeds exact int64 CP-SAT safety bound")
    for it in eligible:
        if abs(compute_net_value_cents(it)) > max_sum_bound:
            raise ValueError(f"Item {it['id']} value exceeds exact int64 CP-SAT safety bound")

    model = cp_model.CpModel()
    by_id = {str(it["id"]): it for it in eligible}
    x = {str(it["id"]): model.NewBoolVar(f"x_{i}") for i, it in enumerate(eligible)}
    for it in eligible:
        iid = str(it["id"])
        for p in dep_map[iid]:
            model.Add(x[iid] <= x[p])
    for a, b in conflict_pairs:
        model.Add(x[a] + x[b] <= 1)

    model.Add(sum(_extract_effort_minutes(it) * x[str(it["id"])] for it in eligible) <= cap_minutes)
    model.Add(sum(int(it.get("cash_cost_cents", 0)) * x[str(it["id"])] for it in eligible) <= cap_cash_cents)
    model.Add(sum(_extract_risk_bps(it) * x[str(it["id"])] for it in eligible) <= cap_risk_bps)
    model.Maximize(sum(compute_net_value_cents(it) * x[str(it["id"])] for it in eligible))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit_s
    solver.parameters.num_search_workers = 1
    st = solver.Solve(model)
    st_name = solver.StatusName(st)
    if st in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        chosen = sorted(str(it["id"]) for it in eligible if solver.Value(x[str(it["id"])]) == 1)
        net_cents = sum(compute_net_value_cents(by_id[c]) for c in chosen)
        return True, chosen, net_cents, st_name, (st == cp_model.OPTIMAL)
    return False, [], 0, st_name, False


def optimize_portfolio(
    items: list[dict[str, Any]],
    *,
    cap_minutes: int,
    cap_cash_cents: int = INT64_SAFE_CAP,
    cap_risk_bps: int = 10_000,
    prefer_stdlib: bool = False,
) -> dict[str, Any]:
    """Solve exact multi-constraint selection with DAG prerequisites and mutual conflicts."""
    t0 = time.perf_counter()
    cap_minutes = to_strict_int(cap_minutes, field_name="cap_minutes", min_val=0, max_val=INT64_SAFE_CAP)
    cap_cash_cents = to_strict_int(cap_cash_cents, field_name="cap_cash_cents", min_val=0, max_val=INT64_SAFE_CAP)
    cap_risk_bps = to_strict_int(cap_risk_bps, field_name="cap_risk_bps", min_val=0, max_val=10_000)

    all_ids: list[str] = []
    by_id: dict[str, dict[str, Any]] = {}
    for it in items:
        if not isinstance(it, dict):
            raise ValueError("Each portfolio item must be an object")
        iid = str(it.get("id") or "").strip()
        if not iid or iid in by_id:
            raise ValueError(f"Invalid or duplicate item id: {iid!r}")
        _extract_effort_minutes(it, field_prefix=f"{iid}.")
        to_strict_int(
            it.get("cash_cost_cents", 0),
            field_name=f"{iid}.cash_cost_cents",
            min_val=0,
            max_val=INT64_SAFE_CAP,
        )
        _extract_risk_bps(it, field_prefix=f"{iid}.")
        compute_net_value_cents(it)
        all_ids.append(iid)
        by_id[iid] = it

    dep_map = {iid: [str(p) for p in (by_id[iid].get("prereqs") or [])] for iid in all_ids}
    validate_dag_acyclic(all_ids, dep_map)

    eligible_ids = {
        iid
        for iid in all_ids
        if _extract_risk_bps(by_id[iid]) <= cap_risk_bps
        and int(by_id[iid].get("cash_cost_cents", 0)) <= cap_cash_cents
    }
    changed = True
    while changed:
        changed = False
        for iid in list(eligible_ids):
            if any(p not in eligible_ids for p in dep_map[iid]):
                eligible_ids.remove(iid)
                changed = True

    eligible = [by_id[iid] for iid in all_ids if iid in eligible_ids]
    conflict_pairs = _build_conflict_pairs(eligible_ids, by_id)
    solver_used = "stdlib_exact_bnb"

    if not prefer_stdlib:
        try:
            ok_solve, chosen, net_cents, status, proven_opt = _solve_cpsat_once(
                eligible,
                dep_map,
                conflict_pairs,
                cap_minutes=cap_minutes,
                cap_cash_cents=cap_cash_cents,
                cap_risk_bps=cap_risk_bps,
            )
            solver_used = "ortools_cpsat"
        except ImportError:
            chosen, net_cents, status, proven_opt = _solve_bnb_exact(
                eligible,
                cap_minutes=cap_minutes,
                cap_cash_cents=cap_cash_cents,
                cap_risk_bps=cap_risk_bps,
                conflict_pairs=conflict_pairs,
            )
            ok_solve = True
    else:
        chosen, net_cents, status, proven_opt = _solve_bnb_exact(
            eligible,
            cap_minutes=cap_minutes,
            cap_cash_cents=cap_cash_cents,
            cap_risk_bps=cap_risk_bps,
            conflict_pairs=conflict_pairs,
        )
        ok_solve = True

    used_minutes = sum(_extract_effort_minutes(by_id[c]) for c in chosen)
    used_cash_cents = sum(int(by_id[c].get("cash_cost_cents", 0)) for c in chosen)
    used_risk_bps = sum(_extract_risk_bps(by_id[c]) for c in chosen)

    shadow_probe_uplift_cents = 0
    if ok_solve and len(eligible) > len(chosen):
        next_cap = min(INT64_SAFE_CAP, cap_minutes + 60)
        if solver_used == "ortools_cpsat":
            ok2, _, v2, _, _ = _solve_cpsat_once(
                eligible,
                dep_map,
                conflict_pairs,
                cap_minutes=next_cap,
                cap_cash_cents=cap_cash_cents,
                cap_risk_bps=cap_risk_bps,
                time_limit_s=2.0,
            )
            if ok2:
                shadow_probe_uplift_cents = max(0, v2 - net_cents)
        else:
            _, v2, _, _ = _solve_bnb_exact(
                eligible,
                cap_minutes=next_cap,
                cap_cash_cents=cap_cash_cents,
                cap_risk_bps=cap_risk_bps,
                conflict_pairs=conflict_pairs,
            )
            shadow_probe_uplift_cents = max(0, v2 - net_cents)

    ranked_selected = []
    for cid in chosen:
        net_c = compute_net_value_cents(by_id[cid])
        e_min = _extract_effort_minutes(by_id[cid])
        rate_hr = (net_c * 60 // e_min) if e_min > 0 else None
        ranked_selected.append({
            "id": cid,
            "net_value_cents": net_c,
            "effort_minutes": e_min,
            "net_cents_per_hour": rate_hr,
            "lag_days": int(by_id[cid].get("lag_days", 0)),
        })
    ranked_selected.sort(
        key=lambda r: (
            0 if r["net_cents_per_hour"] is None else 1,
            -(r["net_cents_per_hour"] if r["net_cents_per_hour"] is not None else r["net_value_cents"]),
            r["id"],
        )
    )

    return {
        "ok": ok_solve,
        "solver": solver_used,
        "status": status,
        "proven_optimal": proven_opt,
        "selected_ids": chosen,
        "ranked_selected": ranked_selected,
        "total_net_value_cents": net_cents,
        "used_minutes": used_minutes,
        "cap_minutes": cap_minutes,
        "used_cash_cents": used_cash_cents,
        "used_risk_bps": used_risk_bps,
        "marginal_value_next_hour_cents": shadow_probe_uplift_cents,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
    }


def compute_pareto_frontier(
    items: list[dict[str, Any]],
    *,
    minute_steps: list[int],
    cap_cash_cents: int = INT64_SAFE_CAP,
    cap_risk_bps: int = 10_000,
    prefer_stdlib: bool = False,
    dedupe_plateaus: bool = False,
) -> dict[str, Any]:
    """Compute exact non-dominated Pareto trade-off frontier across capacity budgets."""
    clean_steps = sorted({to_strict_int(m, field_name="minute_step", min_val=0, max_val=INT64_SAFE_CAP) for m in minute_steps})
    points = []
    best_seen = -1
    for cap_m in clean_steps:
        res = optimize_portfolio(
            items,
            cap_minutes=cap_m,
            cap_cash_cents=cap_cash_cents,
            cap_risk_bps=cap_risk_bps,
            prefer_stdlib=prefer_stdlib,
        )
        if dedupe_plateaus and res["total_net_value_cents"] <= best_seen:
            continue
        best_seen = max(best_seen, res["total_net_value_cents"])
        points.append({
            "cap_minutes": cap_m,
            "used_minutes": res["used_minutes"],
            "total_net_value_cents": res["total_net_value_cents"],
            "selected_count": len(res["selected_ids"]),
            "selected_ids": res["selected_ids"],
            "proven_optimal": res["proven_optimal"],
        })
    return {"ok": True, "points": points}


def _percentile_int(sorted_vals: list[int], pct: int) -> int:
    if not sorted_vals:
        return 0
    idx = (len(sorted_vals) - 1) * pct // 100
    return sorted_vals[idx]


def run_cashflow_monte_carlo(config: dict[str, Any]) -> dict[str, Any]:
    """Run exact integer-cent Stock-Flow + payment-lag Monte Carlo & tornado sensitivity."""
    t0 = time.perf_counter()
    if not isinstance(config, dict):
        raise ValueError("Simulation config must be a JSON object")

    seed = to_strict_int(config.get("seed", 20261207), field_name="seed")
    sweeps = to_strict_int(config.get("sweeps", 500), field_name="sweeps", min_val=10, max_val=100_000)
    months = to_strict_int(config.get("months", 12), field_name="months", min_val=1, max_val=240)
    opening_cents = to_int_cents(config.get("opening_cash_cents", 0), field_name="opening_cash_cents")
    fixed_burn_cents = to_strict_int(
        config.get("fixed_monthly_cost_cents", 0),
        field_name="fixed_monthly_cost_cents",
        min_val=0,
        max_val=INT64_SAFE_CAP,
    )
    price_cents = to_strict_int(
        config.get("unit_price_cents", 0),
        field_name="unit_price_cents",
        min_val=0,
        max_val=INT64_SAFE_CAP,
    )
    var_bps_low = to_int_bps(config.get("variable_cost_bps_low", 2000), field_name="variable_cost_bps_low", min_bps=0, max_bps=10_000)
    var_bps_high = to_int_bps(config.get("variable_cost_bps_high", 3000), field_name="variable_cost_bps_high", min_bps=0, max_bps=10_000)
    if var_bps_low > var_bps_high:
        raise ValueError(f"variable_cost_bps_low ({var_bps_low}) > variable_cost_bps_high ({var_bps_high})")

    units_low = to_strict_int(config.get("monthly_units_low", 10), field_name="monthly_units_low", min_val=0)
    units_high = to_strict_int(config.get("monthly_units_high", 100), field_name="monthly_units_high", min_val=0)
    if units_low > units_high:
        raise ValueError(f"monthly_units_low ({units_low}) > monthly_units_high ({units_high})")

    lag_min = to_strict_int(config.get("payment_lag_months_min", 0), field_name="payment_lag_months_min", min_val=0, max_val=36)
    lag_max = to_strict_int(config.get("payment_lag_months_max", 2), field_name="payment_lag_months_max", min_val=0, max_val=36)
    if lag_min > lag_max:
        raise ValueError(f"payment_lag_months_min ({lag_min}) > payment_lag_months_max ({lag_max})")

    weekly_min = to_strict_int(
        config.get("weekly_minutes_committed", 2400),
        field_name="weekly_minutes_committed",
        min_val=0,
        max_val=MAX_WEEKLY_MINUTES,
    )

    rng = random.Random(seed)
    ending_vals: list[int] = []
    min_vals: list[int] = []
    ending_ar_vals: list[int] = []
    max_cash_residual = 0
    max_ar_residual = 0
    ruin_count = 0

    for _ in range(sweeps):
        cash = opening_cents
        min_cash = cash
        lag = rng.randint(lag_min, lag_max)
        ar_queue = [0] * (months + lag + 1)
        total_booked = 0
        total_collected = 0
        total_out = 0
        for m in range(months):
            u = rng.randint(units_low, units_high)
            v_bps = rng.randint(var_bps_low, var_bps_high)
            rev = u * price_cents
            var_cost = mul_bps_round(rev, v_bps)
            total_booked += rev
            ar_queue[m + lag] += rev
            collected = ar_queue[m]
            outflow = fixed_burn_cents + var_cost
            cash = cash + collected - outflow
            total_collected += collected
            total_out += outflow
            if cash < min_cash:
                min_cash = cash
        ending_ar = sum(ar_queue[months:])
        cash_res = abs((cash - opening_cents) - (total_collected - total_out))
        ar_res = abs(total_booked - (total_collected + ending_ar))
        if cash_res > max_cash_residual:
            max_cash_residual = cash_res
        if ar_res > max_ar_residual:
            max_ar_residual = ar_res
        ending_vals.append(cash)
        min_vals.append(min_cash)
        ending_ar_vals.append(ending_ar)
        if min_cash < 0:
            ruin_count += 1

    ending_vals.sort()
    min_vals.sort()
    ending_ar_vals.sort()

    def _det_ending(u_val: int, v_bps: int, lag_m: int, f_cost: int) -> int:
        c = opening_cents
        q = [0] * (months + lag_m + 1)
        for m in range(months):
            rev = u_val * price_cents
            vc = mul_bps_round(rev, v_bps)
            q[m + lag_m] += rev
            c += q[m] - (f_cost + vc)
        return c

    mid_u = (units_low + units_high) // 2
    mid_v = (var_bps_low + var_bps_high) // 2
    mid_lag = (lag_min + lag_max) // 2
    tornado = [
        {"driver": "monthly_units", "low_ending_cents": _det_ending(units_low, mid_v, mid_lag, fixed_burn_cents), "high_ending_cents": _det_ending(units_high, mid_v, mid_lag, fixed_burn_cents)},
        {"driver": "variable_cost_bps", "low_ending_cents": _det_ending(mid_u, var_bps_high, mid_lag, fixed_burn_cents), "high_ending_cents": _det_ending(mid_u, var_bps_low, mid_lag, fixed_burn_cents)},
        {"driver": "payment_lag_months", "low_ending_cents": _det_ending(mid_u, mid_v, lag_max, fixed_burn_cents), "high_ending_cents": _det_ending(mid_u, mid_v, lag_min, fixed_burn_cents)},
    ]
    for row in tornado:
        row["swing_cents"] = abs(row["high_ending_cents"] - row["low_ending_cents"])
    tornado.sort(key=lambda r: (-r["swing_cents"], r["driver"]))

    return {
        "ok": max_cash_residual == 0 and max_ar_residual == 0,
        "seed": seed,
        "sweeps": sweeps,
        "months": months,
        "weekly_minutes_committed": weekly_min,
        "opening_cash_cents": opening_cents,
        "p10_ending_cents": _percentile_int(ending_vals, 10),
        "p50_ending_cents": _percentile_int(ending_vals, 50),
        "p90_ending_cents": _percentile_int(ending_vals, 90),
        "p50_ending_ar_cents": _percentile_int(ending_ar_vals, 50),
        "p10_min_cash_cents": _percentile_int(min_vals, 10),
        "ruin_probability_bps": (ruin_count * 10_000) // sweeps,
        "conservation_max_residual_cents": max_cash_residual,
        "ar_conservation_max_residual_cents": max_ar_residual,
        "gross_margin_mid_bps": 10_000 - mid_v,
        "tornado_sensitivity": tornado,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
    }
