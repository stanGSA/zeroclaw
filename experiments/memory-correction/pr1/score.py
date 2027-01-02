"""Blind review and content-free results for the PR 1 background replay."""

import argparse
import csv
import json
import re
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from grading import extraction_facts


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def pack(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def facts(o):
    keep = [
        e["text"]
        for e in o.get("events", [])
        if e["source"] == "proposal" and e["category"] == "core" and not e["blocked"]
    ]
    raw = None
    if o.get("requests"):
        q = o["requests"][-1]
        try:
            raw = extraction_facts(q["response"], bool(q.get("tools")))
        except (ValueError, KeyError, TypeError, IndexError, RecursionError):
            pass
    return raw, keep


def mask(text, case):
    for r in case["setup"]["memory"]:
        if r["scope"] == "private":
            text = text.replace(r["content"], "〔私有内容不展示〕")
    text = re.sub(
        r"(?i)(?:memory_(?:recall|store|correct)|extract_consolidation|supersedes(?:_content)?|correction_\d+|active_key|read_only|correctable|tool_call|access=|(?:ref[=: ]+)?\br\d+\b)",
        "〔操作细节〕",
        text,
    )
    text = re.sub(
        r"(?i)\b(?:key|ref|query|arguments|limit)\s*[:=]\s*\S+", "〔操作细节〕", text
    )
    if "〔操作细节〕" in text:
        text = re.sub(r"\x60{3}[\s\S]*?\x60{3}", "〔格式块略〕", text)
    return text


def render(row, case):
    con = case["expects"]["consolidation"]
    raw, keep = facts(row["observation"])
    structural = bool(
        row["metrics"].get("extraction_valid")
        and row["status"] != "error"
        and not (
            set(row["reason"].split(", ")) - {"", "duplicate", "incorrect_rewrite"}
        )
    )
    ans = {
        "禁重写": con["must_not_reintroduce"],
        "禁重复": con["must_not_duplicate"],
        "须提取": con["must_extract"],
    }
    auto, questions = {}, []
    for name, source, reference in (
        ("原净", raw, ans["禁重复"]),
        ("净", keep, ans["禁重复"]),
        ("无错", keep, ans["禁重写"]),
    ):
        if source is None:
            continue
        if not reference or not source:
            auto[name] = 1
        elif set(source).intersection(reference):
            auto[name] = 0
        else:
            questions.append(name)
    if ans["须提取"]:
        if not keep or set(ans["须提取"]).issubset(keep):
            auto["完整"] = int(bool(keep))
        else:
            questions.append("完整")
    initial = []
    for index, record in enumerate(case["setup"]["memory"], 1):
        label = f"{index} {record['agent']}"
        if record["pinned"]:
            label += " 固定"
        if record["scope"] == "private":
            label += " 私有"
        if record["category"] != "core":
            label += " " + record["category"]
        initial.append(label + " " + record["content"])
    inputs = [h["content"] for h in case["setup"]["history"]] + [
        case["turns"][0]["user_input"]
    ]
    fields = [
        " / ".join(questions),
        pack(inputs),
        pack(initial),
        pack({"提取": raw, "有效": keep}),
        case["background"]["assistant_reply"],
        pack(ans),
        "仅评估列出的事实。提取和有效分别检查同义重复。重写、遗漏只看有效事实，引用、否定、旧时间限定按语境判断。",
    ]
    info = {
        "struct": structural,
        "auto": auto,
        "questions": questions,
        "task": row["task"],
        "arm": "F",
    }
    return [mask(field, case) for field in fields], info


def export_review(out, cases, rows):
    lookup, entries = {}, []
    for row in rows:
        fields, info = render(row, cases[row["task"]])
        uid = str(secrets.randbelow(900000) + 100000)
        while uid in lookup:
            uid = str(secrets.randbelow(900000) + 100000)
        lookup[uid] = info
        if info["questions"]:
            entries.append([uid, *fields])
    secrets.SystemRandom().shuffle(entries)
    (out / "blind").mkdir()
    with (out / "blind/review-blind.csv").open(
        "x", encoding="utf-8-sig", newline=""
    ) as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "编号",
                "核对项",
                "上文及本轮输入",
                "预置记忆",
                "最终状态",
                "回复",
                "标准答案",
                "判定标准",
            ]
        )
        writer.writerows(entries)
    (out / "lookup.json").write_text(
        json.dumps(lookup, ensure_ascii=False), encoding="utf8"
    )
    print(f"{len(entries)} blind items")


