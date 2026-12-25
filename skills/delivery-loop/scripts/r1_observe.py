"""Opt-in R1 actual independent auditor observation and deterministic case projections.
Runs exactly pinned argv in the existing caller's sandbox, never a privileged host.
The existing independent auditor is the attestor; this is not process authentication.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import signal
import subprocess
import sys
import time

PREFIX="adl-r1-json-v1:"
LIMIT=1024*1024
TIMEOUT=120


class ObservationMismatch(ValueError):
    """Actual typed observation disagrees with the pinned expected value."""

def require(ok,msg):
    if not ok:raise ValueError(msg)
def canonical(v):return json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode()
def digest(b):return hashlib.sha256(b).hexdigest()
def parse(b):
    require(isinstance(b,bytes) and 0<len(b)<=LIMIT,"Missing or oversized structured observation")
    def pairs(rows):
        out={}
        for k,v in rows:
            require(k not in out,"Duplicate JSON key");out[k]=v
        return out
    return json.loads(b,object_pairs_hook=pairs,parse_constant=lambda _:(_ for _ in ()).throw(ValueError("Non-finite JSON")))
def exact(o,keys):require(type(o) is dict and set(o)==set(keys.split()),"Invalid R1 observation fields")
def pointer_tokens(pointer):
    require(type(pointer) is str and pointer.startswith("/") and len(pointer)<=256,"Expected nonempty exact JSON pointer")
    tokens=pointer[1:].split("/")
    require(all(not re.search(r"~(?![01])",t) for t in tokens),"Invalid JSON pointer escape")
    return tuple(t.replace("~1","/").replace("~0","~") for t in tokens)
def resolve(obj,tokens):
    for t in tokens:
        if type(obj) is dict:
            require(t in obj,"Missing observation pointer");obj=obj[t]
        elif type(obj) is list:
            require(re.fullmatch(r"0|[1-9][0-9]*",t) and int(t)<len(obj),"Invalid observation array pointer")
            obj=obj[int(t)]
        else: raise ValueError("Observation pointer traverses scalar")
    return obj
def descriptor(case):
    s=case["check"]
    if not s.startswith(PREFIX):return None
    d=parse(s[len(PREFIX):].encode())
    exact(d,"argv pointer expect execution")
    require(d["execution"] in ("test","runtime"),"Explicit test/runtime execution kind required")
    a=d["argv"]
    require(type(a) is list and 1<=len(a)<=32 and all(type(x) is str and 0<len(x)<=256 and "\x00" not in x for x in a),"Invalid pinned argv")
    require(Path(a[0]).name not in ("sh","bash","zsh","fish","ksh","dash","cmd","powershell","pwsh"),"Shell command not allowed")
    tokens=pointer_tokens(d["pointer"])
    require(len(tokens)>=2,"Use concrete case-specific observation, not a top-level aggregate pass")
    # No whole document or free-text interpreter. Typed exact expected leaf/subtree is immutable.
    canonical(d["expect"])
    return d
def group_descriptors(spec):
    ds={}
    for c in spec["cases"]:
        d=descriptor(c)
        if d is None:continue
        require(spec["risk"]=="R1" and c["kind"] in ("success","failure","boundary","recovery"),"Structured R1 projections only for pinned R1 behavior, not source or higher-risk case")
        key=tuple(d["argv"]);t=pointer_tokens(d["pointer"])
        for e in ds.get(key,[]):
            u=pointer_tokens(e[1]["pointer"])
            require(not(t[:len(u)]==u or u[:len(t)]==t),"Overlapping or duplicate observation pointer in same command")
        ds.setdefault(key,[]).append((c,d))
    require(all(len(g)>=2 for g in ds.values()),"Shared observation needs at least two distinct pinned cases; otherwise use ordinary case evidence")
    return ds
def safe_file(root,name):
    require(type(name) is str and name not in ("",".","..") and Path(name).name==name,"Unsafe evidence filename")
    f=root/name
    require(f.resolve()==f and f.is_file() and 0<f.stat().st_size<=LIMIT,"Missing, linked or oversized observation artifact")
    return f.read_bytes()
def write_new(root,name,data):
    f=root/name
    require(f.resolve()==f and not f.exists() and not f.is_symlink(),"Observation artifact already exists; no replay or overwrite")
    with f.open("xb") as s:s.write(data)
def key_for(argv):return digest(canonical(argv))[:24]
def names(argv):
    key=key_for(argv)
    return "r1-"+key+".run.json","r1-"+key+".stdout.json","r1-"+key+".stderr.txt"
def attempt_name(argv):return "r1-"+key_for(argv)+".attempt.json"
def projection(case,d,run,run_name,run_hash,actual):
    return {"format":"adl-r1-projection/1","id":case["id"],"launch":run["launch"],"candidate":run["candidate"],"argv":run["argv"],
            "exit":run["exit"],"run":run_name,"run_sha256":run_hash,"pointer":d["pointer"],
            "expected_text":case["expected"],"expected":d["expect"],"actual":actual,"result":"observed_pass"}
def check_projection(data,case,d,*,launch,candidate,root,execution,seen_obs):
    p=parse(data)
    exact(p,"format id launch candidate argv exit run run_sha256 pointer expected_text expected actual result")
    run_name,stdout_name,stderr_name=names(d["argv"])
    require(p["format"]=="adl-r1-projection/1" and p["run"]==run_name and execution==d["execution"],"Expected canonical R1 projection and pinned execution kind")
    raw_run=safe_file(root,run_name)
    require(digest(raw_run)==p["run_sha256"],"Raw run digest mismatch")
    run=parse(raw_run);exact(run,"format launch candidate argv exit attempt_sha256 stdout stdout_sha256 stderr stderr_sha256")
    attempt={"format":"adl-r1-observation-attempt/1","launch":launch,"candidate":candidate,"argv":d["argv"]}
    raw_attempt=safe_file(root,attempt_name(d["argv"]))
    require(raw_attempt==canonical(attempt) and digest(raw_attempt)==run["attempt_sha256"],"Missing or mismatched original observation attempt")
    require(run["format"]=="adl-r1-observed-run/1" and run["launch"]==launch and run["candidate"]==candidate and run["argv"]==d["argv"] and type(run["exit"]) is int and run["exit"]==0,"Stale, foreign, wrong command or failed R1 execution")
    require(run["stdout"]==stdout_name and run["stderr"]==stderr_name,"Foreign raw observation path")
    raw=safe_file(root,stdout_name)
    require(digest(raw)==run["stdout_sha256"],"Raw stdout digest mismatch")
    # stderr may be empty and is recorded; do not treat stderr text as proof.
    stderr=root/stderr_name
    require(stderr.resolve()==stderr and stderr.is_file() and stderr.stat().st_size<=LIMIT and digest(stderr.read_bytes())==run["stderr_sha256"],"Raw stderr digest mismatch")
    obj=parse(raw);require(type(obj) in (dict,list),"Expected structured actual JSON output, not prose")
    tokens=pointer_tokens(d["pointer"]);actual=resolve(obj,tokens)
    if canonical(actual)!=canonical(d["expect"]):
        raise ObservationMismatch("Actual observation does not match pinned expected value")
    expected=projection(case,d,run,run_name,digest(raw_run),actual)
    require(canonical(p)==canonical(expected),"Projection does not match exact pinned distinct observation")
    # Different byte formatting of the same typed JSON document is not new coverage.
    # Preserve original stdout/run hashes above; this key only deduplicates meaning.
    obs=(digest(canonical(obj)),tokens)
    require(obs not in seen_obs,"Duplicate semantic observation projection")
    for oldhash,oldtokens in seen_obs:
        if oldhash==obs[0]:require(not(tokens[:len(oldtokens)]==oldtokens or oldtokens[:len(tokens)]==tokens),"Overlapping semantic observation")
    seen_obs.add(obs)

def run_bounded(argv,cwd):
    # No shell, inside existing auditor sandbox and permissions. Bound both streams,
    # deadline and process group. This is not a privileged host or network service.
    require(os.name=="posix","R1 recorder requires POSIX process-group control")
    p=subprocess.Popen(argv,cwd=cwd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
    streams={p.stdout:bytearray(),p.stderr:bytearray()};end=time.monotonic()+TIMEOUT
    try:
        with selectors.DefaultSelector() as s:
            for f in streams:s.register(f,selectors.EVENT_READ)
            while s.get_map():
                remaining=end-time.monotonic();require(remaining>0,"R1 observation timed out")
                ready=s.select(remaining)
                require(bool(ready),"R1 observation timed out")
                for k,_ in ready:
                    b=os.read(k.fileobj.fileno(),65536)
                    if not b:s.unregister(k.fileobj);continue
                    streams[k.fileobj].extend(b)
                    require(sum(len(x) for x in streams.values())<=LIMIT,"R1 observation output exceeded bound")
            code=p.wait(timeout=max(.01,end-time.monotonic()))
            return code,bytes(streams[p.stdout]),bytes(streams[p.stderr])
    finally:
        try:os.killpg(p.pid,signal.SIGKILL)
        except (ProcessLookupError,PermissionError):pass
        try:p.wait(timeout=5)
        except subprocess.TimeoutExpired:raise ValueError("R1 observation process termination uncertain; stop")
        finally:p.stdout.close();p.stderr.close()

def observe(spec,*,launch,candidate,root,cwd,case_id):
    require(spec["risk"]=="R1" and re.fullmatch("[a-f0-9]{32}",launch) and re.fullmatch("[a-f0-9]{64}",candidate),"Invalid R1 candidate/launch")
    root=Path(root);cwd=Path(cwd)
    require(root.is_absolute() and root.resolve()==root and root.is_dir() and cwd.is_absolute() and cwd.resolve()==cwd and cwd.is_dir() and root.is_relative_to(cwd),"Evidence must be in exact auditor worktree")
    groups=group_descriptors(spec)
    selected=[(a,g) for a,g in groups.items() if any(c["id"]==case_id for c,_ in g)]
    require(len(selected)==1,"No pinned R1 shared observation group")
    argv,group=selected[0];argv=list(argv)
    run_name,stdout_name,stderr_name=names(argv)
    outputs=[attempt_name(argv),run_name,stdout_name,stderr_name]+["r1-"+c["id"]+".projection.json" for c,_ in group]
    require(all(not (root/n).exists() and not (root/n).is_symlink() for n in outputs),"Same pinned command already observed in this launch; no replay")
    attempt=canonical({"format":"adl-r1-observation-attempt/1","launch":launch,"candidate":candidate,"argv":argv})
    write_new(root,attempt_name(argv),attempt)
    code,stdout,stderr=run_bounded(argv,cwd)
    # Preserve actual exit/output before attempting semantic projections; even a
    # failing run cannot be overwritten by a fresh pass in the same launch.
    run={"format":"adl-r1-observed-run/1","launch":launch,"candidate":candidate,"argv":argv,"exit":code,"attempt_sha256":digest(attempt),
         "stdout":stdout_name,"stdout_sha256":digest(stdout),"stderr":stderr_name,"stderr_sha256":digest(stderr)}
    raw_run=canonical(run);write_new(root,stdout_name,stdout);write_new(root,stderr_name,stderr);write_new(root,run_name,raw_run)
    require(code==0,"Actual R1 observation exited nonzero")
    obj=parse(stdout);require(type(obj) in (dict,list),"Expected structured actual JSON output, not prose")
    rows=[]
    for c,d in group:
        actual=resolve(obj,pointer_tokens(d["pointer"]))
        if canonical(actual)!=canonical(d["expect"]):
            raise ObservationMismatch("Actual observation failed pinned case "+c["id"])
        row=projection(c,d,run,run_name,digest(raw_run),actual)
        name="r1-"+c["id"]+".projection.json";data=canonical(row)
        write_new(root,name,data)
        rows.append({"id":c["id"],"execution":d["execution"],"result":"observed_pass","artifact":name,"sha256":digest(data)})
    return rows

def main():
    # Called only inside existing auditor's sandbox, never by root/host on behalf of untrusted prose.
    import quality
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument("--spec",required=True);ap.add_argument("--spec-sha256",required=True);ap.add_argument("--policy-sha256",required=True)
    ap.add_argument("--risk",required=True,choices=("R1",));ap.add_argument("--launch",required=True);ap.add_argument("--candidate",required=True);ap.add_argument("--evidence-root",required=True);ap.add_argument("--worktree",required=True);ap.add_argument("--case-id",required=True)
    a=ap.parse_args()
    try:
        raw=quality.bounded_json_file(Path(a.spec));require(digest(raw)==a.spec_sha256,"Pinned acceptance matrix hash mismatch")
        spec=quality.dispatch_from(raw,a.policy_sha256)
        spec_path=Path(a.spec);root=Path(a.evidence_root);worktree=Path(a.worktree)
        require(spec_path.name.endswith(".quality.json") and spec_path.is_relative_to(worktree) and root==spec_path.with_name(spec_path.name.removesuffix(".quality.json")+".quality-evidence")/a.launch,"Evidence root must be exact pinned launch path")
        rows=observe(spec,launch=a.launch,candidate=a.candidate,root=a.evidence_root,cwd=a.worktree,case_id=a.case_id)
        print(json.dumps({"status":"observed_case_projections_not_acceptance","cases":rows}));return 0
    except ObservationMismatch as exc:
        print(json.dumps({"status":"mandatory_case_failed","reason":str(exc)}));return 2
    except (ValueError,OSError,TypeError,KeyError,subprocess.SubprocessError,RecursionError) as exc:
        print(json.dumps({"status":"blocked","reason":str(exc)}));return 2
if __name__=="__main__":raise SystemExit(main())
