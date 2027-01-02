"""Check a local PR 1 journal against another worker without calling the model."""

import argparse
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import retest
import score
from retest import run


def proposals(obs):
    # Consolidation generates fresh UUIDs. Compare each attempted write's
    # category, content and multiplicity, independent of its generated key.
    return Counter(
        (e["category"], e["text"], e["blocked"])
        for e in obs["events"]
        if e["source"] == "proposal"
    )


def requests(obs):
    return [(q["messages"], q["tools"], q["temperature"]) for q in obs["requests"]]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--binary", type=Path, required=True)
    p.add_argument("--run", type=Path, required=True)
    args = p.parse_args()
    args.binary = args.binary.resolve(strict=True)
    args.live = False
    args.embedding_model = args.dimensions = None
    args.timeout, args.temperature = 240, 0.0
    args.background_model = "fixture-chat"
    cases = retest.cases_in_order()
    rows = score.journal(args.run / "results.jsonl")
    if list(rows) != [(t, "F") for t in cases]:
        raise ValueError("Missing, unexpected or reordered cases")
    budget = run.Budget(used=0, limit=0)
    config = run.load("manifest.json")["defaults"]
    for task, case in cases.items():
        recorded = rows[task, "F"]["observation"]
        # The original replay used the text tool envelope. Preserve each
        # response verbatim, including any malformed first attempt.
        if any(
            q["tools"] or q["response"].get("tool_calls") for q in recorded["requests"]
        ):
            raise ValueError("Expected prompt-mode extraction")
        steps = [q["response"]["content"] for q in recorded["requests"]]
        with patch.object(run, "scripted", return_value=steps):
            actual = run.execute(args, case, config, "E", budget)
        retest.check_observation(actual, case["background"]["simulated_commits"])
        if requests(actual) != requests(recorded):
            raise ValueError(f"Request mismatch for {task}")
        if (
            proposals(actual) != proposals(recorded)
            or actual["dedup_skips"] != recorded["dedup_skips"]
        ):
            raise ValueError(f"Proposal or skip mismatch for {task}")
    print(f"Matched {len(rows)} tasks, {budget['used']} model requests")


if __name__ == "__main__":
    main()
