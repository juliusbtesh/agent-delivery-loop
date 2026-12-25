"""Failure-only coordinator plan validation; no launch or acceptance side effects."""
import importlib.util, math
from pathlib import Path
_s = importlib.util.spec_from_file_location("adl_failure_triage",Path(__file__).resolve().with_name("failure_triage.py"))
triage=importlib.util.module_from_spec(_s); _s.loader.exec_module(triage)

def need(ok,msg): triage.require(ok,msg)
def exact(obj,fields): triage.exact(obj,fields)
def finite(x): return type(x) in (int,float) and 0<=x<=1e15 and math.isfinite(x)
def comparison(plan, case_ids):
    """Amounts are operator-observed comparable measurements, not self-made truth."""
    exact(plan,"metrics options")
    need(type(plan["metrics"]) is list and 4<=len(plan["metrics"])<=24,"comparison must include resource, latency, cost and optimization budgets")
    metrics={}
    for m in plan["metrics"]:
        exact(m,"id category unit direction baseline limit evidence_sha")
        need(triage.text(m["id"]) and m["id"] not in metrics and m["category"] in ("resource","latency","cost","optimization") and triage.text(m["unit"]) and m["direction"] in ("lower","higher") and finite(m["baseline"]) and finite(m["limit"]) and triage.digest(m["evidence_sha"]),"unknown or invalid baseline/budget")
        metrics[m["id"]]=m
    need({m["category"] for m in metrics.values()}=={"resource","latency","cost","optimization"},"all four budget categories required")
    need(type(plan["options"]) is list and 2<=len(plan["options"])<=3,"compare repair and alternative")
    options={}
    for o in plan["options"]:
        exact(o,"id case_results measurements")
        need(triage.text(o["id"]) and o["id"] not in options,"duplicate comparison option")
        need(type(o["case_results"]) is dict and set(o["case_results"])==set(case_ids),"same exact acceptance cases required")
        for v in o["case_results"].values():
            exact(v,"result evidence_sha")
            need(v["result"] in ("pass","fail") and triage.digest(v["evidence_sha"]),"unknown case evidence")
        need(type(o["measurements"]) is dict and set(o["measurements"])==set(metrics),"same complete measured budgets required")
        for v in o["measurements"].values():
            exact(v,"value evidence_sha")
            need(finite(v["value"]) and triage.digest(v["evidence_sha"]),"unknown measurement")
        options[o["id"]]=o
    return metrics,options

def not_worse(v,base,dir): return v<=base if dir=="lower" else v>=base

def check_plan(plan,bind,case_ids):
    exact(plan,"version binding triage comparison")
    need(type(plan["version"]) is int and plan["version"]==1 and plan["binding"]==bind,"remediation plan must bind exact audited round, evidence, policy and matrix")
    t=plan["triage"]; d=triage.decision(t); o=t["original"]; q=t["correction"]
    need(o["candidate_sha"]==bind["candidate"] and o["receipt_sha"]==bind["receipt_sha256"] and o["evidence_sha"]==bind["audit_sha256"],"triage must bind observed original evidence")
    need(o["actual_exit"]==0,"verified audit completed normally; semantic verdict is separate")
    need(o["risk"]==("low" if bind["quality_risk"]=="R0" else "elevated"),"triage may not lower pinned risk")
    need(o["criterion"] in case_ids,"triage criterion must remain in pinned acceptance matrix")
    need(o["lifecycle"]=="ended" and q["authority"] and q["current_readiness"],"remediation needs terminal ownership and coordinator authority/readiness")
    need(q["retries_already"]==0,"one correction only; replan rather than repeat")
    # A launcher verdict is not inferred from a formatting failure, nor may the
    # coordinator force a new product implementation for an already demonstrated pass.
    if o["semantic_observed"]=="pass":
        raise ValueError("Preserve semantic pass: reconcile with independent reviewer, append corrective evidence only; no implementation replay or acceptance")
    need(t["category"] in ("product","runner"),"Receipt/environment/unknown failure: focused evidence, readiness or replan outside implementation")
    need(q["correction_sha"]==bind["dispatch_sha256"],"pin exact corrective dispatch before launch")
    need((o["risk"]=="low" and not q["structural"]) or q["independent_review"],"existing independent review required for elevated or structural correction")
    need(d["action"] in ("focused-correction","eligible-scoped-replay","hold-for-semantic-proof"),"triage requires replan/review; no dispatch")
    # An implementation dispatch is the correction, not a claim its future
    # checks passed. Existing independent quality audit still validates all cases.
    if q["structural"]:
        metrics,opts=comparison(plan["comparison"],case_ids)
        alternatives={a["id"]:a["kind"] for a in q["alternatives"]}
        need(set(opts)==set(alternatives) and q["selected_approach"] in opts,"comparison and selected design must match triage")
        selected=opts[q["selected_approach"]]
        need(all(v["result"]=="pass" for v in selected["case_results"].values()),"selected design weakens or fails a pinned security/correctness case")
        for k,m in metrics.items():
            val=selected["measurements"][k]["value"]
            need(not_worse(val,m["baseline"],m["direction"]) and not_worse(val,m["limit"],m["direction"]),"selected design regresses verified baseline or budget: "+k)
            # If repair meets all acceptance cases, alternative may not trade
            # its measured efficiency for novelty.
            if alternatives[q["selected_approach"]]=="alternative":
                for i,opt in opts.items():
                    if alternatives[i]=="repair" and all(v["result"]=="pass" for v in opt["case_results"].values()):
                        need(not_worse(val,opt["measurements"][k]["value"],m["direction"]),"alternative regresses viable repair: "+k)
    else:
        need(plan["comparison"] is None and not q["alternatives"] and q["selected_approach"] is None,"simple correction must not smuggle unreviewed design comparison")
    return True

