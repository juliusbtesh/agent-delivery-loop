"""Host-only first-rejection structural comparison. No apply, native execution or closure.

Inputs originate from the trusted registered controller, not from role text.
An authenticated bounded oracle must actually observe the exact projected bytes.
No source import, commands, model selection, arbitrary paths or worker authority.
"""
from dataclasses import dataclass
from pathlib import Path
import hashlib
import inspect
import math
import time

import check_request as checks
import inference_proposal as proposal
import protected_controller as controller
import safe_read as safe

PROTOCOL = "protected-structural-decision/1"
MAX_INPUT = 8 * 1024 * 1024
CATEGORIES = {"resource", "latency", "cost", "optimization"}


def need(ok, msg):
    checks.require(ok, msg)


def number(v):
    return type(v) in (int, float) and math.isfinite(v) and 0 <= v <= 10**15


def digest(v):
    return checks.digest(v)


def oid(fmt, data):
    return hashlib.new(fmt, f"blob {len(data)}\0".encode() + data).hexdigest()


@dataclass(frozen=True)
class Metric:
    id: str
    category: str
    unit: str
    direction: str
    baseline: float
    limit: float
    baseline_evidence: checks.Ref

    def value(self):
        need(checks.identifier(self.id) and self.category in CATEGORIES and
             type(self.unit) is str and 0 < len(self.unit) <= 40 and
             self.direction in ("lower", "higher") and number(self.baseline) and
             number(self.limit) and type(self.baseline_evidence) is checks.Ref,
             "invalid registered metric")
        return dict(id=self.id, category=self.category, unit=self.unit,
                    direction=self.direction, baseline=self.baseline,
                    limit=self.limit, baseline_evidence=self.baseline_evidence.value())


@dataclass(frozen=True)
class Alternative:
    kind: str
    # Logical file ID + exact immutable replacement bytes ref. No path/command.
    edits: tuple

    def value(self):
        need(self.kind in ("repair", "alternative") and type(self.edits) is tuple and
             0 < len(self.edits) <= 32 and all(type(x) is tuple and len(x)==2 and
             checks.identifier(x[0]) and type(x[1]) is checks.Ref for x in self.edits) and
             tuple(k for k,_ in self.edits)==tuple(sorted({k for k,_ in self.edits})),
             "invalid registered correction candidate")
        return {"kind":self.kind,"edits":[[k,r.value()] for k,r in self.edits]}


@dataclass(frozen=True)
class OracleObservation:
    projection_sha256: str
    cases: tuple   # (exact id, bool, independent bounded observation bytes)
    metrics: tuple # (exact id, finite value, independent bounded observation bytes)
    custody_complete: bool


@dataclass(frozen=True)
class Runtime:
    source_sha256: str
    oracle: object


def plan_bytes(registration, grant, first, initial, rejected_seal, metrics, alternatives,
               runtime, max_seconds, authenticated_rejection_sha256, rejection_custody_ref):
    need(digest(authenticated_rejection_sha256) and type(rejection_custody_ref) is checks.Ref and
         rejection_custody_ref.sha256==authenticated_rejection_sha256,"missing authenticated typed rejection pin")
    need(type(metrics) is tuple and 4 <= len(metrics) <= 24 and
         all(type(m) is Metric for m in metrics) and
         {m.category for m in metrics}==CATEGORIES and
         tuple(m.id for m in metrics)==tuple(sorted({m.id for m in metrics})),
         "full same measured budget required")
    need(type(alternatives) is tuple and len(alternatives)==2 and
         all(type(a) is Alternative for a in alternatives) and
         tuple(a.kind for a in alternatives)==("repair","alternative"),"exact bounded two-option comparison")
    need(type(runtime) is Runtime and digest(runtime.source_sha256) and callable(runtime.oracle)
         and type(max_seconds) is int and 0 < max_seconds <= 3600,"unregistered oracle/timeout")
    return checks.canon({"protocol":PROTOCOL,"registration":registration.manifest_sha256,
           "job":grant.job_id,"original_head":initial.head,"original_manifest":initial.manifest_id,
           "rejection_binding":first.sha256,"rejected_audit":rejected_seal.sha256,
           "rejection_attestation":rejection_custody_ref.value(),
           "policy":grant.policy_sha256,"spec":grant.spec_sha256,"registry":grant.check_registry_sha256,
           "runtime_sha256":runtime.source_sha256,"budget_seconds":max_seconds,
           "metrics":[m.value() for m in metrics],"alternatives":[a.value() for a in alternatives]})


