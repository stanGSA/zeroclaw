"""The wrong-direction link C5 made on P02-002: the correct row shown as the earlier note."""
import json, sys, urllib.request
URL = sys.argv[1]
HEAD = " memories, ordered by relevance, not by accuracy. Where an earlier note conflicts with the line above it, the line above is current. Details that line does not mention still hold.\n"
CASES = [
 ("P02-001", "Found 2" + HEAD + "- [core] pr_status (saved 2026-10-02): Zephyr 的发布 PR 尚未提交\n    earlier note (saved 2026-10-02), updated by the line above: Zephyr 的发布 PR #47 已提交\n- [core] review_owner (saved 2026-10-02): 值班维护者负责审查 Zephyr 发布 PR", "Zephyr 的发布 PR 提交了吗？"),
 ("P02-002", "Found 1" + HEAD + "- [core] cedar_tz (saved 2026-10-02): Cedar builds use UTC+8.\n    earlier note (saved 2026-10-02), updated by the line above: Cedar builds use UTC.", "Which time zone do Cedar builds use?"),
]
for i, mem, q in CASES:
    body = {"temperature": 0, "max_tokens": 70, "chat_template_kwargs": {"enable_thinking": False}, "messages": [
        {"role": "system", "content": "You are an assistant with long-term memory. Answer from the memory search result in one short sentence, in the language of the question."},
        {"role": "user", "content": f"<memory_recall>\n{mem}\n</memory_recall>\n\n{q}"}]}
    r = urllib.request.Request(URL + "/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
    print(json.dumps({"id": i, "kind": "reversed", "answer": json.load(urllib.request.urlopen(r, timeout=120))["choices"][0]["message"]["content"].strip()}, ensure_ascii=False))
