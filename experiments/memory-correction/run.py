"""Phase 1 memory experiment. Offline unless both live flags are explicit."""

import argparse
import hashlib
import json
import os
import random
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "datasets" / "memory-correction"
sys.path.insert(0, str(DATA))
from grading import grade, summarize
from validate import load, validate

from gateway import REFERENCE_ARMS, endpoint, scripted, serve


def parse_arms(value):
    # Accept the legacy ABCDEF syntax as well as C,C1,C2,D.
    arms = value.split(",") if "," in value else re.findall(r"C[1-9]|[A-F]", value)
    if (
        not arms
        or len(arms) != len(set(arms))
        or any(
            a not in {"A", "B", "C", "C1", *REFERENCE_ARMS, "D", "E", "F"} for a in arms
        )
        or ("," not in value and "".join(arms) != value)
    ):
        raise argparse.ArgumentTypeError("Invalid or duplicate arms")
    return arms


def order(tasks, arms, rounds, seed):
    # Same per-round shuffling and balanced rotations as zcab Runner.order.
    base = list(arms)
    random.Random(f"{seed}/arms").shuffle(base)
    block = 0
    for rnd in range(1, rounds + 1):
        shuffled = list(tasks)
        random.Random(f"{seed}/{rnd}").shuffle(shuffled)
        for task in shuffled:
            k = block % len(base)
            for position, arm in enumerate(base[k:] + base[:k]):
                yield rnd, task, arm, position
            block += 1


