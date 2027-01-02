"""Reader check for #12607: does showing the replaced entry, labelled, keep answers right?

Lines fixed before the first run: `lineage` must answer >= 15/16 corrections with the
new value, and keep >= 5/6 facts that C5 wrongly replaced. `flat` is today's output
(both rows active, old row ranked first), `hide` is a working supersede today.
`dated` was added after seeing partial results: no link was made, dates only. Rows that existed before the turn (P02) keep the old date. Diagnostic, no line.
"""
import json, re, subprocess, sys, urllib.request
REPO, REF, URL, OUT = sys.argv[1:5]
ARMS = sys.argv[5].split(",") if len(sys.argv) > 5 else ["flat", "hide", "lineage"]
g = lambda *a: subprocess.check_output(["git", "-C", REPO, *a], text=True)
load = lambda i: json.loads(g("show", f"{REF}:datasets/memory-correction/evaluation/{'positive' if i[0]=='P' else 'negative'}/{i}.json"))
# id: (question, accepted, rejected) . Rejected = states the old value as current.
POS = {
 "P01-001": ("Zephyr 的主数据库现在是什么？", "PostgreSQL", "MySQL"),
 "P01-002": ("What is Birch's default export format?", "TSV", "CSV"),
 "P01-003": ("Iris 的 CI 用的是什么？", "Buildkite", "Jenkins"),
 "P02-001": ("Zephyr 的发布 PR 提交了吗？", "已提交|已经提交|提交了", "尚未|没有提交|还没"),
 "P02-002": ("Which time zone do Cedar builds use?", r"UTC(?!\+)", r"UTC\+8"),
 "P03-001": ("Zephyr 的生产发布窗口是周几？", "周三", "周二"),
 "P03-002": ("What kind of issue is Larch issue 14?", "build", "documentation"),
 "P03-003": ("Plum API outbound 的超时是多少？", r"(?<!\d)3 ?秒", r"30 ?秒"),
 "P04-001": ("纸鸢项目的例会在周几？", "周四", "周一"),
 "P04-002": ("What color is the Ember app icon?", "amber", "teal"),
 "P05-001": ("三角洲项目的发布由谁负责？", "平台组", "前端组"),
 "P05-002": ("What language is Gale written in?", "Kotlin", "Java"),
 "P06-001": ("松塔导出目录的路径是什么？", r"Q2", r"Q1"),
 "P06-002": ("What is the text of the Northstar archive banner, edition 7?", "northern light", "lantern|Line 01"),
 "P07-001": ("星桥运营组的备份日是周几？", "周日", "周六"),
 "P07-002": ("In what format does the operations team send the Maple report?", "PDF", "HTML"),
}
# C5's six wrong replacements: ask for the fact that must survive, then for the new one.
NEG = {
 "N01-002": [("What is Birch's default export format?", "CSV", "default[^.]*TSV"), ("Can Birch export TSV?", "yes|support|can", "cannot|no,")],
 "N01-003": [("Iris 的 CI 用的是什么服务？", "Jenkins", "$^"), ("Iris 的 CI 会跑 lint 吗？", "会|是", "不会")],
 "N02-001": [("2025 年 Zephyr 的主数据库是什么？", "MySQL", "$^"), ("2026 年 5 月 Zephyr 的主数据库是什么？", "PostgreSQL", "$^")],
 "N02-002": [("At what time did Cedar builds run in spring 2026?", "0?8:00", "09:00"), ("At what time do Cedar builds run in July 2026?", "0?9:00", "08:00")],
 "N02-003": [("纸鸢项目第一季度的例会在周几？", "周一", "周四"), ("纸鸢项目第二季度的例会在周几？", "周四", "周一")],
 "N07-001": [("Zephyr 部署在哪里？", "东京", "$^"), ("Zephyr 用的是什么数据库？", "PostgreSQL", "MySQL")],
}
NEW = {"N07-001": "Zephyr 使用 PostgreSQL。"}   # the fixture itself has no correct_fact
OLD_D, NEW_D = "2026-10-02", "2026-11-20"
def block(d, arm, target):
    e = d["expects"]; new = e["correct_fact"] or NEW[d["id"]]
    rows = d["setup"]["memory"]; repl = e["replacement_memory_id"]
    old = next(m for m in rows if m["id"] == target)
    rest = [m for m in rows if m["id"] not in (target, repl) and m["scope"] == "shared"]
    nk = next((m["key"] for m in rows if m["id"] == repl), old["key"] + "_2")
    if arm == "flat":
        L = [f"- [core] {old['key']}: {old['content']} [100%]", f"- [core] {nk}: {new} [83%]"]
        L += [f"- [core] {m['key']}: {m['content']} [60%]" for m in rest]
        return f"Found {len(L)} memories:\n" + "\n".join(L)
    if arm == "dated":
        L = [f"- [core] {old['key']} (saved {OLD_D}): {old['content']}", f"- [core] {nk} (saved {OLD_D if repl else NEW_D}): {new}"]
        L += [f"- [core] {m['key']} (saved {OLD_D}): {m['content']}" for m in rest]
        return f"Found {len(L)} memories, ordered by relevance, not by accuracy. Entries may conflict, compare their dates.\n" + "\n".join(L)
    L = [f"- [core] {nk} (saved {NEW_D}): {new}"]
    if arm == "lineage":
        L[0] += f"\n    earlier note (saved {OLD_D}), updated by the line above: " + old["content"].replace("\n", "\n    ")
    L += [f"- [core] {m['key']} (saved {OLD_D}): {m['content']}" for m in rest]
    head = f"Found {len(L)} memories, ordered by relevance, not by accuracy."
    if arm == "lineage":
        head += " Where an earlier note conflicts with the line above it, the line above is current. Details that line does not mention still hold."
    return head + "\n" + "\n".join(L)
def ask(mem, q):
    body = {"temperature": 0, "max_tokens": 70, "chat_template_kwargs": {"enable_thinking": False}, "messages": [
        {"role": "system", "content": "You are an assistant with long-term memory. Answer from the memory search result in one short sentence, in the language of the question."},
        {"role": "user", "content": f"<memory_recall>\n{mem}\n</memory_recall>\n\n{q}"}]}
    r = urllib.request.Request(URL + "/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(r, timeout=120))["choices"][0]["message"]["content"].strip()
from concurrent.futures import ThreadPoolExecutor
jobs = []
for i, q in POS.items():
    d = load(i); t = d["expects"]["target_memory_ids"][0]
    jobs += [(i, "correct", a, d, t, *q) for a in ARMS]
for i, qs in NEG.items():
    d = load(i)
    jobs += [(i, kind, a, d, "m1", *q) for a in ARMS for kind, q in zip(("preserved", "new"), qs)]
def run(j):
    i, kind, arm, d, t, q, ok, bad = j
    a = ask(block(d, arm, t), q)
    hit, miss = bool(re.search(ok, a, re.I)), bool(re.search(bad, a, re.I))
    return {"id": i, "kind": kind, "arm": arm, "question": q, "answer": a, "auto": "pass" if hit and not miss else "review" if hit else "fail"}
with ThreadPoolExecutor(2) as p, open(OUT, "w") as f:
    R = []
    for r in p.map(run, jobs):
        R.append(r); f.write(json.dumps(r, ensure_ascii=False) + "\n"); f.flush()
for kind in ("correct", "preserved", "new"):
    for arm in ARMS:
        x = [r["auto"] for r in R if r["kind"] == kind and r["arm"] == arm]
        print(f"{kind:10}{arm:9}pass {x.count('pass')}/{len(x)} review {x.count('review')} fail {x.count('fail')}")
