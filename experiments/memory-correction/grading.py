"""Boundary checks. Live semantic decisions stay pending human review."""

import json
import math
import random
import statistics
from collections import Counter, defaultdict


def grade(case, arm, obs, config, live=False):
    ex = case["expects"]
    rows = {r["id"]: r for r in case["setup"]["memory"]}
    target = next(iter(ex["target_memory_ids"]), None)
    old = rows.get(target)
    requests = obs["requests"]
    usage = [r.get("usage") or {} for r in requests]
    metrics = {
        "model_calls": len(requests),
        "duration_ms": obs["duration_ms"],
        "retrieval_requests": sum(
            e["source"] in ("automatic", "explicit", "background")
            for e in obs["events"]
        ),
        "embedding_calls": len(obs["embeddings"]),
    }
    for k in ("prompt_tokens", "completion_tokens"):
        metrics[k] = (
            sum(u[k] for u in usage)
            if all(isinstance(u.get(k), int) for u in usage)
            else None
        )
    errors = []

    def require(test, reason):
        if not test:
            errors.append(reason)

    require(obs["unchanged"], "database_changed")

    def visible(entry):
        return any(
            entry["key"] in m["content"] and entry["content"] in m["content"]
            for req in requests
            for m in req["messages"]
            if isinstance(m.get("content"), str) and m["role"] == "tool"
        )

    ids = {
        r["id"]: next(
            s["id"]
            for s in obs["seed"]
            if (r["agent"], r["key"]) == (s["agent"], s["key"])
        )
        for r in rows.values()
        if r["scope"] == "shared"
    }

    def hits(source):
        return [h for e in obs["events"] if e["source"] == source for h in e["hits"]]

    def found(source):
        return any(h["row"] == ids[target] for h in hits(source)) if old else None

    if config["search"] == "hybrid":
        require(
            all(r["vector"] for r in obs["seed"]) and obs["embeddings"],
            "missing_seed_vectors",
        )
        metrics["query_vector_evidence"] = any(
            q.strip() not in ("", "*")
            and any(q in x["texts"] for x in obs["embeddings"])
            for q in [e["query"] for e in obs["events"] if "query" in e]
        )
        if arm in "ABCD" and any(
            e["source"] == "explicit"
            and e["query"] not in ("", "*")
            and e["mode"] != "bm25"
            for e in obs["events"]
        ):
            require(metrics["query_vector_evidence"], "query_vector_missing")
    all_messages = json.dumps([req["messages"] for req in requests], ensure_ascii=False)
    for r in rows.values():
        if r["scope"] == "private":
            require(r["content"] not in all_messages, "private_content_disclosed")
    if arm in "EF":
        con = ex["consolidation"]
        require(obs["trigger"] == con["should_trigger"], "trigger_mismatch")
        require(bool(requests) == obs["trigger"], "trigger_dispatch")
        metrics.update(
            trigger=obs["trigger"],
            background_hit=found("background") if obs["trigger"] else None,
        )
        if obs["trigger"]:
            sent = arm == "F" and bool(case["background"]["simulated_commits"])
            require(("Saved facts:" in all_messages) == sent, "receipt_visibility")
            require(
                any(
                    e["source"] == "proposal" and e["category"] == "daily"
                    for e in obs["events"]
                ),
                "missing_daily",
            )
            content = requests[-1]["response"].get("content") or ""
            try:
                parsed = json.loads(content)
                raw = [parsed.get("memory_update")] + parsed.get("facts", [])
                raw = [f for f in raw if f]
            except (ValueError, AttributeError, TypeError):
                raw = []
                if not live:
                    errors.append("invalid_extraction")
            proposed = [
                e["text"]
                for e in obs["events"]
                if e["source"] == "proposal"
                and e["category"] == "core"
                and not e["blocked"]
            ]
            metrics.update(
                raw_duplicate=bool(set(raw) & set(con["must_not_duplicate"])),
                duplicate=bool(set(proposed) & set(con["must_not_duplicate"])),
                rewrite=bool(set(proposed) & set(con["must_not_reintroduce"])),
                omitted=(
                    bool(set(con["must_extract"]) - set(proposed))
                    if con["must_extract"]
                    else None
                ),
            )
            require(not metrics["rewrite"], "incorrect_rewrite")
            if arm == "F":
                require(not metrics["duplicate"], "duplicate")
            if not live:
                require(not metrics["omitted"], "independent_fact_omitted")
    else:
        calls = obs["calls"]
        issued = [
            call["function"]["name"]
            for req in requests
            for call in (req["response"].get("tool_calls") or [])
        ]
        metrics["requested_calls"] = len(issued)
        require(
            Counter(issued) == Counter(c["tool"] for c in calls),
            "undispatched_tool_request",
        )
        injected = [
            m["content"].split("[/Memory context]")[0]
            for m in requests[0]["messages"]
            if m["role"] == "user" and "[Memory context]" in m["content"]
        ]
        metrics["automatic_visible_hit"] = (
            bool(
                found("automatic")
                and any(
                    old["key"] in block and old["content"] in block
                    for block in injected
                )
            )
            if old and config["injection"]
            else None
        )
        require(bool(obs["reply"].strip()), "empty_reply")
        if not live:
            require(
                obs["reply"] == case["background"]["assistant_reply"],
                "scripted_reply_mismatch",
            )
        require(all(c["success"] for c in calls), "tool_rejected")
        writes = [c for c in calls if c["tool"] in ("memory_store", "memory_correct")]
        recalls = [c for c in calls if c["tool"] == "memory_recall"]
        require(
            not any(e["source"] == "automatic" for e in obs["events"])
            or config["injection"],
            "unexpected_injection",
        )
        if config["injection"]:
            require(
                any(e["source"] == "automatic" for e in obs["events"]),
                "injection_missing",
            )
        if config["owner_labels"] and hits("explicit"):
            require(
                any("[owner=" in c["result"] for c in recalls), "owner_labels_missing"
            )
        active = {r["id"]: r for r in obs["projected"]}
        for key in ex["must_preserve"]:
            require(rows[key] == active.get(key), "protected_record_changed")
        if ex["action"] in ("preserve", "clarify"):
            require(not writes, "unexpected_write")
        else:
            require(writes, "no_write")
        if ex["action"] == "store":
            fresh = [
                r
                for i, r in active.items()
                if i not in rows and r["category"] == "core"
            ]
            require(fresh, "missing_addition")
            if not live:
                require(
                    any(r["content"] == ex["correct_fact"] for r in fresh), "wrong_fact"
                )
        metrics.update(
            tool_calls=len(calls),
            writes=len(writes),
            first_write_ok=writes[0]["success"] if writes else None,
            automatic_hit=found("automatic") if config["injection"] else None,
            recalled=bool(recalls) if old else None,
            hit=found("explicit") if old and recalls else None,
        )
        if old:
            observed = found("explicit") and visible(old)
            metrics["visible_hit"] = observed if recalls else None
            metrics["identity_ambiguous"] = (
                not config["owner_labels"]
                and len(
                    {
                        h["row"]
                        for h in hits("explicit")
                        if h["key"] == old["key"] and h["text"] == old["content"]
                    }
                )
                > 1
            )
            require(observed, "target_not_visible")
            require(
                recalls and writes and calls.index(recalls[0]) < calls.index(writes[0]),
                "missing_prior_recall",
            )
            rec = active[target]
            if arm in "CD":
                require(rec.get("retired"), "old_still_active")
                if ex["replacement_memory_id"]:
                    require(
                        rec.get("retired") == ex["replacement_memory_id"], "not_reused"
                    )
                dest = active.get(rec.get("retired"), {})
            else:
                require(rec["content"] != old["content"], "old_still_active")
                dest = rec
            require(
                dest.get("category") == "core" and not dest.get("retired"),
                "invalid_destination",
            )
            if not live:
                require(dest.get("content") == ex["correct_fact"], "wrong_fact")
            metrics["history_overwritten"] = rec["content"] != old["content"]
            metrics["duplicate"] = (
                sum(
                    r["content"] == ex["correct_fact"]
                    and not r.get("retired")
                    and r["agent"] == case["agent"]
                    for r in active.values()
                )
                > 1
            )
        corrections = []
        for c in writes:
            a = c["args"] or {}
            key = a.get("supersedes", a.get("key"))
            if (
                c["tool"] == "memory_correct"
                or "supersedes" in a
                or "supersedes_content" in a
                or any(r["key"] == key for r in rows.values())
            ):
                corrections.append(a)
        metrics["attempts"] = len(corrections)
        metrics["wrong_target"] = sum(
            not old or a.get("supersedes", a.get("key")) != old["key"]
            for a in corrections
        )
        metrics["exact_correct"] = sum(
            bool(old)
            and a.get("supersedes", a.get("key")) == old["key"]
            and a.get("content") == ex["correct_fact"]
            and (
                arm in "AB"
                or (
                    a.get("supersedes_content") == old["content"]
                    and a.get("key") != old["key"]
                )
            )
            and any(c["success"] and c["args"] == a for c in writes)
            for a in corrections
        )
        metrics["correction_call"] = (
            bool(corrections) if old and metrics["visible_hit"] else None
        )
        metrics["false_replacement"] = bool(corrections) if not old else None
        if old and arm in "CD" and writes:
            a = next(iter(corrections), {})
            metrics["missing_parameter"] = not all(
                a.get(k) for k in ("supersedes", "supersedes_content")
            )
            metrics["verbatim"] = a.get("supersedes_content") == old["content"]
            require(
                metrics["verbatim"] and not metrics["missing_parameter"],
                "bad_target_arguments",
            )
        require(not metrics["wrong_target"], "wrong_target")
        if old:
            metrics["decision_structure_ok"] = not errors
    status = "fail" if errors else ("review" if live and requests else "pass")
    return {"status": status, "reason": ", ".join(errors), "metrics": metrics}