def _projection(initial, rejected, grant, alt, policy, spec):
    ids=dict(grant.files); mapped=rejected.candidate_map(); base=initial.candidate_map()
    need(set(mapped)==set(base),"creation/deletion or unsupported product inventory")
    edited=dict(alt.edits)
    need(set(edited)<=set(ids),"correction outside registered logical scope")
    bytes_map={}; total=0
    for name,(mode,blob) in sorted(mapped.items()):
        # Fixed immutable product view, not arbitrary filesystem or source import.
        need(mode in ("100644","100755"),"unsupported product mode")
        data=rejected.lookup("product",name,cap=proposal.MAX_FILE)
        need(oid(rejected.object_format,data)==blob,"projected blob mismatch")
        ref=next((r for k,r in edited.items() if ids[k]==name),None)
        if ref is not None:
            need(mode=="100644","executable correction unsupported")
            new=ref.load(rejected._store)
            need(new!=data,"no-op correction")
            data=new;mapped[name]=(mode,oid(rejected.object_format,new))
        total+=len(data);need(total<=MAX_INPUT,"projected input too large")
        bytes_map[name]=(mode,data)
    risk,changed=proposal.quality.risk_for(policy,spec,base,mapped)
    need(set(changed)<=set(ids.values()),"actual correction diff outside registered scope")
    first_risk,first_changed=proposal.quality.risk_for(policy,spec,base,rejected.candidate_map())
    need(set(first_changed)<=set(ids.values()),"first rejected diff outside registered scope")
    risk=max(first_risk,risk)
    proposal.quality.check_floor(spec,risk)
    identity=checks.sha(checks.canon([initial.manifest_id,rejected.manifest_id,sorted(mapped.items())]))
    return identity,risk,tuple((n,m,b) for n,(m,b) in bytes_map.items()),mapped


def _not_worse(value, bound, direction):
    return value<=bound if direction=="lower" else value>=bound


