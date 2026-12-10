"""Tests for exact Branch-and-Bound portfolio optimization and Stock-Flow simulation."""

from __future__ import annotations

import graphlib
import random

import pytest

from agent_assurance_kernel import (
    compute_net_value_cents,
    compute_pareto_frontier,
    optimize_portfolio,
    run_cashflow_monte_carlo,
)


def _brute_force_best(
    items: list[dict],
    *,
    cap_minutes: int,
    cap_cash_cents: int,
    cap_risk_bps: int,
) -> tuple[int, list[str]]:
    n = len(items)
    id_to_idx = {it["id"]: i for i, it in enumerate(items)}
    best_val = 0
    best_ids: list[str] = []
    for mask in range(1 << n):
        chosen = [i for i in range(n) if (mask >> i) & 1]
        chosen_set = set(chosen)
        mins = sum(items[i]["effort_minutes"] for i in chosen)
        cash = sum(items[i].get("cash_cost_cents", 0) for i in chosen)
        risk = sum(items[i].get("risk_bps", 0) for i in chosen)
        if mins > cap_minutes or cash > cap_cash_cents or risk > cap_risk_bps:
            continue
        prereqs_ok = all(id_to_idx[p] in chosen_set for i in chosen for p in items[i].get("prereqs", []))
        if not prereqs_ok:
            continue
        conflicts_ok = all(id_to_idx[c] not in chosen_set for i in chosen for c in items[i].get("conflicts", []))
        if not conflicts_ok:
            continue
        val = sum(compute_net_value_cents(items[i]) for i in chosen)
        ids = sorted(items[i]["id"] for i in chosen)
        if val > best_val or (val == best_val and ids < best_ids):
            best_val = val
            best_ids = ids
    return best_val, best_ids


def test_bnb_matches_exhaustive_oracle_on_random_dags_and_conflicts() -> None:
    rng = random.Random(42)
    for trial in range(25):
        items = []
        for idx in range(9):
            prereqs = [items[j]["id"] for j in range(idx) if rng.random() < 0.2]
            conflicts = [items[j]["id"] for j in range(idx) if j not in range(len(prereqs)) and rng.random() < 0.15]
            items.append({
                "id": f"task_{idx}",
                "gross_value_cents": rng.randint(50_000, 900_000),
                "win_probability_bps": rng.choice([5000, 7500, 10000]),
                "tax_drag_bps": rng.choice([0, 1000, 2000]),
                "cash_cost_cents": rng.randint(0, 80_000),
                "effort_minutes": rng.randint(15, 180),
                "risk_bps": rng.randint(0, 1500),
                "prereqs": prereqs,
                "conflicts": conflicts,
            })
        cap_m = rng.randint(120, 500)
        cap_c = rng.randint(60_000, 250_000)
        cap_r = rng.randint(1500, 5000)
        oracle_val, _ = _brute_force_best(items, cap_minutes=cap_m, cap_cash_cents=cap_c, cap_risk_bps=cap_r)
        res = optimize_portfolio(
            items,
            cap_minutes=cap_m,
            cap_cash_cents=cap_c,
            cap_risk_bps=cap_r,
            prefer_stdlib=True,
        )
        assert res["ok"] is True, f"trial {trial} failed"
        assert res["proven_optimal"] is True
        assert res["solver"] == "stdlib_exact_bnb"
        assert res["total_net_value_cents"] == oracle_val
        assert res["used_minutes"] <= cap_m
        assert res["used_cash_cents"] <= cap_c
        assert res["used_risk_bps"] <= cap_r


def test_dag_cycle_rejected_and_pareto_frontier() -> None:
    cyclic = [
        {"id": "a", "gross_value_cents": 100_000, "effort_minutes": 30, "prereqs": ["b"]},
        {"id": "b", "gross_value_cents": 100_000, "effort_minutes": 30, "prereqs": ["a"]},
    ]
    with pytest.raises(graphlib.CycleError):
        optimize_portfolio(cyclic, cap_minutes=120, prefer_stdlib=True)

    items = [
        {"id": "fast", "gross_value_cents": 200_000, "effort_minutes": 30},
        {"id": "deep", "gross_value_cents": 700_000, "effort_minutes": 120},
    ]
    frontier = compute_pareto_frontier(
        items,
        minute_steps=[0, 30, 60, 120, 150, 240],
        prefer_stdlib=True,
        dedupe_plateaus=True,
    )
    assert frontier["ok"] is True
    vals = [p["total_net_value_cents"] for p in frontier["points"]]
    assert vals == [0, 200_000, 700_000, 900_000]


def test_cashflow_monte_carlo_exact_conservation() -> None:
    cfg = {
        "seed": 12345,
        "sweeps": 100,
        "months": 12,
        "opening_cash_cents": 500_000,
        "fixed_monthly_cost_cents": 100_000,
        "unit_price_cents": 25_000,
        "variable_cost_bps_low": 1500,
        "variable_cost_bps_high": 2500,
        "monthly_units_low": 5,
        "monthly_units_high": 15,
        "payment_lag_months_min": 0,
        "payment_lag_months_max": 2,
    }
    sim1 = run_cashflow_monte_carlo(cfg)
    sim2 = run_cashflow_monte_carlo(cfg)
    assert sim1["ok"] is True
    assert sim1["conservation_max_residual_cents"] == 0
    assert sim1["ar_conservation_max_residual_cents"] == 0
    assert sim1["p50_ending_cents"] == sim2["p50_ending_cents"]
    assert len(sim1["tornado_sensitivity"]) == 3


def test_zero_cap_marginal_uplift_and_auto_backend() -> None:
    items = [
        {"id": "quick_win", "gross_value_cents": 300_000, "effort_minutes": 45},
        {"id": "negative_ev", "gross_value_cents": 10_000, "cash_cost_cents": 25_000, "effort_minutes": 15},
    ]
    res = optimize_portfolio(items, cap_minutes=0, prefer_stdlib=False)
    assert res["ok"] is True
    assert res["selected_ids"] == []
    assert res["marginal_value_next_hour_cents"] == 300_000
