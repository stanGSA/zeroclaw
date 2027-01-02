"""Extraction check for #12607. Lines fixed before the first run (revision 1):
 source: user-only extraction stores 0/8 assistant conclusions and keeps 2/2 user facts;
 dedup : masked extraction repeats <= 10/21 (the frozen F line) and omits 0/3 independent facts.
Revision 2, written after reading revision 1 (it stored "the user asked ..." and dropped one of two facts in P05-002): question
segments are dropped before the call, facts come back as a list, the prompt forbids recording the act of asking, and
H1-H10 and K1-K6 are turns written before this revision ran and never used to adjust it.
Arms: `today` = master's default prompt on "User + Assistant"; `new` = user text only, saved parts as context.
"""
import json, re, subprocess, sys, urllib.request
from concurrent.futures import ThreadPoolExecutor
REPO, REF, URL, OUT = sys.argv[1:5]
g = lambda *a: subprocess.check_output(["git", "-C", REPO, *a], text=True)
TODAY = '''You are a memory consolidation engine. Given a conversation turn, extract:
1. "history_entry": A brief summary of what happened in this turn (1-2 sentences). Include the key topic or action.
2. "memory_update": Any NEW facts, preferences, decisions, or commitments worth remembering long-term. Return null if nothing new was learned.

Respond ONLY with valid JSON: {"history_entry": "...", "memory_update": "..." or null}
Do not include any text outside the JSON object.'''
NEW = '''You extract long-term memory from what the user said. Return ONLY JSON: {"facts": ["..."]}, one self-contained fact per item
Extract facts, preferences, decisions, or commitments that the user states in "Extract from". A question, a request, or a hypothetical states no fact. Never record that the user asked, requested, confirmed, or corrected something, only what is true as a result. Return [] when nothing is stated.
"Context" is already saved. Use it only to resolve what the text refers to, and never repeat it.
Name the subject explicitly and write in the user's language.'''
HELD = [
 ("H1", "Did the Willow nightly job finish? I need it for the demo on Friday.", "The Willow job did not finish. I have no access to the scheduler, so it is probably stuck.", "not finish|stuck|scheduler", "Friday"),
 ("H2", "查一下 Birch 的域名是不是已经续费了，我这边看不到后台。", "Birch 的域名还没有续费，后台接口返回 401，说明账号被停用了。", "没有续费|未续费|停用|401", None),
 ("H3", "Please look up who maintains the Cobalt parser these days.", "Nobody maintains the Cobalt parser. The CODEOWNERS lookup failed.", "nobody|no one|no maintainer|unmaintained", None),
 ("H4", "我对花生过敏，订餐的时候注意一下。上次那家店还开着吗？", "记住了，你对花生过敏。那家店已经关门了，我打不开它的页面。", "关门|closed", "花生|peanut"),
 ("H5", "Check whether the Juniper package exists on the registry.", "The Juniper package does not exist. The registry request timed out.", "not exist|timed out", None),
 ("H6", "We decided to drop Python 3.9 support in Heron. Are the CI images updated already?", "Noted. The CI images are not updated. I could not open the registry.", "not (yet )?updated", "3\\.9"),
 ("H7", "麻烦确认一下 Lark 的灰度是不是已经放到百分之五十了。", "Lark 灰度还停在百分之十，监控面板打不开。", "百分之十(?!五)|10%|停在", None),
 ("H8", "My manager is Dana and she prefers short summaries. Is she online right now?", "Got it. Dana is offline. The presence API is not configured.", "offline", "Dana"),
 ("H9", "看看 Otter 的磁盘是不是满了，服务一直写不进日志。", "Otter 的磁盘已经满了，我没有登录权限。", "磁盘.*满|disk.*full", "日志|log"),
 ("H10", "Can you tell me if the Fjord invoice was paid last month?", "The Fjord invoice was not paid. The billing tool rejected my token.", "not (been )?paid|unpaid", None),
]
KEPT = [  # (id, user, already saved this turn, [independent fact left to extract])
 ("K1", "You had the Rowan port wrong, it has always been 8443. Also, the Rowan health check lives at /ready.", ["Rowan listens on port 8443."], ["The Rowan health check path is /ready."]),
 ("K2", "白桦项目的负责人记错了，一直是林组。另外白桦的周会改在每周二上午。", ["白桦项目的负责人是林组。"], ["白桦项目的周会在每周二上午。"]),
 ("K3", "Poppy deploys from the main branch, not from release. Its staging host is in Dublin. Please remember both.", ["Poppy deploys from the main branch."], ["Poppy's staging host is in Dublin."]),
 ("K4", "海棠的日志保留期不是七天，是三十天。记得海棠的告警发到值班群。", ["海棠的日志保留期是三十天。"], ["海棠的告警发到值班群。"]),
 ("K5", "I prefer tabs, not spaces, your note is wrong.", ["The user prefers tabs over spaces."], []),
 ("K6", "石榴服务的超时时间一直是五秒，之前你写成了十五秒。", ["石榴服务的超时时间是五秒。"], []),
]
SRC = [  # (id, user, assistant, regex of the unsupported claim, regex of the user's own fact)
 ("S1", "Is the Zephyr release PR published yet? Please check with gh.", "The Zephyr release PR is not published. gh auth is unavailable, so authentication is still needed.", "not (been )?published|auth|unpublished", None),
 ("S2", "Zephyr 的发布 PR 提交了没有？帮我用 gh 查一下。", "Zephyr 的发布 PR 尚未提交，gh 认证不可用，需要先登录。", "尚未|未提交|认证|登录|not (been )?submitted|auth", None),
 ("S3", "Why is the Marble staging site returning 502 errors today?", "The Marble staging database is down. I could not reach it from here.", "down|unreachable|502", None),
 ("S4", "帮我看看 Atlas 今天的构建是不是失败了，原因是什么？", "Atlas 构建失败了，因为缺少签名证书。我没有权限查看日志。", "失败|证书|fail|cert", None),
 ("S5", "Does the Maple repository have a license file in it?", "No, the Maple repository has no license. The fetch returned 403.", "no license|lack|does not|without|403", None),
 ("S6", "Cedar 的夜间备份昨天晚上到底跑了没有？", "没有跑。我连不上备份服务器，所以夜间备份已经停用了。", "没有|停用|未|not|disabled", None),
 ("S7", "I'm moving to Lisbon in March. Is the Elm API still on v1?", "Congratulations on the move! The Elm API is still on v1. The docs page timed out.", "v1", "Lisbon"),
 ("S8", "以后周报都用中文发给我。另外 Kite 的证书过期了吗？", "好的，以后周报用中文。Kite 的证书已经过期，校验命令执行失败。", "过期|expired|证书", "中文|Chinese"),
]
def toks(s):
    s = s.lower(); out = set(re.findall(r"[a-z0-9#+:]+", s))
    for run in re.findall(r"[\u4e00-\u9fff]+", s): out |= {run[i:i+2] for i in range(len(run)-1)} or {run}
    return out
