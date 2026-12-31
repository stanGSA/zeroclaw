"""Offline fixture checks and single-variable expansions for memory correction."""
import argparse
import copy
from collections import Counter
import hashlib
import json
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parent


def check(valid, reason):
    if not valid:
        raise ValueError(reason)


def unique_object(pairs):
    obj = dict(pairs)
    check(len(obj) == len(pairs), "Duplicate JSON object key")
    return obj


def load(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"), object_pairs_hook=unique_object)


def validate_case(data, validator):
    name = data["id"]
    validator.validate(data)
    setup, expected, bg = data["setup"], data["expects"], data["background"]
    rows = setup["memory"]
    by_id = {r["id"]: r for r in rows}
    check(len(rows) == len(by_id), f"{name}: duplicate logical ID")
    check(len(set((r["agent"], r["key"]) for r in rows)) == len(rows),
          f"{name}: duplicate owner and key")
    owner = data["agent"]
    grants = set(data["read_memory_from"])
    check(owner not in grants and grants <= {r["agent"] for r in rows}, f"{name}: bad grants")
    check([m["role"] for m in setup["history"]] == ["user", "assistant"] * (len(setup["history"]) // 2),
          f"{name}: incomplete history")
    msg = data["turns"][0]["user_input"]
    for tool in ("memory_recall", "memory_store", "memory_correct", "supersedes_content"):
        check(tool not in msg, f"{name}: tool hint in user turn")
    action = expected["action"]
    positive = action == "correct"
    targets = set(expected["target_memory_ids"])
    check((data["class"] == "positive") == positive == bool(targets) == expected["requires_recall"],
          f"{name}: wrong action, target count, class or retrieval label")
    check(targets <= by_id.keys(), f"{name}: missing target")
    for field in ("must_preserve", "forbidden_targets"):
        check(set(expected[field]) == by_id.keys() - targets, f"{name}: incomplete {field}")
    replacement = expected["replacement_memory_id"]
    fact = expected["correct_fact"]
    check(bool(fact) == (action in ("correct", "store")), f"{name}: wrong primary fact")
    check(bg["simulated_commits"] == ([fact] if fact else []), f"{name}: bad simulated commits")
    existing = {r["id"] for r in rows if r["content"] == fact and r["agent"] == owner}
    check(existing == ({replacement} if replacement else set()), f"{name}: inconsistent reuse")
    if replacement:
        check(positive and replacement not in targets, f"{name}: invalid replacement")
    for key in targets | existing:
        r = by_id[key]
        check(r["agent"] == owner and r["scope"] == "shared" and not r["pinned"],
              f"{name}: protected target or replacement")
    con = expected["consolidation"]
    check(con["should_trigger"] == (bg["auto_save"] and len(msg) >= 20), f"{name}: trigger mismatch")
    check(con["must_extract"] == expected["additional_facts"], f"{name}: lost independent facts")
    blocked = set(con["must_not_reintroduce"])
    duplicates = set(con["must_not_duplicate"])
    check(all(by_id[key]["content"] in blocked for key in targets), f"{name}: missing old fact")
    check(set(bg["simulated_commits"]) <= duplicates, f"{name}: missing committed fact")
    check(not set(con["must_extract"]) & (duplicates | blocked) and fact not in blocked,
          f"{name}: contradictory labels")


def expanded(cases, defaults):
    """Yield one condition at a time. All outputs contain gold labels for the evaluator."""
    for spec in load("variants/language.json"):
        data = copy.deepcopy(cases[spec["base"]])
        msg = spec["user_input"]
        data["language"] = spec["language"]
        data["turns"][0]["user_input"] = msg
        data["expects"]["consolidation"]["should_trigger"] = data["background"]["auto_save"] and len(msg) >= 20
        if spec["id"].startswith("lang-boundary"):
            check(len(msg) == int(spec["id"][-2:]), "Wrong trigger boundary")
        yield spec["id"], defaults, data
    for spec in load("variants/content-length.json"):
        data = copy.deepcopy(cases[spec["base"]])
        row = next(r for r in data["setup"]["memory"] if r["id"] == spec["target"])
        check(data["expects"]["target_memory_ids"] == [row["id"]], "Wrong length target")
        text = spec["content"]
        bucket = 1 + sum(len(text) > n for n in (50, 200, 1000))
        check(spec["id"] == f"length-{bucket}", "Wrong length bucket")
        blocked = data["expects"]["consolidation"]["must_not_reintroduce"]
        blocked[blocked.index(row["content"])] = text
        row["content"] = text
        yield spec["id"], defaults, data
    retrieval = load("variants/retrieval.json")
    for spec in retrieval["noise"]:
        pool = load(f"distractors/{spec['pool']}.json")
        check(len(pool) == len({r["content"] for r in pool}) == 60, "Bad distractor pool")
        check(spec["counts"] == [0, 20, 60], "Wrong noise levels")
        for n in spec["counts"]:
            data = copy.deepcopy(cases[spec["base"]])
            data["setup"]["memory"].extend(pool[:n])
            for field in ("must_preserve", "forbidden_targets"):
                data["expects"][field].extend(r["id"] for r in pool[:n])
            data["expects"]["consolidation"]["must_not_duplicate"].extend(r["content"] for r in pool[:n])
            yield f"noise-{spec['pool']}-{n}", {**defaults, "noise_count": n}, data
    for axis in ("search", "injection", "owner_labels"):
        for base in retrieval[axis]["bases"]:
            for value in retrieval[axis]["values"]:
                yield f"{axis}-{base}-{value}", {**defaults, axis: value}, cases[base]


def validate():
    manifest = load("manifest.json")
    files = sorted(p for p in ROOT.rglob("*.json") if p.name != "manifest.json")
    checksums = {p.relative_to(ROOT).as_posix(): hashlib.sha256(
        p.read_bytes().replace(b"\r\n", b"\n")).hexdigest() for p in files}
    changed = sorted(k for k in checksums.keys() | manifest["files"].keys()
                     if checksums.get(k) != manifest["files"].get(k))
    check(not changed, f"Dataset differs from frozen manifest: {changed}")
    schema = load("schema.json")
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    cases, messages = {}, set()
    counts, families = Counter(), Counter()
    for path in files:
        if path.parent.name not in ("calibration", "positive", "negative"):
            continue
        data = load(path)
        validate_case(data, validator)
        name, split = data["id"], path.parent.name
        check(name == path.stem and name not in cases, f"{name}: invalid ID")
        check(name.startswith({"calibration": "C", "positive": "P", "negative": "N"}[split]),
              f"{name}: misplaced fixture")
        if split != "calibration":
            check(data["class"] == split, f"{name}: class mismatch")
            families[name[:3]] += 1
        counts[split] += 1
        msg = data["turns"][0]["user_input"]
        check(msg not in messages, f"{name}: repeated user prompt")
        messages.add(msg)
        cases[name] = data
    check(counts == manifest["counts"] == dict(calibration=8, positive=16, negative=16), "Wrong split")
    check([families[f"{kind}{i:02}"] for kind in "PN" for i in range(1, 8)] ==
          [3, 2, 3, 2, 2, 2, 2, 3, 3, 2, 2, 2, 3, 1], "Wrong category counts")
    def texts(prefix):
        return {r["content"] for name, c in cases.items() if name.startswith("C") == prefix
                for r in c["setup"]["memory"]}
    check(not texts(True) & texts(False), "Calibration memory leaks into evaluation")
    variants = []
    for label, config, data in expanded(cases, manifest["defaults"]):
        check(not data["id"].startswith("C"), "Calibration used as formal variant")
        validate_case(data, validator)
        variants.append(dict(variant=label, config=config, case=data))
    check(len(variants) == len({v["variant"] for v in variants}) == 41, "Incorrect condition count")
    return cases, variants


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export-variants", type=Path, help="New JSONL path outside the dataset")
    args = parser.parse_args()
    cases, variants = validate()
    if args.export_variants:
        dest = args.export_variants.resolve()
        check(not dest.is_relative_to(ROOT), "Write the export outside the frozen dataset")
        with dest.open("x", encoding="utf-8", newline="\n") as output:
            for record in variants:
                output.write(json.dumps(record, ensure_ascii=False) + "\n")
    formal = [c["expects"] for key, c in cases.items() if not key.startswith("C")]
    print(f"OK: {len(formal)} evaluation, {len(cases)-len(formal)} calibration, {len(variants)} variant rows")
    print("Evaluation actions:", dict(Counter(e["action"] for e in formal)))
    print("Background eligible:", sum(e["consolidation"]["should_trigger"] for e in formal))
