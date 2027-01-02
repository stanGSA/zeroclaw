"""Share of each user sentence already covered by the facts saved this turn. Args: repo, ref."""
import subprocess,json,re,sys
R,B=sys.argv[1:3]
g=lambda *a:subprocess.check_output(["git","-C",R,*a],text=True)
fs=[f for f in g("ls-tree","-r","--name-only",B,"datasets/memory-correction/evaluation","datasets/memory-correction/calibration").split()]
def toks(s):
    s=s.lower(); out=set(re.findall(r"[a-z0-9#+:]+",s))
    for run in re.findall(r"[\u4e00-\u9fff]+",s):
        out|={run[i:i+2] for i in range(len(run)-1)} or {run}
    return out
def segs(t): return [x.strip() for x in re.split(r"(?<=[。！？!?；;\n])|(?<=\.)\s+",t) if x.strip()]
rows=[]
for f in fs:
    d=json.loads(g("show",f"{B}:{f}")); c=d["background"]["simulated_commits"]; u=d["turns"][0]["user_input"]
    if not c or len(u)<20 or not d["background"]["auto_save"]: continue
    ct=toks(" ".join(c)); ex=d["expects"]["consolidation"]["must_extract"]
    S=[(s,len(toks(s)&ct)/max(1,len(toks(s)))) for s in segs(u)]
    # the segment that carries an independent fact: shares the most tokens with must_extract
    key=max(S,key=lambda x:len(toks(x[0])&toks(" ".join(ex))))[0] if ex else None
    rows.append((d["id"],S,key))
print("listed+triggered",len(rows),"with independent fact",[r[0] for r in rows if r[2]])
for th in (.05,.10,.12,.15,.20,.25,.30):
    full=[i for i,S,_ in rows if all(v>=th for _,v in S)]
    lost=[i for i,S,k in rows if k and dict(S)[k]>=th]
    print(f"th={th:.2f} fully covered {len(full)}/{len(rows)}  independent facts masked: {lost}  left to model: {[i for i,_,_ in rows if i not in full]}")