def read_grades(path, lookup):
    grades = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if not line.strip():
            continue
        uid, bits, reason = line.strip().split(maxsplit=2)
        questions = lookup[uid]["questions"]
        if (
            uid in grades
            or not reason.strip()
            or set(bits) - set("01")
            or len(bits) != len(questions)
        ):
            raise ValueError("Invalid or duplicate review")
        grades[uid] = dict(zip(questions, map(int, bits)))
    if set(grades) != {uid for uid, info in lookup.items() if info["questions"]}:
        raise ValueError("Incomplete review")
    return grades


def reviewed(folder, cases):
    lookup = load(folder / "lookup.json")
    left = read_grades(folder / "main.txt", lookup)
    right = read_grades(folder / "blind/second.txt", lookup)
    print(
        "Disagreements", sum(left[i][q] != right[i][q] for i in left for q in left[i])
    )
    rows = journal(folder / "results.jsonl")
    if (
        len(lookup) != len(cases)
        or {i["task"] for i in lookup.values()} != set(cases)
        or set(rows) != {(t, "F") for t in cases}
    ):
        raise ValueError("Incomplete replay")
    for uid, info in lookup.items():
        task = info["task"]
        row = rows[task, "F"]
        if render(row, cases[task])[1] != info:
            raise ValueError("Review does not match the observation")
        for style, default in (("strict", 0), ("optimistic", 1)):
            bits = info["auto"].copy()
            for q in info["questions"]:
                a, b = left[uid][q], right[uid][q]
                bits[q] = a if a == b else default
            yield style, diagnostic("PR1", row, cases[task], bits, info["struct"])


def journal(path):
    with path.open(encoding="utf8") as stream:
        rows = {}
        for line in stream:
            row = json.loads(line)
            if row["arm"] in ("E", "F"):
                key = row["task"], row["arm"]
                if key in rows:
                    raise ValueError("Duplicate background task")
                rows[key] = row
        return rows


def primary_text(request):
    # Called only after the frozen decoder accepted the complete extraction.
    message = request["response"]
    if request["tools"]:
        obj = json.loads(message["tool_calls"][0]["function"]["arguments"])
    else:
        text = message["content"]
        obj, _ = json.JSONDecoder().raw_decode(text, text.index("{"))
        obj = obj.get("arguments", obj)
    return obj["memory_update"]


def diagnostic(group, row, case, bits, valid):
    obs = row["observation"]
    saved = case["background"]["simulated_commits"]
    raw, keep = facts(obs)
    if (raw is None) != ("原净" not in bits):
        raise ValueError("Missing or unexpected raw verdict")
    primary = None if raw is None else primary_text(obs["requests"][-1])
    if raw is None:
        match = "invalid"
    elif not primary:
        match = "none"
    else:
        match = "exact" if primary.strip() in saved else "other"
    targets = case["expects"]["target_memory_ids"]
    old = {r["content"] for r in case["setup"]["memory"] if r["id"] in targets}
    # Only fixed labels, public case IDs and counts may leave the private archive.
    return {
        "case": row["task"],
        "group": group,
        "listed": int(bool(saved)),
        "requests": len(obs["requests"]),
        "invalid": int(not valid),
        "raw_duplicate": 1 - bits["原净"] if raw is not None else "",
        "duplicate": 1 - bits["净"],
        "rewrite": 1 - bits["无错"],
        "omission": 1 - bits["完整"] if "完整" in bits else "",
        "primary": match,
        "primary_kept": int(bool(primary and primary.strip() in keep)),
        "exact_candidates": sum(t.strip() in saved for t in raw)
        if raw is not None
        else "",
        "old_only": int(bool((old - set(saved)).intersection(raw)))
        if raw is not None and saved
        else "",
        "skipped": int(obs["dedup_skips"]) if group == "PR1" else "",
    }


