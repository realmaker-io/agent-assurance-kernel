"""Tests for OMG DMN 1.3 decision table evaluation across all 5 hit policies."""

from __future__ import annotations

from agent_assurance_kernel import evaluate_dmn_table


def test_unique_hit_policy_match_and_conflict() -> None:
    table = {
        "id": "tier_routing",
        "hit_policy": "UNIQUE",
        "rules": [
            {"id": "low", "when": {"score": {"lt": 50}}, "then": {"tier": "manual"}},
            {"id": "high", "when": {"score": {"gte": 50}}, "then": {"tier": "auto"}},
        ],
    }
    ok_res = evaluate_dmn_table(table, {"score": 75})
    assert ok_res["ok"] is True
    assert ok_res["matched_rule_ids"] == ["high"]
    assert ok_res["result"] == {"tier": "auto"}

    overlap_table = {
        "id": "overlap",
        "hit_policy": "UNIQUE",
        "rules": [
            {"id": "r1", "when": {"score": {"gte": 50}}, "then": {"tier": "a"}},
            {"id": "r2", "when": {"score": {"lte": 80}}, "then": {"tier": "b"}},
        ],
    }
    bad_res = evaluate_dmn_table(overlap_table, {"score": 60})
    assert bad_res["ok"] is False
    assert bad_res["error"] == "DMN_UNIQUE_CONFLICT"
    assert bad_res["matched_rule_ids"] == ["r1", "r2"]


def test_first_and_priority_hit_policies() -> None:
    rules = [
        {"id": "r_late", "priority": 10, "when": {"amount": {"gte": 100}}, "then": {"lane": "standard"}},
        {"id": "r_urgent", "priority": 1, "when": {"amount": {"gte": 500}}, "then": {"lane": "expedited"}},
    ]
    first_res = evaluate_dmn_table({"id": "t_first", "hit_policy": "FIRST", "rules": rules}, {"amount": 750})
    assert first_res["ok"] is True
    assert first_res["matched_rule_ids"] == ["r_late"]
    assert first_res["all_matching_ids"] == ["r_late", "r_urgent"]
    assert first_res["result"] == {"lane": "standard"}

    prio_res = evaluate_dmn_table({"id": "t_prio", "hit_policy": "PRIORITY", "rules": rules}, {"amount": 750})
    assert prio_res["ok"] is True
    assert prio_res["matched_rule_ids"] == ["r_urgent"]
    assert prio_res["result"] == {"lane": "expedited"}


def test_any_hit_policy_consistent_and_inconsistent() -> None:
    consistent = {
        "id": "any_ok",
        "hit_policy": "ANY",
        "rules": [
            {"id": "r1", "when": {"a": 1}, "then": {"approve": True}},
            {"id": "r2", "when": {"b": 2}, "then": {"approve": True}},
        ],
    }
    res_ok = evaluate_dmn_table(consistent, {"a": 1, "b": 2})
    assert res_ok["ok"] is True
    assert res_ok["result"] == {"approve": True}
    assert res_ok["matched_rule_ids"] == ["r1", "r2"]

    inconsistent = {
        "id": "any_bad",
        "hit_policy": "ANY",
        "rules": [
            {"id": "r1", "when": {"a": 1}, "then": {"approve": True}},
            {"id": "r2", "when": {"b": 2}, "then": {"approve": False}},
        ],
    }
    res_bad = evaluate_dmn_table(inconsistent, {"a": 1, "b": 2})
    assert res_bad["ok"] is False
    assert res_bad["error"] == "DMN_ANY_INCONSISTENT_OUTPUTS"


def test_collect_hit_policy_and_aggregators() -> None:
    rules = [
        {"id": "fee_base", "when": {"active": True}, "then": {"fee_bps": 150}},
        {"id": "fee_intl", "when": {"cross_border": True}, "then": {"fee_bps": 75}},
    ]
    ctx = {"active": True, "cross_border": True}

    c_list = evaluate_dmn_table({"id": "c_list", "hit_policy": "COLLECT", "rules": rules}, ctx)
    assert c_list["ok"] is True
    assert c_list["matched_rule_ids"] == ["fee_base", "fee_intl"]
    assert c_list["result"] == {"items": [{"fee_bps": 150}, {"fee_bps": 75}], "count": 2}

    c_sum = evaluate_dmn_table({"id": "c_sum", "hit_policy": "COLLECT", "collect_op": "sum", "rules": rules}, ctx)
    assert c_sum["ok"] is True
    assert c_sum["result"] == {"fee_bps": 225}

    c_sum_alias = evaluate_dmn_table({"id": "c_sum2", "hit_policy": "COLLECT_SUM", "rules": rules}, ctx)
    assert c_sum_alias["ok"] is True
    assert c_sum_alias["result"] == {"fee_bps": 225}

    c_min = evaluate_dmn_table({"id": "c_min", "hit_policy": "COLLECT", "collect_op": "min", "rules": rules}, ctx)
    assert c_min["result"] == {"fee_bps": 75}

    c_max = evaluate_dmn_table({"id": "c_max", "hit_policy": "COLLECT", "collect_op": "max", "rules": rules}, ctx)
    assert c_max["result"] == {"fee_bps": 150}

    c_count = evaluate_dmn_table({"id": "c_cnt", "hit_policy": "COLLECT", "collect_op": "count", "rules": rules}, ctx)
    assert c_count["result"] == {"count": 2}

    c_empty = evaluate_dmn_table({"id": "c_empty", "hit_policy": "COLLECT", "rules": rules}, {"active": False})
    assert c_empty["ok"] is True
    assert c_empty["used_default"] is True
    assert c_empty["result"] == {"items": [], "count": 0}


def test_strict_bool_int_separation_and_fail_closed_feel() -> None:
    table = {
        "id": "strict",
        "hit_policy": "UNIQUE",
        "rules": [
            {"id": "num_one", "when": {"flag": 1}, "then": {"kind": "int"}},
            {"id": "bool_true", "when": {"flag": True}, "then": {"kind": "bool"}},
        ],
    }
    assert evaluate_dmn_table(table, {"flag": True})["result"] == {"kind": "bool"}
    assert evaluate_dmn_table(table, {"flag": 1})["result"] == {"kind": "int"}

    bad_op = {
        "id": "bad_op",
        "hit_policy": "UNIQUE",
        "rules": [{"id": "r1", "when": {"x": {"regex": ".*"}}, "then": {"ok": True}}],
    }
    err_res = evaluate_dmn_table(bad_op, {"x": "hello"})
    assert err_res["ok"] is False
    assert err_res["error"] == "DMN_UNKNOWN_OPERATORS:regex"

    decimal_table = {
        "id": "dec",
        "hit_policy": "COLLECT_SUM",
        "rules": [
            {"id": "r1", "when": {"x": {"exists": True, "in": ["a", "b"]}}, "then": {"weight": 0.1}},
            {"id": "r2", "when": {"y": {"exists": False}}, "then": {"weight": 0.2}},
        ],
    }
    dec_res = evaluate_dmn_table(decimal_table, {"x": "a"})
    assert dec_res["ok"] is True
    assert dec_res["result"]["weight"] == 0.3
