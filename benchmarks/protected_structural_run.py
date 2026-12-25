"""Private owner R3 data-only continuation. No generic CLI, closure or release.

Actual caller must hold the same reviewed repository writer authority used by
the native supervisor. This layer cannot itself authenticate owner messages.
No arbitrary native code or provider-selected commands are accepted.
"""
from dataclasses import dataclass, replace
import os
from pathlib import Path
import time
from uuid import uuid4

import check_request as q
import inference_proposal as p
import protected_controller as c
import protected_structural as st
import safe_read as safe

PROTOCOL="protected-structural-run/1"
need=q.require


@dataclass(frozen=True)
class PreparedComparison:
    host: c.ProtectedController
    grant: object
    first: q.Binding
    initial: object
    runtime: st.Runtime
    metrics: tuple
    alternatives: tuple
    decision: q.Ref
    owner_compare_pin: str
    actual_capture_pins: tuple


def _actual_captures(host, grant):
    record=host.audit_records[grant.worktree]
    rows=[]
    for ctx,seal in ((record["implementation_ctx"],record["implementation_seal"]),
                     (record["audit_ctx"],record["audit_seal"])):
        cap=host.native_captures.get(ctx.snapshot.launch)
        plan=p.verify_plan(ctx,seal)
        need(type(cap) is c.NativeCapture and cap.custody_complete is True and cap.exit_code==0
             and cap.launch==ctx.snapshot.launch and cap.prompt_sha256==ctx.payload_sha256
             and q.sha(cap.raw)==plan["stream_sha256"] and q.digest(cap.custody_evidence_sha256),
             "missing reviewed actual native capture")
        rows.append((ctx.snapshot.launch,cap.custody_evidence_sha256))
    return tuple(rows)


def comparison_owner_bytes(host, grant, runtime, metrics, alternatives,
                           rejection_custody_ref, max_seconds):
    record=host.audit_records[grant.worktree]
    initial=record["implementation_ctx"].snapshot;first=record["original_binding"]
    plan=st.plan_bytes(host.registration,grant,first,initial,record["audit_seal"],metrics,
          alternatives,runtime,max_seconds,rejection_custody_ref.sha256,rejection_custody_ref)
    return q.canon({"protocol":PROTOCOL,"kind":"approve-observed-comparison",
            "registration":host.registration.manifest_sha256,"task":grant.task_pin_sha256,
            "native_profile":host.runtime.native_profile_sha256,"plan_sha256":q.sha(plan),
            "native_custody":_actual_captures(host,grant),"original_budget_seconds":
            host.tasks[grant.worktree].structural_budget_seconds})


def compare(host,grant,runtime,metrics,alternatives,rejection_custody_ref,
            authenticated_rejection_sha256,max_seconds,*,owner_raw,owner_pin):
    need(type(host) is c.ProtectedController and host._lease is None
         and grant in host.registration.grants and grant.role=="audit"
         and grant.worktree not in host.structural_records and
         runtime.source_sha256==host.runtime.check_source_sha256,
         "unregistered or previously consumed R3 continuation")
    need(max_seconds<host.structural_remaining(grant.worktree),"original cumulative budget insufficient")
    expected=comparison_owner_bytes(host,grant,runtime,metrics,alternatives,rejection_custody_ref,max_seconds)
    need(type(owner_raw) is bytes and owner_raw==expected and q.sha(owner_raw)==owner_pin,
         "missing independent owner comparison approval")
    raw=q.parse(expected);r=host.audit_records[grant.worktree];task=host.tasks[grant.worktree]
    first=r["original_binding"];initial=r["implementation_ctx"].snapshot
    decision=st.compare_after_rejection(host=host,registration=host.registration,grant=grant,
        adapter=task.adapter,initial=initial,first=first,journal=r["typed_journal"],
        rejected_ctx=r["audit_ctx"],rejected_seal=r["audit_seal"],previous_audit_prebind=r["audit_prebind"],
        authenticated_rejection_sha256=authenticated_rejection_sha256,rejection_custody_ref=rejection_custody_ref,
        runtime=runtime,metrics=metrics,alternatives=alternatives,role_journal=c.RoleJournal(task.journal),
        owner_plan_pin=raw["plan_sha256"],max_seconds=max_seconds)
    host.structural_remaining(grant.worktree)
    prepared=PreparedComparison(host,grant,first,initial,runtime,metrics,alternatives,decision,
                                owner_pin,_actual_captures(host,grant))
    host.structural_records[grant.worktree]=prepared
    return prepared