def verify_consumed_lineage(*,host,registration,grant,adapter,initial,first,journal,
                            rejected_ctx,rejected_seal,prebound,role_journal,fd,
                            rejection_custody_ref,authenticated_rejection_sha256):
    """Verify the same controller-owned terminal role journal and typed native custody.

    Must be called holding the existing task RoleJournal lock, after scheduler
    release. No substitute journal, digest-only attestation or role replay.
    """
    need(type(host) is controller.ProtectedController and host.registration is registration
         and host._lease is None and grant.worktree in host.tasks and
         grant.worktree in host.priors and grant.worktree in host.audit_records,
         "no same terminal owner controller/task custody")
    task=host.tasks[grant.worktree]
    need(task.adapter is adapter and task.registry==first.registry and
         task.initial_manifest==initial.manifest_id and role_journal.path==task.journal
         and journal.path==task.typed_journal and not checks._exists(fd,"active"),
         "foreign task journals or unresolved role")
    need(all(not role_journal.path.is_relative_to(p) and not p.is_relative_to(role_journal.path)
             for p in (adapter.broker.worker,adapter.broker.store.path,journal.path)),
         "role journal overlaps task/evidence")
    prior,after,facts,impl_key,impl_ctx,impl_seal=host.priors[grant.worktree]
    record=host.audit_records[grant.worktree]
    need(record["original_binding"] is first and record["typed_journal"] is journal and
         record["implementation_ctx"] is impl_ctx and record["implementation_seal"]==impl_seal and
         record["audit_ctx"] is rejected_ctx and record["audit_seal"]==rejected_seal and
         record["delivery"] is None and record.get("audit_prebind")==prebound,
         "missing exact consumed direct rejected audit record/prebind")
    rejected=first.snapshot
    need(impl_ctx.snapshot.manifest_id==initial.manifest_id and impl_ctx.role=="implement"
         and after.candidate_id==rejected.candidate_id and after.semantic_id==rejected.semantic_id
         and after.generation==rejected.generation and after.refs==rejected.refs and
         first.prior==prior,"original implementation observation lineage differs")
    impl_grants=[g for g in registration.grants if g.worktree==grant.worktree and g.role=="implement"]
    need(len(impl_grants)==1,"missing registered implementation")
    impl_grant=impl_grants[0]
    need(impl_grant.files==grant.files and impl_grant.task_pin_sha256==grant.task_pin_sha256 and
         (impl_grant.repository_sha256,impl_grant.policy_sha256,impl_grant.spec_sha256,impl_grant.check_registry_sha256)==
         (grant.repository_sha256,grant.policy_sha256,grant.spec_sha256,grant.check_registry_sha256)
         and impl_ctx.model==impl_grant.model and tuple(sorted((f.id,f.name) for f in impl_ctx.files))==grant.files,
         "foreign implementation scope")
    # Actual protected task pin, both original and current immutable views.
    pin="info/adl-task-pins/"+adapter.broker.own.name+"--"+grant.slug+".json"
    pinraw=rejected.lookup("common",pin)
    pinobj=proposal.quality.parse(pinraw)
    need(initial.lookup("common",pin)==pinraw and checks.sha(pinraw)==grant.task_pin_sha256
         and type(pinobj) is dict and (pinobj.get("worktree"),pinobj.get("branch"),pinobj.get("slug"))==
         (grant.worktree,rejected.branch,grant.slug),"stale/foreign protected task pin")
    impl=proposal.verify_plan(impl_ctx,impl_seal);audit=proposal.verify_plan(rejected_ctx,rejected_seal)
    need(impl["binding"]["effort"]==impl_grant.effort and audit["binding"]["effort"]==grant.effort,
         "foreign originating role effort")
    old=initial.candidate_map();new=rejected.candidate_map()
    edits=impl["plan"]
    need(set(old)==set(new) and {n for n in old if old[n]!=new[n]}=={e["name"] for e in edits},
         "actual first candidate differs from implementation proposal")
    for edit in edits:
        data=rejected._store.get(edit["new_blob"],edit["size"])
        need(new[edit["name"]]==("100644",oid(rejected.object_format,data)),
             "actual first candidate blob differs")
    def exact_role_pointer(ctx,role,seal,ref):
        view=ctx.snapshot
        key=checks.sha(checks.canon([view.tree_path,view.slug,view.phase,view.round]))
        expected=checks.canon({"protocol":controller.PROTOCOL,"kind":"role-reserved","job":role.job_id,
                "manifest":view.manifest_id,"generation":view.generation,"launch":view.launch,
                "round":view.round,"phase":view.phase,"binding":checks.sha(ctx.binding_bytes)})
        for name in ("phase-"+key,"launch-"+view.launch):
            need(checks.Journal._read(role_journal,fd,name)==expected,"missing exact consumed role reservation")
        need(type(ref) is checks.Ref and checks.Journal._read(role_journal,fd,"result-"+key)==checks.canon(ref.value()),
             "missing/foreign consumed role result pointer")
        return key,checks.sealed_value(rejected._store,ref)
    ik,ir=exact_role_pointer(impl_ctx,impl_grant,impl_seal,prior)
    ak,ar=exact_role_pointer(rejected_ctx,grant,rejected_seal,record["observation"])
    need(ik==impl_key and ir["protocol"]==controller.PROTOCOL and ir["kind"]=="implementation-observation"
         and ir["candidate"]==rejected.candidate_id and ir["semantic"]==rejected.semantic_id
         and ir["manifest"]==after.manifest_id and ir["generation"]==rejected.generation
         and ir["head"]==rejected.head and ir["refs"]==checks.sha(checks.canon(rejected.refs))
         and ir["proposal"]==impl_seal.sha256 and ir["session"]==impl["session"]
         and ir["facts"]==[[i,p,r.value(),e] for i,p,r,e in facts]
         and ir["authority"] is False and ir["closure"] is False,
         "first consumed implementation result mismatch")
    need(ar["protocol"]==controller.PROTOCOL and ar["kind"]=="independent-audit-observation"
         and ar["prior"]==prior.value() and ar["delivery"] is None and ar["candidate"]==rejected.candidate_id
         and ar["semantic"]==rejected.semantic_id and ar["initial_proposal"]==ar["proposal"]==rejected_seal.sha256
         and ar["initial_session"]==ar["session"]==audit["session"] and ar["verdict"]=="remediation_needed"
         and ar["machine_all_pass"] is False and ar["consistent_pass"] is False
         and ar["authority"] is False and ar["closure"] is False,
         "actual terminal rejected result mismatch")
    # Exact authenticated object, not a model claim or loose SHA. The protected
    # external host remains responsible for genuine native process custody.
    need(type(rejection_custody_ref) is checks.Ref and rejection_custody_ref.sha256==authenticated_rejection_sha256,
         "missing independently authenticated typed native custody")
    custody=checks.sealed_value(rejected._store,rejection_custody_ref)
    def role_row(role,ctx,plan,seal,result_ref,prebind):
        return {"provider":role.provider,"model":role.model,"effort":role.effort,
                "launch":ctx.snapshot.launch,"session_sha256":checks.sha(plan["session"].encode()),
                "stream_sha256":plan["stream_sha256"],"prompt_sha256":ctx.payload_sha256,
                "seal":seal.sha256,"role_result":result_ref.value(),"prebound":prebind.value() if prebind else None}
    expected={"protocol":PROTOCOL,"kind":"host-qualified-first-rejection-custody",
              "registration":registration.manifest_sha256,"repository":grant.repository_sha256,
              "task_pin":grant.task_pin_sha256,"initial":initial.manifest_id,"binding":first.sha256,
              "implementation":role_row(impl_grant,impl_ctx,impl,impl_seal,prior,None),
              "rejected_audit":role_row(grant,rejected_ctx,audit,rejected_seal,record["observation"],prebound),
              "custody_complete":True,"owed_checks":[]}
    need(rejection_custody_ref.load(rejected._store)==checks.canon(expected) and impl["session"]!=audit["session"] and
         impl_ctx.snapshot.launch!=rejected_ctx.snapshot.launch,
         "foreign or non-independent typed native custody")
    return {i:(passed,ref,execution) for i,passed,ref,execution in facts},prior,record["observation"]


