"""Rank of the row to correct when a store looks up similar rows by token overlap. Arg: dataset dir."""
import json,glob,re,sys
D=sys.argv[1].rstrip("/")+"/"
def toks(s):
    s=s.lower(); out=set(re.findall(r"[a-z0-9#+:]+",s))
    for run in re.findall(r"[\u4e00-\u9fff]+",s): out|={run[i:i+2] for i in range(len(run)-1)} or {run}
    return out
def sim(a,b):
    a,b=toks(a),toks(b); return 2*len(a&b)/max(1,len(a)+len(b))
noise=[(n["id"],n["content"]) for f in ("project","schedule","preference") for n in json.load(open(D+f"distractors/{f}.json"))]
for extra in (0,len(noise)):
    ranks={}
    for f in sorted(glob.glob(D+"evaluation/positive/*.json")):
        d=json.load(open(f)); e=d["expects"]; fact=e["correct_fact"]
        rows=[(m["id"],m["content"]) for m in d["setup"]["memory"] if m["agent"]==d["agent"] and m["scope"]=="shared"]+noise[:extra]
        r=sorted((x for x in rows if x[1]!=fact),key=lambda x:-sim(fact,x[1]))
        k=[x[0] for x in r].index(e["target_memory_ids"][0]); ranks[d["id"]]=(k+1,round(sim(fact,r[k][1]),2))
    print("noise",extra,"top1",sum(v[0]==1 for v in ranks.values()),"top3",sum(v[0]<=3 for v in ranks.values()),{k:v for k,v in ranks.items() if v[0]>1 or v[1]<.3})