def apply_owner_bytes(prepared):
    h=prepared.host;g=prepared.grant;v=q.sealed_value(prepared.first.snapshot._store,prepared.decision)
    need(v["selected"] in ("repair","alternative"),"no selected correction")
    return q.canon({"protocol":PROTOCOL,"kind":"approve-exact-selected-apply",
          "registration":h.registration.manifest_sha256,"task":g.task_pin_sha256,
          "decision":prepared.decision.value(),"first_binding":prepared.first.sha256,
          "owner_compare_pin":prepared.owner_compare_pin,"selected":v["selected"],
          "projection":v["options"][v["selected"]]["projection"],"native_custody":prepared.actual_capture_pins})


def _replace_summary(tree,slug,before,data):
    # Exact host protocol file, not product scope. Old bytes in immutable snapshot.
    path=tree/".agent-delivery"/"dispatch"/(slug+".summary.md")
    old,ident,mode=safe.read_regular(path,root=tree,cap=q.MAX)
    need(old==before and mode=="100644","first summary changed")
    with safe.directory(path.parent) as fd:
        def current():return safe.fingerprint(os.stat(path.name,dir_fd=fd,follow_symlinks=False))
        need(current()==ident,"summary identity drift")
        tmp=".adl-structural-"+uuid4().hex
        q._new(fd,tmp,data)
        try:
            need(current()==ident,"summary changed before replacement")
            os.replace(tmp,path.name,src_dir_fd=fd,dst_dir_fd=fd);os.fsync(fd)
        finally:
            if q._exists(fd,tmp):os.unlink(tmp,dir_fd=fd)