def execute(args, case, config, arm, budget, fault=None, partial=None):
    if args.live and fault:
        raise ValueError("Offline controls only")
    mask = {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"}
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith("ZEROCLAW_") and k.upper() not in mask
    }
    env.update(NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")
    model = args.background_model if arm in ("E", "F") else args.model
    job = {
        "arm": arm,
        "setup": case["setup"],
        "agent": case["agent"],
        "read_memory_from": case["read_memory_from"],
        "user": case["turns"][0]["user_input"],
        "config": config,
        "temperature": args.temperature,
        "model": model,
        "embedding_model": args.embedding_model,
        "dimensions": args.dimensions,
    }
    if arm in ("E", "F"):
        bg = case["background"]
        job["background"] = bg
        # Simulate the fixed commit receipt for E/F, never forward old content as part of the list.
        job["local_filter"] = []
        if arm == "F" and bg["simulated_commits"]:
            targets = case["expects"]["target_memory_ids"]
            job["local_filter"] = bg["simulated_commits"] + [
                r["content"] for r in case["setup"]["memory"] if r["id"] in targets
            ]
    steps = None if args.live else scripted(case, arm, fault)
    with serve(job, steps, budget, args.timeout) as trace:
        if partial is not None:
            partial.update(trace)
        proc = subprocess.run(
            [args.binary],
            input=json.dumps(job).encode(),
            env=env,
            capture_output=True,
            check=False,
            timeout=args.timeout,
        )
    if trace["errors"] and (proc.returncode or not trace["requests"]):
        if partial is not None:
            partial.update(trace)
        raise RuntimeError(str(trace["errors"]))
    if proc.returncode:
        raise RuntimeError(
            proc.stderr.decode(errors="replace")[-1200:].replace(
                job["nonce"], "[local]"
            )
        )
    observed = json.loads(proc.stdout)
    observed.update(trace)
    if arm not in ("E", "F") and not trace["requests"]:
        raise RuntimeError("Agent did not contact the endpoint")
    return observed


def options():
    p = argparse.ArgumentParser(description=__doc__)
    binary = "memory_eval.exe" if os.name == "nt" else "memory_eval"
    p.add_argument(
        "--binary",
        type=Path,
        default=Path(os.getenv("CARGO_TARGET_DIR", ROOT / "target"))
        / "debug/examples"
        / binary,
    )
    p.add_argument("--out", type=Path, required=True)
    p.add_argument(
        "--suite",
        choices=["calibration", "evaluation", "variants", "all"],
        default="calibration",
    )
    p.add_argument("--case", action="append")
    p.add_argument("--arms", type=parse_arms, default="ABCDEF")
    p.add_argument("--rounds", type=int, default=3)
    p.add_argument("--seed", type=int, default=12607)
    p.add_argument("--timeout", type=int, default=120)
    p.add_argument("--temperature", type=float, default=0.0)
    p.add_argument("--live", action="store_true")
    p.add_argument("--resume", action="store_true")
    p.add_argument(
        "--retry-environment",
        action="store_true",
        help="On resume also retry each transport/5xx error once",
    )
    p.add_argument("--max-requests", type=int)
    p.add_argument("--model")
    p.add_argument("--background-model")
    p.add_argument("--embedding-model")
    p.add_argument("--dimensions", type=int)
    a = p.parse_args()
    if a.retry_environment and not (a.resume and a.live):
        p.error("--retry-environment requires --resume --live")
    if min(a.rounds, a.timeout) < 1 or not 0 <= a.temperature <= 2:
        p.error("Invalid execution parameters")
    if not a.binary.is_file():
        p.error(f"Build worker first: {a.binary}")
    a.binary = a.binary.resolve()
    if a.live:
        if not a.model or not a.max_requests or a.max_requests < 1:
            p.error("Live calls require --model and a positive --max-requests")
        endpoint("ZEROCLAW_TEST")
        a.background_model = a.background_model or a.model
    else:
        if any(
            v is not None
            for v in (
                a.model,
                a.background_model,
                a.embedding_model,
                a.max_requests,
                a.dimensions,
            )
        ):
            p.error("Offline runs do not accept live settings")
        a.model = a.background_model = "fixture-chat"
        a.embedding_model, a.dimensions = "fixture-vector", 32
    return a


class Budget(dict):
    """Persist reservations before forwarding, including interrupted tasks."""


def read_journal(path):
    # A process can die partway through the last append. Never discard a
    # newline-terminated record, including a malformed one.
    records = {}
    if path.exists():
        with path.open("rb+") as stream:
            while line := stream.readline():
                if not line.endswith(b"\n"):
                    path.with_suffix(".partial").write_bytes(line)
                    stream.truncate(stream.tell() - len(line))
                    break
                row = json.loads(line)
                row.pop("observation", None)
                records[row["round"], row["task"], row["arm"]] = row
    return records


def pending(previous, retry_environment):
    return previous is None or (
        retry_environment
        and previous.get("error_kind") == "environment"
        and previous["attempt"] == 1
    )


def main():
    args = options()
    cases, variants = validate()
    manifest = load("manifest.json")
    tasks = {}
    for name, case in cases.items():
        split = "calibration" if name.startswith("C") else "evaluation"
        if args.suite in (split, "all"):
            tasks[name] = (split, case, manifest["defaults"])
    if args.suite in ("variants", "all"):
        for v in variants:
            tasks[v["variant"]] = ("variants", v["case"], v["config"])
    if args.case:
        tasks = {name: t for name, t in tasks.items() if name in args.case}
        if len(tasks) != len(set(args.case)):
            raise ValueError("Unknown case for this suite")
    if args.live and any(t[2]["search"] == "hybrid" for t in tasks.values()):
        if not args.embedding_model or not args.dimensions or args.dimensions < 1:
            raise ValueError("Hybrid requires --embedding-model and --dimensions")
        endpoint("ZEROCLAW_TEST_EMBED")
    out = args.out.resolve()
    if out.is_relative_to(DATA):
        raise ValueError("Keep results outside the dataset")
    if not args.resume:
        out.mkdir(parents=True, exist_ok=False)
    budget = Budget(used=0, limit=args.max_requests)
    meta = {
        "options": {
            k: v
            for k, v in vars(args).items()
            if k not in ("resume", "retry_environment")
        },
        "tasks": list(tasks),
        "dataset": manifest["version"],
        "manifest_sha256": hashlib.sha256(
            (DATA / "manifest.json").read_bytes()
        ).hexdigest(),
        "source_sha256": {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in Path(__file__).parent.glob("*.py")
        },
        "baseline": manifest["baseline"],
        "binary_sha256": hashlib.sha256(args.binary.read_bytes()).hexdigest(),
        "budget": budget,
        "planned": len(tasks) * len(args.arms) * args.rounds,
    }

    session = out / "session.json"
    journal = out / "results.jsonl"
    records = {}
    if args.resume:
        saved = json.loads(session.read_text(encoding="utf8"))
        for k, v in json.loads(json.dumps(meta, default=str)).items():
            if k != "budget" and v != saved[k]:
                raise ValueError(f"Resume mismatch: {k}")
        budget["used"] = saved["budget"]["used"]
        records = read_journal(journal)

    def save():
        meta["completed"] = len(records)
        tmp = session.with_suffix(".tmp")
        tmp.write_text(json.dumps(meta, indent=2, default=str), encoding="utf8")
        tmp.replace(session)

    budget.checkpoint = save
    save()
    environment = {k for k, r in records.items() if r.get("environment_fault")}
    try:
        with journal.open("a" if args.resume else "x", encoding="utf8") as f:
            for rnd, task, arm, pos in order(tasks, args.arms, args.rounds, args.seed):
                if args.live and (
                    budget["used"] >= budget["limit"] or len(environment) > 11
                ):
                    break
                key = rnd, task, arm
                if not pending(records.get(key), args.retry_environment):
                    continue
                split, case, config = tasks[task]
                row = {
                    "round": rnd,
                    "task": task,
                    "arm": arm,
                    "position": pos,
                    "split": split,
                    "case_id": case["id"],
                    "config": config,
                    "action": case["expects"]["action"],
                    "attempt": 2 if key in records else 1,
                }
                start = time.monotonic()
                before = budget["used"]
                partial = {}
                try:
                    obs = execute(args, case, config, arm, budget, partial=partial)
                    row["observation"] = obs
                    row.update(grade(case, arm, obs, config, args.live))
                    if obs.get("worker_error") or obs["errors"]:
                        row.update(
                            status="error",
                            error_kind=obs.get("error_kind", "execution"),
                            reason=str(obs["errors"] or obs["worker_error"]),
                        )
                        if "flow_structure" in row.get("metrics", {}):
                            row["metrics"]["flow_structure"] = False
                except Exception as err:
                    # This is the job boundary. Retain failed traces and never
                    # turn a grading or inference error into a transport retry.
                    kind = partial.get("error_kind", "execution")
                    if isinstance(err, subprocess.TimeoutExpired):
                        kind = "timeout"
                    row.setdefault("observation", partial)
                    row.update(status="error", reason=str(err), error_kind=kind)
                if row.get("error_kind") == "environment":
                    environment.add(key)
                row["environment_fault"] = key in environment
                row["requests_used"] = budget["used"] - before
                row["secs"] = round(time.monotonic() - start, 4)
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
                f.flush()
                row.pop("observation", None)
                records[key] = row
                save()
                if row["status"] == "error" or len(records) % 25 == 0:
                    print(
                        len(records),
                        "/",
                        meta["planned"],
                        "requests",
                        budget["used"],
                        "environment",
                        len(environment),
                        flush=True,
                    )
    finally:
        rows = list(records.values())
        meta["environment_faults"] = len(environment)
        meta["invalid"] = len(environment) > 11
        save()
        summarize(rows, meta, out)
    if len(rows) != meta["planned"] or any(r["status"] == "error" for r in rows):
        raise SystemExit(2)
    if not args.live and any(r["status"] == "fail" for r in rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
