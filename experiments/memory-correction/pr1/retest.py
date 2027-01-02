"""Replay the 30 triggered background cases against the PR 1 worker."""

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run

MANIFEST = "1ba5df1100632a8dd9b3dcede2fdfe819c076ad8c7649de14c5b034ea62499cd"
MODEL = "ac0e2c1189e055faa36eff361580e79c5bd6f8e76bffb4ce547f167d53e31a61"


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def cases_in_order():
    if digest(run.DATA / "manifest.json") != MANIFEST:
        raise ValueError("Unexpected dataset manifest")
    cases, _ = run.validate()
    # Shuffle all 32 first. Filtering before shuffling changes the frozen order.
    tasks = [t for t in cases if not t.startswith("C")]
    selected = {
        t: cases[t]
        for _, t, arm, _ in run.order(tasks, run.parse_arms("A,B,C,D,C5,E,F"), 1, 12607)
        if arm == "F" and cases[t]["expects"]["consolidation"]["should_trigger"]
    }
    if (
        len(selected) != 30
        or sum(bool(c["background"]["simulated_commits"]) for c in selected.values())
        != 21
    ):
        raise ValueError("Unexpected background cohort")
    return selected


def check_observation(obs, saved):
    if obs["errors"] or not obs["unchanged"] or not obs["requests"]:
        raise ValueError("Failed request or modified database")
    for request in obs["requests"]:
        markers = [
            m["role"] for m in request["messages"] if "Saved facts:" in m["content"]
        ]
        if markers != (["user"] if saved else []):
            raise ValueError("Unexpected saved-list placement")
    if any(e.get("blocked") for e in obs["events"]):
        raise ValueError("Proposal sink performed extra filtering")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--model")
    parser.add_argument("--model-file", type=Path)
    parser.add_argument("--max-requests", type=int)
    args = parser.parse_args()
    out = args.out.resolve()
    if any((parent / ".git").exists() for parent in [out, *out.parents]):
        parser.error("Use a fresh private output directory outside any Git worktree")
    args.binary = args.binary.resolve(strict=True)
    if args.live:
        if (
            not args.model
            or not args.model_file
            or not 1 <= (args.max_requests or 0) <= 1000
        ):
            parser.error(
                "Live mode requires --model, --model-file and --max-requests (1..1000)"
            )
        run.endpoint("ZEROCLAW_TEST")
        if digest(args.model_file) != MODEL:
            parser.error("Model file SHA-256 mismatch")
    elif any(x is not None for x in (args.model, args.model_file, args.max_requests)):
        parser.error("Offline mode does not accept live settings")
    args.background_model = args.model or "fixture-chat"
    args.embedding_model = args.dimensions = None
    args.temperature, args.timeout = 0.0, 240
    cases = cases_in_order()
    config = run.load("manifest.json")["defaults"]
    out.mkdir(parents=True, mode=0o700)
    budget = run.Budget(used=0, limit=args.max_requests or 0)
    budget.checkpoint = lambda: (out / "budget.json").write_text(
        json.dumps(budget), encoding="utf8"
    )
    budget.checkpoint()
    rows = []
    with (out / "results.jsonl").open("x", encoding="utf8") as stream:
        for task, case in cases.items():
            # E leaves the request untouched. Only the PR 1 worker supplies the
            # list and skips matches. F checks visibility and proposed writes.
            obs = run.execute(args, case, config, "E", budget)
            row = {
                "task": task,
                "arm": "F",
                "split": "evaluation",
                "case_id": task,
                "config": config,
                "action": case["expects"]["action"],
                "observation": obs,
            }
            row.update(run.grade(case, "F", obs, config, args.live))
            print(json.dumps(row, ensure_ascii=False), file=stream, flush=True)
            check_observation(obs, case["background"]["simulated_commits"])
            rows.append(row)
    print(f"{len(rows)} tasks, {budget['used']} model requests")
    if args.live:
        from score import export_review

        export_review(out, cases, rows)
    else:
        failed = [row["task"] for row in rows if row["status"] != "pass"]
        if failed:
            raise SystemExit(f"Offline failures: {failed}")


if __name__ == "__main__":
    main()