def apply_and_review(prepared,*,owner_raw,owner_pin):
    """After separately authenticated exact owner approval; one correction and final audit.

    Caller must retain proven external writer authority; no automatic closure.
    Interrupted apply consumes its durable reservation and never retries.
    """
    need(type(prepared) is PreparedComparison,"unknown owner continuation")
    host=prepared.host;grant=prepared.grant;tree=grant.worktree
    need(host.structural_records.get(tree) is prepared and host._lease is None and
         _actual_captures(host,grant)==prepared.actual_capture_pins,"foreign or consumed comparison")
    need(type(owner_raw) is bytes and owner_raw==apply_owner_bytes(prepared) and q.sha(owner_raw)==owner_pin,
         "missing exact independently approved selected replacement")
    task=host.tasks[tree];adapter=task.adapter;first=prepared.first
    initial=prepared.initial;rejected=first.snapshot;store=rejected._store
    decision=q.sealed_value(store,prepared.decision);choice=decision["selected"]
    selected=decision["options"][choice]
    alt=next(a for a in prepared.alternatives if a.kind==choice)
    first.require_current(adapter);host.structural_remaining(tree)
    policy=p.quality.policy_from(rejected.lookup("product","ADL_POLICY.json"))
    spec=p.quality.dispatch_from(rejected.lookup("protocol",".agent-delivery/dispatch/"+grant.slug+".quality.json"),grant.policy_sha256)
    identity,risk,payload,mapped=st._projection(initial,rejected,grant,alt,policy,spec)
    need(identity==selected["projection"] and risk==3 and q.canon(mapped)==q.canon(selected["map"])
         and alt.value()["edits"]==selected["edits"] and len(alt.edits)==1,
         "selected immutable scope/map differs")
    journal=c.RoleJournal(task.journal)
    key=q.sha(q.canon([grant.repository_sha256,grant.worktree,grant.slug,initial.head]))
    prefix=".agent-delivery/dispatch/"+grant.slug
    first_summary=rejected.lookup("protocol",prefix+".summary.md")
    with journal.lock() as fd:
        first.require_current(adapter);host.structural_remaining(tree)
        need(not q._exists(fd,"active") and
             q.Journal._read(journal,fd,"structural-result-"+key)==q.canon(prepared.decision.value()),
             "missing same journal decision or unknown custody")
        q._new(fd,"structural-apply-"+key,q.canon({"owner_pin":owner_pin,"decision":prepared.decision.value(),
                                                  "first":first.sha256,"selected":choice}))
        # Retain marker throughout possible partial writes; never re-enter.
        q._new(fd,"structural-active",q.canon({"key":key,"decision":prepared.decision.value()}))
        host.structural_in_progress.add(tree)
        # Exact immutable host audit summary of real first rejection, not a
        # manufactured native role receipt.
        note=q.canon({"protocol":PROTOCOL,"kind":"original-rejected-audit",
              "binding":first.sha256,"result":decision["rejected_result"],
              "custody":decision["rejection"],"decision":prepared.decision.value(),"authority":False})
        with safe.directory(adapter.broker.tree/".agent-delivery"/"dispatch") as dfd:
            q._new(dfd,grant.slug+".audit.md",note)
        adapter.use_profile(replace(adapter.profile,phase="after_audit_rejected"))
        previous_generation=rejected.generation
        # The original pin remains immutable; one exact generation delta names
        # the actual selected round-two transition.
        basename=adapter.broker.own.name+"--"+grant.slug+".json.round"
        delta=q.canon({"protocol":PROTOCOL,"kind":"selected-round-two","prior_generation":previous_generation,
                    "task_pin":grant.task_pin_sha256,"original_manifest":initial.manifest_id,
                    "rejected":rejected.manifest_id,"decision":prepared.decision.value(),"owner_pin":owner_pin})
        with safe.directory(adapter.broker.common/"info/adl-task-pins") as gfd:
            q._new(gfd,basename,delta)
        adapter.advance_declared_generation((c.roles.GenerationDelta("info/adl-task-pins/"+basename,None,q.sha(delta)),),
                                            previous_generation=previous_generation)
        adapter.use_profile(replace(adapter.profile,phase="before_implement",round=2,
                                    launch=uuid4().hex,structural=True))
        before,_=host._current(grant,task,phase="before_implement")
        need(before.round==2 and before.candidate_id!=rejected.candidate_id and before.candidate_map()==rejected.candidate_map()
             and before.head==rejected.head and before.refs==rejected.refs and before.generation!=previous_generation,
             "round-two transition changed product/refs or lacked generation")
        logical,ref=alt.edits[0];name=dict(grant.files)[logical]
        data=ref.load(store);prior=before.lookup("product",name,cap=p.MAX_FILE)
        host.structural_remaining(tree)
        c.atomic_replace(adapter.broker.tree,name,q.sha(prior),data)
        _replace_summary(adapter.broker.tree,grant.slug,first_summary,q.canon(
            {"protocol":PROTOCOL,"kind":"selected-host-correction","decision":prepared.decision.value(),
             "original_implementation":decision["implementation_result"],"rejection":decision["rejected_result"],
             "owner_pin":owner_pin,"authority":False}))
        adapter.use_profile(replace(adapter.profile,phase="after_implement"))
        after,_=host._current(grant,task,phase="after_implement")
        need(q.canon(after.candidate_map())==q.canon(mapped) and after.head==before.head
             and after.refs==before.refs and after.generation==before.generation,
             "actual selected correction drift")
        actual_payload=tuple((n,m,after.lookup("product",n,cap=p.MAX_FILE)) for n,m,_ in payload)
        need(actual_payload==payload,"actual complete selected bytes differ from evaluated projection")
        metrics=prepared.metrics;cases=tuple(sorted(x["id"] for x in spec["cases"]))
        remaining=host.structural_remaining(tree)
        actual=prepared.runtime.oracle(identity,actual_payload,cases,metrics,remaining)
        host.structural_remaining(tree)
        need(type(actual) is st.OracleObservation and actual.projection_sha256==identity
             and actual.custody_complete is True,"unknown final oracle custody")
        def observations(rows,ids,boolean):
            results={}
            need(type(rows) is tuple and len(rows)==len(ids),"missing actual final observed inventory")
            for k,v,b in rows:
                need(k in ids and k not in results and (type(v) is bool if boolean else st.number(v))
                     and type(b) is bytes and 0<len(b)<=p.MAX_FILE,"invalid final case/measure evidence")
                ref=q.Ref(store.put(b),len(b))
                results[k]={"value":v,"artifact":ref.value()}
            return results
        checks_obs=observations(actual.cases,set(cases),True)
        measured=observations(actual.metrics,{m.id for m in metrics},False)
        accepted=all(x["value"] is True for x in checks_obs.values()) and all(
            st._not_worse(measured[m.id]["value"],bound,m.direction) for m in metrics
            for bound in (m.baseline,m.limit,selected["metrics"][m.id]["value"]))
        verify,_=host._current(grant,task,phase="after_implement")
        need(c.snapshot_key(verify)==c.snapshot_key(after),"actual final oracle changed source")
        applied=q.seal(store,{"protocol":PROTOCOL,"kind":"actual-selected-correction-observation",
              "decision":prepared.decision.value(),"first":first.sha256,"initial":initial.manifest_id,
              "selected":identity,"candidate":after.candidate_id,"manifest":after.manifest_id,
              "generation":after.generation,"head":after.head,"refs":q.sha(q.canon(after.refs)),
              "cases":checks_obs,"metrics":measured,"all_pass":accepted,
              "authority":False,"closure":False})
        q._new(fd,"structural-applied-"+key,q.canon(applied.value()))
        need(accepted,"actual final candidate failed required check or measured budget")
        adapter.use_profile(replace(adapter.profile,phase="before_audit",launch=uuid4().hex))
        final,_=host._current(grant,task,phase="before_audit")
        need(final.semantic_id==after.semantic_id and final.candidate_id==after.candidate_id,
             "final review candidate drift")
        binding=q.capture(adapter,task.registry,applied)
        evidence=tuple(p.EvidenceRef("obs-"+k,k,v["artifact"]["sha256"],v["artifact"]["size"]) for k,v in sorted(checks_obs.items()))
        brief=q.canon({"protocol":PROTOCOL,"kind":"final-independent-structural-review",
             "first_binding":first.sha256,"rejected_audit":decision["rejected_result"],"decision":prepared.decision.value(),
             "actual_correction":applied.value(),"candidate":final.candidate_id,
             "observed_metrics":measured,"risk":"R3"}).decode()
        ctx=p.prepare(final,"audit",grant.model,tuple(p.FileRef(i,n,False) for i,n in grant.files),cases,
              brief=brief,skill=(Path(p.__file__).resolve().parent.parent/"skills/delivery-audit/SKILL.md").read_bytes(),
              evidence=evidence)
        prebind=q.prebind_inference(ctx,binding)
        prepared_role=c.Prepared(grant,task,ctx,applied)
        role_key=journal.reserve(fd,prepared_role)
        typed=q.Journal(task.typed_journal)
        for k,v in sorted(checks_obs.items()):
            ref=q.Ref.read(v["artifact"])
            obs=q.seal(store,q.observation_value(binding,k,ref,v["value"],q.sha(q.canon([final.launch,k,ref.value()]))))
            typed.register_observed(adapter,binding,k,obs)
        sealed,plan=host._observe(prepared_role,fd,max_timeout=int(host.structural_remaining(tree)))
        verdict=plan["plan"]["verdict"]
        result=q.seal(store,{"protocol":PROTOCOL,"kind":"final-independent-structural-observation",
             "original_implementation":decision["implementation_result"],"original_rejection":decision["rejected_result"],
             "decision":prepared.decision.value(),"applied":applied.value(),"binding":binding.sha256,"prebound":prebind.value(),
             "proposal":sealed.sha256,"session_sha256":q.sha(plan["session"].encode()),"candidate":final.candidate_id,
             "verdict":verdict,"status":"held_structural_closure_required" if verdict=="accepted" else "held_review_required",
             "authority":False,"closure":False})
        journal.finish(fd,role_key,store,q.sealed_value(store,result))
        q._new(fd,"structural-terminal-"+key,q.canon(result.value()))
        os.unlink("structural-active",dir_fd=fd);os.fsync(fd)
        host.structural_records[tree]={"comparison":prepared,"applied":applied,"binding":binding,
             "typed_journal":typed,"audit_ctx":ctx,"audit_seal":sealed,"audit_prebind":prebind,"result":result}
        return result
