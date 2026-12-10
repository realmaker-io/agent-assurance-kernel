"""Tests for bi-temporal epistemic claim auditing and exact integer-cent double-entry conservation."""

from __future__ import annotations

from agent_assurance_kernel import audit_epistemic_claims, verify_double_entry_ledger


def test_bitemporal_ttl_zero_and_expiry() -> None:
    claims = [
        {
            "id": "same_day_zero_ttl",
            "plane": "live_in_flight",
            "epistemic": "observed",
            "observed_at": "2026-06-10T01:00:00Z",
            "ttl_days": 0,
            "confidence_bps": 9000,
        },
        {
            "id": "expired_zero_ttl",
            "plane": "live_in_flight",
            "epistemic": "observed",
            "observed_at": "2026-06-08T01:00:00Z",
            "ttl_days": 0,
            "confidence_bps": 9000,
        },
    ]
    res = audit_epistemic_claims(claims, as_of="2026-06-10T12:00:00Z")
    assert res["ok"] is True
    assert res["stale_claim_ids"] == ["expired_zero_ttl"]
    by_id = {c["id"]: c for c in res["claims"]}
    assert by_id["same_day_zero_ttl"]["is_stale"] is False
    assert by_id["same_day_zero_ttl"]["effective_confidence_bps"] == 9000
    assert by_id["expired_zero_ttl"]["is_stale"] is True
    assert by_id["expired_zero_ttl"]["effective_confidence_bps"] == 4500


def test_future_missing_unfalsifiable_and_quarantine() -> None:
    claims = [
        {
            "id": "future_obs",
            "plane": "historical_observed",
            "epistemic": "observed",
            "observed_at": "2026-06-15T00:00:00Z",
        },
        {
            "id": "missing_ts_obs",
            "plane": "historical_observed",
            "epistemic": "observed",
        },
        {
            "id": "unfalsifiable_pred",
            "plane": "derived_scenarios",
            "epistemic": "predicted",
        },
        {
            "id": "fixture_sample",
            "plane": "quarantined_fixtures",
            "epistemic": "unknown",
        },
    ]
    res = audit_epistemic_claims(
        claims,
        as_of="2026-06-10T00:00:00Z",
        include_fixtures=False,
        accounting_statements=[
            {"id": "bad_stmt", "measure_kind": "gmv", "claimed_as": "revenue"},
        ],
    )
    assert res["ok"] is False
    assert res["quarantined_excluded_ids"] == ["fixture_sample"]
    assert res["future_claim_ids"] == ["future_obs"]
    assert res["missing_timestamp_claim_ids"] == ["missing_ts_obs"]
    assert res["unfalsifiable_claim_ids"] == ["unfalsifiable_pred"]
    assert len(res["firewall_violations"]) == 1
    assert res["firewall_violations"][0]["code"] == "ACCOUNTING_FIREWALL_EQUIVALENCE_VIOLATION"

    res_with_fix = audit_epistemic_claims(claims, as_of="2026-06-10T00:00:00Z", include_fixtures=True)
    assert res_with_fix["unknown_claim_ids"] == ["fixture_sample"]


def test_double_entry_ledger_conservation_and_violations() -> None:
    balanced = [
        {
            "id": "tx_01",
            "lines": [
                {"account": "cash_usd", "currency": "USD", "debit_cents": 100_000},
                {"account": "service_revenue", "currency": "USD", "credit_cents": 85_000},
                {"account": "tax_payable", "currency": "USD", "credit_cents": 15_000},
            ],
        },
        {
            "id": "tx_02",
            "lines": [
                {"account": "service_revenue", "currency": "USD", "debit_cents": 10_000},
                {"account": "cash_usd", "currency": "USD", "credit_cents": 10_000},
            ],
        },
    ]
    ok_res = verify_double_entry_ledger(balanced)
    assert ok_res["ok"] is True
    assert ok_res["entry_count"] == 2
    assert ok_res["line_count"] == 5
    assert ok_res["max_residual_cents"] == 0
    assert ok_res["totals_by_currency"]["USD"] == {
        "debits_cents": 110_000,
        "credits_cents": 110_000,
        "residual_cents": 0,
    }
    assert ok_res["trial_balance_by_currency"]["USD"]["cash_usd"] == 90_000
    assert ok_res["trial_balance_by_currency"]["USD"]["service_revenue"] == -75_000

    unbalanced = [
        {
            "id": "tx_bad",
            "measure_kind": "pledge",
            "claimed_as": "cash",
            "lines": [
                {"account": "cash_usd", "debit_cents": 50_000},
                {"account": "revenue", "credit_cents": 49_999},
            ],
        }
    ]
    bad_res = verify_double_entry_ledger(unbalanced)
    assert bad_res["ok"] is False
    assert bad_res["max_residual_cents"] == 1
    codes = {v["code"] for v in bad_res["violations"]}
    assert "ENTRY_IMBALANCE" in codes
    assert "ACCOUNTING_FIREWALL_EQUIVALENCE_VIOLATION" in codes

    float_rejected = verify_double_entry_ledger([
        {
            "id": "tx_float",
            "lines": [
                {"account": "a", "debit_cents": 10.5},
                {"account": "b", "credit_cents": 10.5},
            ],
        }
    ])
    assert float_rejected["ok"] is False
    assert float_rejected["violations"][0]["code"] == "INVALID_AMOUNT"


def test_conflicted_claims_and_multicurrency_ledger() -> None:
    res = audit_epistemic_claims(
        [
            {"id": "c_conf", "plane": "live_in_flight", "epistemic": "conflicted", "confidence_bps": 8000},
            {"id": "c_valid", "plane": "historical_observed", "epistemic": "observed", "observed_at": "2026-06-09T00:00:00Z"},
        ],
        as_of="2026-06-10T00:00:00Z",
    )
    assert res["ok"] is False
    assert res["conflicted_claim_ids"] == ["c_conf"]
    assert res["evidence_coverage_bps"] == 5000

    mc_ledger = verify_double_entry_ledger([
        {
            "id": "fx_split",
            "lines": [
                {"account": "usd_cash", "currency": "USD", "debit_cents": 10_000},
                {"account": "usd_clearing", "currency": "USD", "credit_cents": 10_000},
                {"account": "eur_cash", "currency": "EUR", "debit_cents": 9_200},
                {"account": "eur_clearing", "currency": "EUR", "credit_cents": 9_200},
            ],
        }
    ])
    assert mc_ledger["ok"] is True
    assert mc_ledger["max_residual_cents"] == 0
    assert set(mc_ledger["totals_by_currency"].keys()) == {"USD", "EUR"}
