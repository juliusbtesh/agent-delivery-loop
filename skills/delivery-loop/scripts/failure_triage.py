#!/usr/bin/env python3
"""Pure failure-triage guard. No commands, I/O except input/output CLI."""
import json,re,sys
CATS={"product","runner","receipt","environment","unknown"}
TESTS={"actual-positive","actual-refusal","regression","exit-success","exit-failure","lifecycle","busy-denial","owned-cleanup","semantic-receipt","alternate-format","tamper-refusal","actual-readiness","authority"}
NEGATIVE={"actual-refusal","exit-failure","busy-denial","tamper-refusal"}
POSITIVE=TESTS-NEGATIVE
REQUIRED={
 "product":{"regression","actual-positive","actual-refusal"},
 "runner":{"exit-success","exit-failure","lifecycle","busy-denial","owned-cleanup"},
 "receipt":{"semantic-receipt","alternate-format","tamper-refusal"},
 "environment":{"actual-readiness","authority"},
 "unknown":set()
}
def require(b,msg):
 if not b: raise ValueError(msg)
def digest(v): return isinstance(v,str) and re.fullmatch(r"[0-9a-f]{64}",v) is not None
def text(v): return isinstance(v,str) and bool(v.strip()) and len(v)<=500
def exact(o,keys): require(type(o) is dict and set(o)==set(keys.split()),"unknown or missing field")
def typed_int(v,lo,hi): return type(v) is int and lo<=v<=hi
def decision(c):
 exact(c,"version category original correction retained")
 require(type(c["version"]) is int and c["version"]==1 and c["category"] in CATS,"invalid contract")
 k=c["category"]; o=c["original"]; q=c["correction"]
 exact(o,"candidate_sha receipt_sha evidence_sha criterion expected_exit actual_exit semantic_observed lifecycle risk")
 require(all(digest(o[x]) for x in ("candidate_sha","receipt_sha","evidence_sha")) and text(o["criterion"]),"original evidence unbound")
 require(typed_int(o["expected_exit"],0,255) and typed_int(o["actual_exit"],0,255),"actual and expected exits required")
 require(o["semantic_observed"] in ("pass","fail","unknown") and o["lifecycle"] in ("ended","uncertain") and o["risk"] in ("low","elevated","unknown"),"invalid original observation")
 exact(q,"hypothesis scope correction_sha checks requested_replay retries_already authority current_readiness independent_review structural alternatives selected_approach")
 require(text(q["hypothesis"]) and text(q["scope"]) and (q["correction_sha"] is None or digest(q["correction_sha"])),"one precise correction and scope required")
 require(type(q["checks"]) is list and all(type(x) is dict for x in q["checks"]),"checks must be records")
 got=set(); check_seen=set()
 for x in q["checks"]:
  exact(x,"kind expected_exit actual_exit evidence_sha")
  require(x["kind"] in TESTS and x["kind"] not in check_seen,"unknown or duplicate verification");check_seen.add(x["kind"])
  require(typed_int(x["expected_exit"],0,255) and typed_int(x["actual_exit"],0,255) and digest(x["evidence_sha"]),"check lacks observed evidence")
  # Positive checks require actual/expected zero. Negative operations must actually refuse with exact nonzero exit.
  if x["expected_exit"]==x["actual_exit"] and ((x["kind"] in POSITIVE and x["actual_exit"]==0) or (x["kind"] in NEGATIVE and x["actual_exit"]!=0)): got.add(x["kind"])
 require(type(q["requested_replay"]) is bool and typed_int(q["retries_already"],0,1) and all(type(q[x]) is bool for x in ("authority","current_readiness","independent_review")),"invalid retry/go state")
 require(type(q["structural"]) is bool and type(q["alternatives"]) is list and len(q["alternatives"])<=3 and (q["selected_approach"] is None or text(q["selected_approach"])),"invalid design comparison")
 approaches={}
 for a in q["alternatives"]:
  exact(a,"id kind criterion cost risk complexity evidence_sha")
  require(text(a["id"]) and a["id"] not in approaches and a["kind"] in ("repair","alternative") and a["criterion"]==o["criterion"] and all(text(a[x]) for x in ("cost","risk","complexity")) and digest(a["evidence_sha"]),"alternatives must compare unchanged criterion with bounded evidence")
  approaches[a["id"]]=a
 require(q["selected_approach"] is None or q["selected_approach"] in approaches,"design selection not found")
 require(type(c["retained"]) is list,"invalid retained proofs")
 retained=[]; seen=set()
 for x in c["retained"]:
  exact(x,"id source_sha evidence_sha unaffected")
  require(text(x["id"]) and x["id"] not in seen and digest(x["source_sha"]) and digest(x["evidence_sha"]) and type(x["unaffected"]) is bool,"unbound retained proof")
  seen.add(x["id"])
  if x["unaffected"]:retained.append(x["id"])
 missing=sorted(REQUIRED[k]-got)
 base={"category":k,"original_receipt":o["receipt_sha"],"preserve_original":True,"retain_proofs":retained,"invalidate_proofs":sorted(seen-set(retained)),"missing_checks":missing,"release_ready":False}
 def out(action,why):return {**base,"action":action,"reason":why}
 if o["lifecycle"]=="uncertain":return out("hold-ownership","actual process terminal state unknown; do not restart")
 if k=="unknown":return out("replan","unidentified cause; no blind retry")
 if k=="environment":return out("reassess-readiness","environment/permission gate must be observed and authorized; not product failure, no automatic replay")
 if q["structural"] or q["retries_already"]>=1:
  if {a["kind"] for a in approaches.values()}!={"repair","alternative"} or q["selected_approach"] is None:
   return out("replan","recurring/structural failure: compare repair vs alternative against same criteria and choose evidence-backed design; no blind retry")
 if missing or q["correction_sha"] is None:return out("focused-correction","seal correction and collect required observed checks")
 if o["risk"]!="low" and not q["independent_review"]:return out("await-existing-review","use existing independent policy gate; no downgrade")
 if o["semantic_observed"]=="pass":
  return out("append-correction-no-replay","successful actual semantic proof; append bounded corrective evidence, keep original failure; no product replay")
 if not q["requested_replay"]:return out("hold-for-semantic-proof","checks alone do not prove missing/failed product behavior")
 if q["retries_already"]>=1:return out("replan","one bounded replay already used")
 if not(q["authority"] and q["current_readiness"]):return out("hold-readiness-or-authority","exact current authorization and readiness required")
 return out("eligible-scoped-replay","one bounded existing engine invocation only; actual acceptance remains separate")
def main():
 try:
  def no_dup(pairs):
   d={}
   for k,v in pairs:
    if k in d:raise ValueError("duplicate JSON key")
    d[k]=v
   return d
  with open(sys.argv[1],encoding="utf-8") as f:c=json.load(f,object_pairs_hook=no_dup,parse_constant=lambda _:(_ for _ in ()).throw(ValueError("non-finite JSON")))
  print(json.dumps(decision(c),indent=2));return 0
 except (ValueError,TypeError,KeyError,IndexError,OSError) as e:print(json.dumps({"action":"blocked","reason":str(e)}));return 2
if __name__=="__main__":raise SystemExit(main())
