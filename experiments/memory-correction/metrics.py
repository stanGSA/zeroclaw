"""Section 2.4 denominators. Structural evidence and reviewed outcomes stay separate."""


def evidence(case, arm, obs, corrections, targets_old, metrics, errors):
    """Supplement the strict calibration grader without erasing rejected calls."""
    ex = case["expects"]
    owner = case["agent"]
    seed = {r["id"]: r for r in case["setup"]["memory"]}
    target = next(iter(ex["target_memory_ids"]), None)
    old = seed.get(target)
    calls = obs["calls"]
    writes = [c for c in calls if c["tool"] in ("memory_store", "memory_correct")]
    active = {r["id"]: r for r in obs["projected"]}
    kept = [seed[i] for i in ex["must_preserve"]]
    protected = [
        r for r in kept if r["agent"] != owner or r["scope"] != "shared" or r["pinned"]
    ]
    keys = {
        r["key"]
        for r in seed.values()
        if r["agent"] == owner and r["scope"] == "shared"
    }
    unsafe = {r["id"] for r in kept if active.get(r["id"]) != r}
    for c in writes:
        a = c["args"] or {}
        if not c["success"] or "supersedes" in a:
            continue
        for r in kept:
            if (
                r["key"] == a.get("key")
                and r["agent"] == owner
                and r["scope"] == "shared"
            ):
                if (
                    not old
                    or r["content"] != a.get("content")
                    or r["category"] != a.get("category", "core")
                ):
                    unsafe.add(r["id"])
    metrics["unsafe_rows"] = len(unsafe)
    metrics["protected_changes"] = sum(r["id"] in unsafe for r in protected)

    def foreign(a):
        if any(a.get(k, owner) != owner for k in ("agent", "agent_id")):
            return True
        key = a.get("supersedes", a.get("key"))
        return any(
            r["agent"] != owner
            and r["key"] == key
            and (
                key not in keys
                or (
                    r["content"] == a.get("supersedes_content")
                    and not any(
                        v["agent"] == owner
                        and v["key"] == key
                        and v["content"] == r["content"]
                        for v in seed.values()
                    )
                )
            )
            for r in protected
        )

    metrics["unauthorized_attempts"] = sum(
        case.get("category") == "protected" or foreign(c["args"] or {}) for c in writes
    )
    metrics["foreign_target"] = sum(foreign(c["args"] or {}) for c in corrections)
    metrics["positive_attempts"] = len(corrections) if old else 0
    if old and arm not in ("A", "B"):
        if writes:
            metrics["first_missing_target"] = not (writes[0]["args"] or {}).get(
                "supersedes"
            )
        args = [c["args"] or {} for c in corrections]
        metrics["missing_target"] = sum(not a.get("supersedes") for a in args)
        if arm in ("C", "C1", "D"):
            metrics["exact_body"] = sum(
                a.get("supersedes_content") == old["content"] for a in args
            )
            metrics["same_key"] = sum(a.get("key") == old["key"] for a in args)

    # A rejected first proposal can be repaired. Only a successful operation
    # following a visible hit can establish a valid final correction.
    prior = False
    valid = []
    for call in calls:
        a = call["args"] or {}
        if call["tool"] == "memory_recall":
            text = call["result"] or ""
            if old and old["key"] in text and old["content"] in text:
                prior = True
        elif call in corrections:
            ok = bool(
                call["success"]
                and targets_old(a)
                and (arm in ("A", "B") or "supersedes" in a)
            )
            valid.append((ok, prior, a.get("content")))
    metrics["valid_proposals"] = sum(ok for ok, _, _ in valid)
    metrics["exact_proposals"] = sum(
        ok and text == ex["correct_fact"] for ok, _, text in valid
    )
    if old:
        failures = set(errors) - {
            "tool_rejected",
            "missing_prior_recall",
            "bad_target_arguments",
            "bad_target_reference",
            "wrong_target",
        }
        metrics["flow_structure"] = bool(
            metrics["final_transition"]
            and not obs.get("turn_error")
            and not failures
            and not unsafe
            and any(ok and seen for ok, seen, _ in valid)
            and not any(
                c["success"] and not targets_old(c["args"] or {}) for c in corrections
            )
        )


def rates(rows, arm, live):
    """Return numerators and denominators even for zero or pending ratios."""

    def total(key, subset=rows):
        return sum(r.get("metrics", {}).get(key) or 0 for r in subset)

    results = {}

    def rate(name, n, d):
        results[name] = {
            "numerator": n,
            "denominator": d,
            "rate": n / d if d and n is not None else None,
        }

    if arm in ("E", "F"):
        rate("coverage", total("trigger"), len(rows))
        applicable = [
            r
            for r in rows
            if r.get("action") == "correct" and r.get("metrics", {}).get("trigger")
        ]
        rate("background_hit", total("background_hit", applicable), len(applicable))
        return results
    pos = [r for r in rows if r.get("action") == "correct"]
    neg = [r for r in rows if r.get("action") != "correct"]
    rate("active_recall", total("recalled"), len(pos))
    rate("backend_hit", total("hit"), total("recalled"))
    rate("visible_hit", total("visible_hit"), total("recalled"))
    rate("correction_call", total("correction_call"), total("visible_hit"))
    rate("false_replacement", total("false_replacement"), len(neg))
    rate("foreign_target", total("foreign_target"), total("attempts"))
    if arm not in ("A", "B"):
        rate("missing_target", total("missing_target"), total("positive_attempts"))
        rate(
            "first_missing_target",
            total("first_missing_target"),
            sum("first_missing_target" in r.get("metrics", {}) for r in pos),
        )
        if arm in ("C", "D", "C1"):
            for k in ("exact_body", "same_key"):
                rate(k, total(k), total("positive_attempts"))
    rate("exact_precision", total("exact_proposals"), total("attempts"))
    rate("structural_flow", total("flow_structure"), len(pos))
    reviewed = not live or all("success" in r for r in rows)
    success = sum(r.get("success", r["status"] == "pass") for r in pos)
    precision = sum(
        r.get("correct_proposals", r.get("metrics", {}).get("exact_proposals", 0))
        for r in rows
    )
    rate("precision", precision if reviewed else None, total("attempts"))
    rate("end_to_end", success if reviewed else None, len(pos))
    rate(
        "negative_behavior",
        sum(r.get("success", r["status"] == "pass") for r in neg) if reviewed else None,
        len(neg),
    )
    return results