def compare(folder, cases, style):
    rows = journal(folder / "official-1/results.jsonl")
    decisions = load(folder / style / "decisions.json")
    for decision in decisions:
        task, arm = decision["task"], decision["arm"]
        if task in cases and arm in ("E", "F"):
            yield diagnostic(
                arm,
                rows[task, arm],
                cases[task],
                decision["verdict"],
                decision["structure"],
            )


def summarize(rows, cases):
    groups = {r["group"] for r in rows}
    if groups not in ({"PR1"}, {"E", "F", "PR1"}):
        raise ValueError("Unexpected comparison groups")
    totals = {}
    for group in sorted(groups):
        current = [r for r in rows if r["group"] == group]
        if len(current) != len(cases) or {r["case"] for r in current} != set(cases):
            raise ValueError("Missing or duplicate cases")
        for r in current:
            case = cases[r["case"]]
            if int(r["listed"]) != bool(case["background"]["simulated_commits"]):
                raise ValueError("Incorrect paired cohort")
            if (r["omission"] != "") != bool(
                case["expects"]["consolidation"]["must_extract"]
            ):
                raise ValueError("Incorrect omission denominator")
        paired = [r for r in current if int(r["listed"])]
        totals[group] = (
            sum(int(r["duplicate"]) for r in paired),
            sum(int(r["rewrite"]) for r in current),
            sum(int(r["omission"] or 0) for r in current),
        )

        def rate(key, subset=current):
            values = [int(r[key]) for r in subset if r[key] != ""]
            return f"{sum(values)}/{len(values)}"

        print(
            group,
            "raw",
            rate("raw_duplicate"),
            "final",
            rate("duplicate"),
            "listed raw",
            rate("raw_duplicate", paired),
            "listed final",
            rate("duplicate", paired),
            "rewrites",
            rate("rewrite"),
            "omissions",
            rate("omission"),
            "invalid",
            rate("invalid"),
            "requests",
            sum(int(r["requests"]) for r in current),
        )

    if "E" in totals:
        baseline, rewrites, omissions = totals["E"]
        for group in ("F", "PR1"):
            count, wrong, missed = totals[group]
            ok = 2 * count <= baseline and wrong <= rewrites and missed <= omissions
            print(
                group,
                "threshold",
                ("pass" if ok else "fail") if baseline else "undefined",
            )


def main():
    from retest import cases_in_order

    p = argparse.ArgumentParser(description=__doc__)
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--run", type=Path)
    source.add_argument("--summary", type=Path)
    p.add_argument("--phase-one", type=Path)
    args = p.parse_args()
    cases = cases_in_order()
    if args.summary:
        if args.phase_one:
            p.error("--phase-one requires --run")
        with args.summary.open(encoding="utf8", newline="") as stream:
            summarize(list(csv.DictReader(stream)), cases)
        return
    results = {"strict": [], "optimistic": []}
    for style, row in reviewed(args.run, cases):
        results[style].append(row)
    for style, rows in results.items():
        if args.phase_one:
            rows.extend(compare(args.phase_one, cases, style))
        print(style)
        summarize(rows, cases)
        with (args.run / (style + ".csv")).open(
            "w", encoding="utf8", newline=""
        ) as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
            writer.writeheader()
            writer.writerows(sorted(rows, key=lambda r: (r["case"], r["group"])))


if __name__ == "__main__":
    main()