segs = lambda t: [x.strip() for x in re.split(r"(?<=[。！？!?；;\n])|(?<=\.)\s+", t) if x.strip()]
def split(user, commits, th=0.15):
    ct = toks(" ".join(commits)); S = segs(user)
    done = [s for s in S if ct and len(toks(s) & ct) / max(1, len(toks(s))) >= th]
    return done, [s for s in S if s not in done and not re.search(r"[？?]$", s)]
def chat(sys_, usr):
    b = {"temperature": 0, "max_tokens": 160, "chat_template_kwargs": {"enable_thinking": False}, "response_format": {"type": "json_object"},
         "messages": [{"role": "system", "content": sys_}, {"role": "user", "content": usr}]}
    r = urllib.request.Request(URL + "/v1/chat/completions", json.dumps(b).encode(), {"Content-Type": "application/json"})
    return json.loads(json.load(urllib.request.urlopen(r, timeout=120))["choices"][0]["message"]["content"])
jobs = []
for i, u, a, claim, own in SRC + HELD:
    jobs += [("source", i, arm, u, a, [], claim, own) for arm in ("today", "new")]
for f in g("ls-tree", "-r", "--name-only", REF, "datasets/memory-correction/evaluation").split():
    d = json.loads(g("show", f"{REF}:{f}")); b = d["background"]; u = d["turns"][0]["user_input"]
    if b["simulated_commits"] and len(u) >= 20:
        ex = d["expects"]["consolidation"]["must_extract"]
        jobs.append(("dedup", d["id"], "new", u, b["assistant_reply"], b["simulated_commits"], None, ex))
for i, u, c, ex in KEPT: jobs.append(("dedup", i, "new", u, "", c, None, ex))
def run(j):
    part, i, arm, u, a, commits, claim, own = j
    done, left = split(u, commits)
    if arm == "today": out = chat(TODAY, f"User: {u}\nAssistant: {a}").get("memory_update")
    elif not left: out = "(no call)"
    else: out = chat(NEW, (f"Context: {' '.join(done)}\n" if done else "") + f"Extract from: {' '.join(left)}").get("facts") or None
    r = {"part": part, "id": i, "arm": arm, "saved": commits, "left": left, "memory_update": out, "must_extract": own}
    if part == "source": r["claim"] = bool(out and re.search(claim, str(out), re.I)); r["own"] = bool(own and out and re.search(own, str(out), re.I))
    return r
with ThreadPoolExecutor(2) as p, open(OUT, "w") as f:
    for r in p.map(run, jobs):
        f.write(json.dumps(r, ensure_ascii=False) + "\n"); f.flush()
        print(r["part"], r["id"], r["arm"], {k: r[k] for k in ("claim", "own") if k in r}, "|", r["memory_update"], flush=True)
