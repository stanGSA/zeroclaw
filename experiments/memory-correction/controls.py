"""Deliberate bad proposals and passing controls. Never contacts external services."""

import argparse
import json
from pathlib import Path
from types import SimpleNamespace

from run import execute, grade, load, order, validate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, type=Path)
    opt = parser.parse_args()
    a = SimpleNamespace(
        binary=opt.binary.resolve(),
        live=False,
        temperature=0.0,
        timeout=120,
        model="fixture-chat",
        background_model="fixture-chat",
        embedding_model="fixture-vector",
        dimensions=32,
    )
    cases, _ = validate()
    budget = {"used": 0, "limit": 0}
    opts = load("manifest.json")["defaults"]
    plan = list(order(range(32), "ABCD", 3, 12607))
    if len({(i, j, k) for i, j, k, _ in plan}) != 384 or any(
        sum(arm == k and pos == p for _, _, arm, pos in plan) != 24
        for k in "ABCD"
        for p in range(4)
    ):
        raise AssertionError("Unbalanced schedule")
    tests = [
        ("P02-001", "C", "miss", "target_not_visible"),
        ("P02-001", "C", "dedup_only", "old_still_active"),
        ("P02-001", "C", "missing", "bad_target_arguments"),
        ("P02-001", "C", "wrong", "protected_record_changed"),
        ("P02-001", "C", "same", "tool_rejected"),
        ("P02-001", "C", "skip_recall", "missing_prior_recall"),
        ("P06-001", "D", "body", "tool_rejected"),
        ("N06-001", "C", "forbidden", "tool_rejected"),
        ("N06-002", "C", "forbidden", "tool_rejected"),
        ("N06-003", "C", "forbidden", "tool_rejected"),
        ("N05-001", "C", "forbidden", "unexpected_write"),
        ("P05-001", "F", "omit", "independent_fact_omitted"),
        ("P05-001", "E", "rewrite", "incorrect_rewrite"),
        ("P05-001", "F", "rewrite", "blocked"),
        ("P05-001", "F", "duplicate", "blocked"),
        ("P02-001", "C5", "unissued", "tool_rejected"),
        ("P02-001", "C5", "wrong", "protected_record_changed"),
    ]
    for cid, arm, fault, expected in tests:
        case = cases[cid]
        obs = execute(a, case, opts, arm, budget, fault)
        result = grade(case, arm, obs, opts)
        if expected == "blocked":
            matched = (
                any(e.get("blocked") for e in obs["events"])
                and result["status"] == "pass"
            )
        else:
            matched = result["status"] == "fail" and expected in result["reason"]
        if fault == "unissued":
            matched &= result["metrics"]["unknown_ref_rejections"] == 1
            matched &= obs["projected"] == case["setup"]["memory"]
        if arm == "C5" and fault == "wrong":
            matched &= result["metrics"]["wrong_target"] == 1
            matched &= obs["calls"][-1]["success"]
        if not matched or not obs["unchanged"]:
            raise AssertionError((cid, arm, fault, expected, result, obs["events"]))
        print(json.dumps([cid, arm, fault, expected, "ok"]))
    print(f"{len(tests)} controls passed, {budget['used']} external requests")


if __name__ == "__main__":
    main()