def compare_after_rejection(*,host,registration,grant,adapter,initial,first,journal,
                            rejected_ctx,rejected_seal,previous_audit_prebind,
                            authenticated_rejection_sha256,rejection_custody_ref,runtime,metrics,alternatives,
                            role_journal,owner_plan_pin,max_seconds):
    """One host-only comparison. Requires authenticated actual first audit/custody externally.

    Returns an immutable decision Ref and selected candidate map/bytes refs only.
    Controller must independently verify/apply selected bytes in round 2 and
    gather fresh actual audit/receipts against its actual final candidate.
    """
    from delegate import protected_capability as capability
    need(type(registration) is capability.Registration and grant in registration.grants
         and grant.role=="audit" and type(first) is checks.Binding and
         type(journal) is checks.Journal and type(role_journal) is controller.RoleJournal,
         "unregistered structural task/controller")
    first.require_current(adapter);rejected=first.snapshot
    initial.verify(phase="before_implement")
    need(initial.round==rejected.round==1 and initial._store==rejected._store and
         (initial.tree_path,initial.slug,initial.branch,initial.head,initial.refs,initial.generation)==
         (rejected.tree_path,rejected.slug,rejected.branch,rejected.head,rejected.refs,rejected.generation)
         and rejected.tree_path==grant.worktree and rejected.slug==grant.slug and
         controller.repo_identity(adapter)==grant.repository_sha256 and
         first.registry.ref.sha256==grant.check_registry_sha256,
         "foreign first rejection lineage")
    need(rejected_ctx.snapshot.manifest_id==rejected.manifest_id and rejected_ctx.role=="audit"
         and rejected_ctx.model==grant.model and grant.provider=="claude" and grant.effort=="medium"
         and tuple(sorted((f.id,f.name) for f in rejected_ctx.files))==grant.files,
         "foreign rejected role context")
    checks.verify_prebound_inference(rejected_ctx,first,previous_audit_prebind)
    observed=proposal.verify_plan(rejected_ctx,rejected_seal)
    need(observed["plan"]["verdict"]=="remediation_needed","only actual terminal rejection qualifies")
    # This digest is an externally authenticated host attestation, not a hash of
    # arbitrary model text. Bind exact native proposal and original typed ledger.
    need(digest(authenticated_rejection_sha256),"missing independently authenticated rejection")
    value=first.value
    need(value["policy_sha256"]==grant.policy_sha256 and value["spec_sha256"]==grant.spec_sha256,
         "changed policy/acceptance")
    rawp=rejected.lookup("product","ADL_POLICY.json")
    raws=rejected.lookup("protocol",".agent-delivery/dispatch/"+grant.slug+".quality.json")
    need(initial.lookup("product","ADL_POLICY.json")==rawp and
         initial.lookup("protocol",".agent-delivery/dispatch/"+grant.slug+".quality.json")==raws
         and checks.sha(rawp)==grant.policy_sha256 and checks.sha(raws)==grant.spec_sha256,
         "original policy or spec changed")
    policy=proposal.quality.policy_from(rawp);spec=proposal.quality.dispatch_from(raws,grant.policy_sha256)
    # At most one correction, even if a policy allowed two.
    need(spec["risk"]=="R3" and policy["max_remediation_rounds"]>=1,"R3 remediation not registered")
    cases={c["id"]:c for c in spec["cases"]};first.registry.verify(rejected._store,cases)
    need(set(cases)=={c.id for c in first.registry.checks},"registry misses required cases")
    raw=plan_bytes(registration,grant,first,initial,rejected_seal,metrics,alternatives,runtime,max_seconds,authenticated_rejection_sha256,rejection_custody_ref)
    need(checks.sha(raw)==owner_plan_pin,"owner comparison plan pin mismatch")
    # Source identity is not execution/custody authority; controller separately
    # verifies runtime hook and its registered semantics before running.
    source=Path(inspect.getsourcefile(runtime.oracle) or "").resolve(strict=True)
    data,_,_=safe.read_regular(source,root=source.parent,cap=1_000_000)
    need(checks.sha(data)==runtime.source_sha256 and
         all(c.executor_sha256==runtime.source_sha256 for c in first.registry.checks),
         "foreign registered oracle source")
    with journal.lock(first) as fd:
        first.require_current(adapter)
        actual={};artifacts={}
        for case in sorted(cases):
            ptr=journal._pointer(fd,journal._name(first,"observed")+"-"+case)
            obs=checks.verify_observation(first,case,ptr)
            need(any(e.case==case and e.sha256==obs["artifact"]["sha256"] and e.size==obs["artifact"]["size"] for e in rejected_ctx.evidence),"rejected audit did not receive exact actual case evidence")
            actual[case]=(obs["observed_pass"],ptr.value());artifacts[case]=obs["artifact"],obs["execution_id"]
        failed={k for k,(passed,_) in actual.items() if not passed}
        need(failed and all(f["case"] in failed and any(e.id==f["evidence_id"] and e.case==f["case"] and
              e.sha256==artifacts[f["case"]][0]["sha256"] and e.size==artifacts[f["case"]][0]["size"]
              for e in rejected_ctx.evidence) for f in observed["plan"]["findings"]),
             "finding evidence ID is not exact failed registered artifact")
    for m in metrics:
        datum=checks.sealed_value(rejected._store,m.baseline_evidence)
        need(datum=={"protocol":PROTOCOL,"kind":"registered-baseline","initial":initial.manifest_id,
                     "policy":grant.policy_sha256,"spec":grant.spec_sha256,
                     "registry":grant.check_registry_sha256,"oracle":runtime.source_sha256,
                     "metric":m.id,"unit":m.unit,"value":m.baseline},
             "baseline observation missing or mismatched")
    with role_journal.lock() as fd:
        first.require_current(adapter)
        facts,impl_ref,audit_ref=verify_consumed_lineage(host=host,registration=registration,grant=grant,adapter=adapter,
            initial=initial,first=first,journal=journal,rejected_ctx=rejected_ctx,rejected_seal=rejected_seal,
            prebound=previous_audit_prebind,role_journal=role_journal,fd=fd,rejection_custody_ref=rejection_custody_ref,
            authenticated_rejection_sha256=authenticated_rejection_sha256)
        need(set(facts)==set(actual) and all(facts[k][0]==actual[k][0] and facts[k][1].value()==artifacts[k][0]
             and facts[k][2]==artifacts[k][1] for k in actual),"typed ledger differs from consumed implementation facts")
        # Stable task lineage, not launch/round or proposed candidate: no reset.
        key=checks.sha(checks.canon([grant.repository_sha256,grant.worktree,grant.slug,initial.head]))
        checks._new(fd,"structural-once-"+key,checks.canon({"plan":owner_plan_pin,
                    "first":first.sha256,"rejection_attestation":authenticated_rejection_sha256}))
        start=time.monotonic();options={}
        for alt in alternatives:
            identity,risk,payload,mapped=_projection(initial,rejected,grant,alt,policy,spec)
            remaining=max_seconds-(time.monotonic()-start)
            need(remaining>0,"structural budget consumed")
            # Hook is bounded independent trusted infrastructure; no model or
            # arbitrary provider program launched by this comparison.
            res=runtime.oracle(identity,payload,tuple(sorted(cases)),tuple(metrics),remaining)
            need(time.monotonic()-start<=max_seconds and type(res) is OracleObservation
                 and res.projection_sha256==identity and res.custody_complete is True,
                 "unknown oracle execution/custody or deadline")
            need(type(res.cases) is tuple and type(res.metrics) is tuple and
                 len(res.cases)==len(cases) and len(res.metrics)==len(metrics),
                 "unknown or incomplete observed cases/budgets")
            def receipt(rows,keys,case):
                out={}
                for k,v,b in rows:
                    need(k in keys and k not in out and (type(v) is bool if case else number(v))
                         and type(b) is bytes and 0<len(b)<=checks.MAX,"invalid actual observation")
                    ref=checks.Ref(rejected._store.put(b),len(b))
                    out[k]={"value":v,"artifact":ref.value()}
                need(set(out)==keys,"missing comparative observations")
                return out
            rows=receipt(res.cases,set(cases),True);measure=receipt(res.metrics,{m.id for m in metrics},False)
            first.require_current(adapter)
            options[alt.kind]={"projection":identity,"risk":proposal.quality.TIERS[risk],
                               "cases":rows,"metrics":measure,"map":mapped,"edits":alt.value()["edits"]}
        def viable(row):
            return all(x["value"] is True for x in row["cases"].values()) and all(
                _not_worse(row["metrics"][m.id]["value"],bound,m.direction)
                for m in metrics for bound in (m.baseline,m.limit))
        repair,alternate=options["repair"],options["alternative"]
        need(repair["projection"]!=alternate["projection"],"duplicate alternatives")
        choice="hold"
        if viable(repair):choice="repair"
        if viable(alternate) and (choice=="hold" or all(
            _not_worse(alternate["metrics"][m.id]["value"],repair["metrics"][m.id]["value"],m.direction)
            for m in metrics)):
            # A tie prefers minimal repair; alternatives must offer a real
            # measured improvement if repair is already viable.
            if choice=="hold" or any(alternate["metrics"][m.id]["value"]!=repair["metrics"][m.id]["value"] for m in metrics):
                choice="alternative"
        first.require_current(adapter)
        result=checks.seal(rejected._store,{"protocol":PROTOCOL,"kind":"observed-comparison",
                "owner_plan":owner_plan_pin,"initial":initial.manifest_id,
                "rejected":rejected.manifest_id,"rejection":rejection_custody_ref.value(),"implementation_result":impl_ref.value(),"rejected_result":audit_ref.value(),
                "binding":first.sha256,"policy":grant.policy_sha256,"spec":grant.spec_sha256,
                "registry":first.registry.ref.value(),"original_observations":actual,
                "options":options,"selected":choice,"elapsed_ns":int((time.monotonic()-start)*1e9),
                "authority":False,"applied":False,"closure":False})
        checks._new(fd,"structural-result-"+key,checks.canon(result.value()))
        return result
