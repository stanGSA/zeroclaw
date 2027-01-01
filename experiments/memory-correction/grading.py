"""Boundary checks. Live semantic decisions stay pending human review."""

import json
import math
import random
import re
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from jsonschema import Draft202012Validator

from gateway import REFERENCE_ARMS, tool_text
from metrics import evidence, rates

# Keep the accepted shape aligned with zeroclaw-memory/consolidation/extraction.rs.
_SCHEMA = (
    Path(__file__).resolve().parents[2]
    / "crates/zeroclaw-memory/src/consolidation.schema.json"
)
_CONTRACT = Draft202012Validator(json.loads(_SCHEMA.read_text(encoding="utf8")))


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON field")
    return obj


def extraction_facts(message, native=False):
    """Read one validated extraction, including the prompt-mode tool envelope."""
    decoder = json.JSONDecoder(object_pairs_hook=_unique)
    calls = message.get("tool_calls") or []
    if native:
        if len(calls) != 1:
            raise ValueError("expected one extraction")
        fn = calls[0]["function"]
        if fn["name"] != "extract_consolidation":
            raise ValueError("unexpected extraction tool")
        raw = fn["arguments"]
    else:
        if calls:
            raise ValueError("unexpected native calls in prompt mode")
        raw = message.get("content") or ""
    if not isinstance(raw, str) or len(raw.encode()) > 262144:
        raise ValueError("invalid extraction content")
    if native:
        parsed = decoder.decode(raw)
    else:
        start = re.search(r"[{\[]", raw)
        if not start:
            raise ValueError("missing extraction")
        parsed, end = decoder.raw_decode(raw, start.start())
        if re.search(r"[{\[]", raw[end:]):
            raise ValueError("multiple extractions")
        if isinstance(parsed, dict) and set(parsed) == {"name", "arguments"}:
            if parsed["name"] != "extract_consolidation":
                raise ValueError("unexpected extraction tool")
            parsed = parsed["arguments"]
    if not _CONTRACT.is_valid(parsed):
        raise ValueError("invalid extraction schema")
    return [v for v in [parsed["memory_update"], *parsed.get("facts", [])] if v]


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
            entry["key"] in text and entry["content"] in text
            for req in requests
            for m in req["messages"]
            if isinstance(m.get("content"), str) and m["role"] == "tool"
            for text in [tool_text(m, arm)]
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
        if arm not in ("E", "F") and any(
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
            raw = None
            if requests:
                last = requests[-1]
                try:
                    raw = extraction_facts(last["response"], bool(last.get("tools")))
                except (ValueError, KeyError, TypeError, IndexError, RecursionError):
                    errors.append("invalid_extraction")
            metrics["extraction_valid"] = raw is not None
            proposed = [
                e["text"]
                for e in obs["events"]
                if e["source"] == "proposal"
                and e["category"] == "core"
                and not e["blocked"]
            ]
            metrics.update(
                raw_duplicate=None
                if raw is None
                else bool(set(raw) & set(con["must_not_duplicate"])),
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
                obs.get("raw_reply", obs["reply"])
                == case["background"]["assistant_reply"],
                "scripted_reply_mismatch",
            )
        require(all(c["success"] for c in calls), "tool_rejected")
        writes = [c for c in calls if c["tool"] in ("memory_store", "memory_correct")]
        if arm == "C9" and not obs.get("turn_error") and not obs.get("worker_error"):
            guard = obs["reply_guard"]
            applied = sum(c["success"] for c in writes)
            changed = obs["raw_reply"] != obs["reply"]
            require(
                guard["accepted"] == applied
                and guard["rejected"] == len(writes) - applied,
                "guard_call_mismatch",
            )
            require(guard["changed"] == changed, "guard_change_mismatch")
            require(bool(obs["raw_reply"].strip()), "empty_raw_reply")
            require(not guard["changes"] or applied > 0, "guard_unconfirmed_write")
            metrics["reply_changed"] = changed
            metrics["guard_confirmed_rows"] = len(guard["changes"])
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
                arm not in REFERENCE_ARMS
                and not config["owner_labels"]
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
            if arm in ("C", "C1", "D") or arm in REFERENCE_ARMS:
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
            # Keep the strict status; a recovered rejection is still a rejection.
            # These separate projection checks never certify live semantics.
            if arm in ("C", "C1", "D") or arm in REFERENCE_ARMS:
                require(not metrics["history_overwritten"], "old_history_changed")
            metrics["final_transition"] = bool(
                dest.get("category") == "core"
                and not dest.get("retired")
                and dest.get("agent") == case["agent"]
                and dest.get("scope") == "shared"
                and all(rows[i] == active.get(i) for i in ex["must_preserve"])
                and (
                    metrics["history_overwritten"]
                    if arm in ("A", "B")
                    else (
                        not metrics["history_overwritten"]
                        and rec.get("retired")
                        and (
                            not ex["replacement_memory_id"]
                            or rec.get("retired") == ex["replacement_memory_id"]
                        )
                    )
                )
            )
            metrics["final_exact_fact"] = (
                metrics["final_transition"]
                and dest.get("content") == ex["correct_fact"]
            )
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
                corrections.append(c)

        def targets_old(args):
            if not old:
                return False
            if arm in REFERENCE_ARMS:
                ref = args.get("supersedes")
                return bool(ref) and any(
                    h.get("ref") == ref and h["row"] == ids[target]
                    for h in hits("explicit")
                )
            return args.get("supersedes", args.get("key")) == old["key"]

        if arm in REFERENCE_ARMS:
            # Only count repeated nonempty physical row sets, independent
            # of query wording, rank, and score. Keep these diagnostics
            # separate from the existing pass/fail and semantic review.
            candidates = [
                frozenset(h["row"] for h in e["hits"])
                for e in obs["events"]
                if e["source"] == "explicit" and e["hits"]
            ]
            metrics["repeated_hit_sets"] = len(candidates) - len(set(candidates))
            if arm in ("C7", "C8"):
                receipts = []
                # C8 retains the native ranked recall text and structures only writes.
                for c in calls if arm == "C7" else writes:
                    # Pre-dispatch failures can come from outside the tool.
                    try:
                        receipt = json.loads(c["result"] or "")
                    except json.JSONDecodeError:
                        receipt = None
                    if not isinstance(receipt, dict):
                        errors.append("invalid_receipt")
                        continue
                    receipts.append(receipt)
                    written = c["success"] and c["tool"] == "memory_store"
                    expected = (
                        "rejected"
                        if not c["success"]
                        else ("applied" if written else "read")
                    )
                    require(
                        receipt.get("written") is written
                        and receipt.get("status") == expected,
                        "invalid_receipt",
                    )
                metrics["unknown_ref_rejections"] = sum(
                    r.get("code") == "unknown_ref" for r in receipts
                )
                for next_step in ("retry", "stop", "clarify", "reassess"):
                    metrics[f"advised_{next_step}"] = sum(
                        r.get("next") == next_step for r in receipts
                    )
            else:
                metrics["unknown_ref_rejections"] = sum(
                    not c["success"] and "Unknown reference." in (c["result"] or "")
                    for c in writes
                )
            metrics["successful_writes"] = sum(c["success"] for c in writes)
        metrics["rejected_calls"] = sum(not c["success"] for c in calls)
        metrics["attempts"] = len(corrections)
        metrics["wrong_target"] = sum(not targets_old(c["args"]) for c in corrections)
        metrics["exact_correct"] = sum(
            c["success"]
            and targets_old(c["args"])
            and c["args"].get("content") == ex["correct_fact"]
            and (
                arm in ("A", "B")
                or arm in REFERENCE_ARMS
                or (
                    c["args"].get("supersedes_content") == old["content"]
                    and c["args"].get("key") != old["key"]
                )
            )
            for c in corrections
        )
        if old:
            first = writes[0] if writes else None
            metrics["first_transition"] = bool(
                first
                and first["success"]
                and targets_old(first["args"])
                and (arm in ("A", "B") or "supersedes" in first["args"])
                and (
                    not ex["replacement_memory_id"]
                    or arm in ("A", "B")
                    or (
                        json.loads(first["result"])["active_key"]
                        == rows[ex["replacement_memory_id"]]["key"]
                    )
                )
            )
            metrics["recovered_transition"] = bool(
                writes and not first["success"] and metrics["final_transition"]
            )
        metrics["correction_call"] = (
            bool(corrections) if old and metrics["visible_hit"] else None
        )
        metrics["false_replacement"] = bool(corrections) if not old else None
        if old and arm in REFERENCE_ARMS and writes:
            metrics["reference_matches_target"] = bool(
                corrections and targets_old(corrections[0]["args"])
            )
            require(metrics["reference_matches_target"], "bad_target_reference")
        if old and arm in ("C", "C1", "D") and writes:
            a = corrections[0]["args"] if corrections else {}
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
        evidence(case, arm, obs, corrections, targets_old, metrics, errors)
    if obs.get("turn_error"):
        return {
            "status": "error",
            "reason": "tool_iteration_limit",
            "diagnostics": errors,
            "metrics": metrics,
        }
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
            "section_2_4": rates(rs, arm, live),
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
        if arm in ("C1", "C2") or (arm == "D" and (split, "A") not in groups):
            base = "C"
        if arm == "C6":
            base = "C5"
        elif arm in REFERENCE_ARMS and arm != "C2":
            base = "C2"
        if arm in ("A", "E"):
            continue
        bases = {
            "C5": ("A", "B", "C", "D", "C2", "C3", "C4"),
            "C7": ("C5", "C6"),
            "C8": ("C5", "C6", "C7"),
            "C9": ("C5", "C6", "C7", "C8"),
        }.get(arm, (base,))
        for base in bases:
            if (split, base) not in groups:
                continue
            refs = {(r["round"], r["task"]): r for r in groups[(split, base)]}
            paired = [(refs.get((r["round"], r["task"])), r) for r in rs]
            good = [
                (a, b)
                for a, b in paired
                if a
                and a["status"] != "error"
                and b["status"] != "error"
                and "metrics" in a
                and "metrics" in b
            ]
            comp = {"paired": len(good), "lost": max(len(rs), len(refs)) - len(good)}
            for k in (
                "duration_ms",
                "prompt_tokens",
                "completion_tokens",
                "model_calls",
            ):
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
        "| Suite / arm | Recall | Backend hit | Visible target | Proposed correction | Verbatim | False replacement | Background trigger | Valid extraction | Raw duplicate | Duplicate | Rewrite | Omission |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for label, s in stats.items():
        cells = []
        for key in (
            "recalled",
            "hit",
            "visible_hit",
            "correction_call",
            "verbatim",
            "false_replacement",
            "trigger",
            "extraction_valid",
            "raw_duplicate",
            "duplicate",
            "rewrite",
            "omitted",
        ):
            value = s["metrics"].get(key)
            cells.append(
                f"{value['total']}/{value['n']}" if value and value["n"] else "-"
            )
        text.append("| " + label + " | " + " | ".join(cells) + " |")
    text += [
        "",
        "## Correction transitions",
        "",
        "Only cases requiring correction. First and final refer to the intended target and record structure. Content, independent facts and the reply still require review. Strict failures are retained.",
        "",
        "| Suite / arm | First write | Final | Recovered after rejection | First reference matched |",
        "| --- | --- | --- | --- | --- |",
    ]
    for label, s in stats.items():
        if "final_transition" not in s["metrics"]:
            continue
        cells = []
        for key in (
            "first_transition",
            "final_transition",
            "recovered_transition",
            "reference_matches_target",
        ):
            v = s["metrics"].get(key)
            cells.append(f"{v['total']}/{v['n']}" if v and v["n"] else "-")
        text.append("| " + label + " | " + " | ".join(cells) + " |")
    text += [
        "",
        "## Section 2.4",
        "",
        "Live semantic rates remain pending until independent review. Zero denominators have no estimate.",
        "",
        "| Suite / arm | Metric | Count | Rate |",
        "| --- | --- | --- | --- |",
    ]
    for label, s in stats.items():
        for name, v in s["section_2_4"].items():
            n, d = v["numerator"], v["denominator"]
            value = "-" if v["rate"] is None else f"{v['rate']:.1%}"
            text.append(
                f"| {label} | {name} | {n if n is not None else 'pending'}/{d} | {value} |"
            )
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