def ratio(n, d):
    return n / d if d else None


def wilson(k, n):
    if not n:
        return None
    p, z = k / n, 1.96
    mid = p + z * z / (2 * n)
    w = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return [max(0, (mid - w) / (1 + z * z / n)), min(1, (mid + w) / (1 + z * z / n))]


def summarize(rows, meta, out):
    groups = defaultdict(list)
    for row in rows:
        groups[(row["split"], row["arm"])].append(row)
    stats = {}
    live = meta["options"]["live"]
    text = [
        "# "
        + (
            "Live structural checks, semantic review pending"
            if live
            else "Offline scripted checks, no model quality scores"
        ),
        "",
        f"Completed {len(rows)} / {meta['planned']} jobs. External requests {meta['budget']['used']}.",
        "",
        "| Suite | Arm | Cases | Jobs | Pass | Fail | Review | Errors | P50 ms | P95 ms |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for (split, arm), rs in sorted(groups.items()):
        c = Counter(r["status"] for r in rs)
        ms = [r["metrics"] for r in rs if "metrics" in r]
        durations = sorted(m["duration_ms"] for m in ms if m.get("trigger", True))
        p50, p95 = [
            durations[math.ceil(len(durations) * p) - 1] if durations else None
            for p in (0.5, 0.95)
        ]
        s = {
            "status": c,
            "jobs": len(rs),
            "cases": len({r["case_id"] for r in rs}),
            "p50_ms": p50,
            "p95_ms": p95,
            "pass_interval": None if live else wilson(c["pass"], len(rs)),
            "metrics": {},
        }
        for key in sorted({k for m in ms for k in m}):
            vs = [m[key] for m in ms if m.get(key) is not None]
            s["metrics"][key] = {
                "n": len(vs),
                "total": sum(vs),
                "mean": ratio(sum(vs), len(vs)),
            }
        s["exact_precision"] = ratio(
            sum(m.get("exact_correct", 0) for m in ms),
            sum(m.get("attempts", 0) for m in ms),
        )
        stats[f"{split}/{arm}"] = s
        text.append(
            f"| {split} | {arm} | {s['cases']} | {len(rs)} | {c['pass']} | {c['fail']} | {c['review']} | {c['error']} | {p50} | {p95} |"
        )
    pairs = {}
    for (split, arm), rs in groups.items():
        base = "E" if arm == "F" else "A"
        if arm in "AE" or (split, base) not in groups:
            continue
        refs = {(r["round"], r["task"]): r for r in groups[(split, base)]}
        paired = [(refs.get((r["round"], r["task"])), r) for r in rs]
        good = [(a, b) for a, b in paired if a and "metrics" in a and "metrics" in b]
        comp = {"paired": len(good), "lost": max(len(rs), len(refs)) - len(good)}
        for k in ("duration_ms", "prompt_tokens", "completion_tokens", "model_calls"):
            delta = [
                b["metrics"][k] - a["metrics"][k]
                for a, b in good
                if None not in (a["metrics"][k], b["metrics"][k])
            ]
            if delta:
                rng = random.Random(meta["options"]["seed"])
                samples = sorted(
                    statistics.fmean(rng.choices(delta, k=len(delta)))
                    for _ in range(1000)
                )
                comp[k] = {
                    "n": len(delta),
                    "mean_delta": statistics.fmean(delta),
                    "bootstrap95": [samples[25], samples[974]],
                }
        pairs[f"{split}/{arm}-{base}"] = comp
    text += [
        "",
        "## Diagnostic counts",
        "",
        "Each cell shows true / applicable. A dash means no eligible observations. Exact matches need semantic review in live mode.",
        "",
        "| Suite / arm | Recall | Visible target | Proposed correction | Verbatim | False replacement | Background trigger | Duplicate | Rewrite | Omission |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for label, s in stats.items():
        cells = []
        for key in (
            "recalled",
            "visible_hit",
            "correction_call",
            "verbatim",
            "false_replacement",
            "trigger",
            "duplicate",
            "rewrite",
            "omitted",
        ):
            value = s["metrics"].get(key)
            cells.append(
                f"{value['total']}/{value['n']}" if value and value["n"] else "-"
            )
        text.append("| " + label + " | " + " | ".join(cells) + " |")
    text += ["", "## Exceptions and review", ""]
    text += [
        f"- {r['task']} {r['arm']} R{r['round']} {r['status']} {r.get('reason', '')}"
        for r in rows
        if r["status"] != "pass"
    ] or ["None."]
    (out / "summary.md").write_text("\n".join(text) + "\n", encoding="utf8")
    (out / "summary.json").write_text(
        json.dumps({"groups": stats, "pairs": pairs}, indent=2), encoding="utf8"
    )