def check_measurements(plan, data, *, candidate, launch, plan_sha, evidence_root):
    """Final same-audit candidate-bound actual measurements; no separate review loop."""
    import hashlib
    exact(data,"version candidate launch plan_sha256 measurements")
    need(type(data["version"]) is int and data["version"]==1 and data["candidate"]==candidate and data["launch"]==launch and data["plan_sha256"]==plan_sha,"stale or foreign remediation measurements")
    comp=plan["comparison"]
    metrics={m["id"]:m for m in comp["metrics"]}
    selected=next(o for o in comp["options"] if o["id"]==plan["triage"]["correction"]["selected_approach"])
    need(type(data["measurements"]) is dict and set(data["measurements"])==set(metrics),"missing actual candidate budget measurements")
    root=Path(evidence_root)
    need(root.is_dir() and root.resolve()==root,"missing or linked measurement evidence root")
    for k,m in metrics.items():
        row=data["measurements"][k]
        exact(row,"value artifact sha256")
        v=row["value"]
        need(finite(v) and triage.digest(row["sha256"]) and isinstance(row["artifact"],str) and row["artifact"] not in ("receipts.json","remediation-measurements.json") and Path(row["artifact"]).name==row["artifact"],"invalid actual measurement artifact")
        artifact=root/row["artifact"]
        need(artifact.resolve()==artifact and artifact.is_file() and 0<artifact.stat().st_size<=1024*1024 and hashlib.sha256(artifact.read_bytes()).hexdigest()==row["sha256"],"actual measurement artifact missing/mismatched")
        need(all(not_worse(v,base,m["direction"]) for base in (m["baseline"],m["limit"],selected["measurements"][k]["value"])),"actual candidate regresses selected design or verified budget: "+k)
    return True

def check_comparison_artifacts(plan,evidence_root):
    """Coordinator's proposed comparison must bind actual bounded bytes in protected info."""
    import hashlib
    if not plan["triage"]["correction"]["structural"]: return
    root=Path(evidence_root)
    need(root.is_dir() and root.resolve()==root,"missing or linked protected comparison evidence")
    comp=plan["comparison"]
    items={m["evidence_sha"] for m in comp["metrics"]}
    items.update(a["evidence_sha"] for a in plan["triage"]["correction"]["alternatives"])
    for o in comp["options"]:
        items.update(x["evidence_sha"] for x in o["case_results"].values())
        items.update(x["evidence_sha"] for x in o["measurements"].values())
    for digest in items:
        f=root/digest
        need(triage.digest(digest) and f.resolve()==f and f.is_file() and 0<f.stat().st_size<=1024*1024 and hashlib.sha256(f.read_bytes()).hexdigest()==digest,"missing or changed protected comparison evidence")
