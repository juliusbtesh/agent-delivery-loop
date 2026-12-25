"""Staged synthetic role/phase manifest adapter. NOT wired into launcher or bridge.

Demonstrates phase-aware immutable view and explicit expected host-owned
protected generations. No writer authority, real role, closure credit or
permission capability; staged source only pending cohesive integration design.
"""
from dataclasses import dataclass
from pathlib import Path
import re
from read_broker import ReadBroker, Spec, SnapshotFailure, need, relative, sha, canon

PHASES={'before_implement','after_implement','before_audit','after_audit_accepted','after_audit_rejected','after_audit_unverified'}

@dataclass(frozen=True)
class RoleProfile:
    slug:str
    branch:str
    launch:str
    phase:str
    round:int
    quality_opt_in:bool
    structural:bool=False
    artifacts:tuple[str,...]=()
    summary_deletion_verified:bool=False

    def __post_init__(self):
        need(type(self.slug) is str and re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,95}',self.slug),'Unsafe','invalid slug')
        need(type(self.branch) is str and re.fullmatch('feature/[A-Za-z0-9][A-Za-z0-9._-]{0,95}',self.branch),'Unsafe','invalid branch')
        need(type(self.launch) is str and re.fullmatch('[a-f0-9]{32}',self.launch) and self.phase in PHASES and type(self.round) is int and 1<=self.round<=2,'Unsafe','unknown phase identity')
        need(type(self.quality_opt_in) is bool and type(self.structural) is bool and type(self.summary_deletion_verified) is bool,'Unsafe','unknown policy or role flags')
        need(not self.structural or self.quality_opt_in,'Unsafe','structural profile requires quality')
        need(not self.summary_deletion_verified or (self.phase=='after_audit_rejected' or self.phase=='before_implement' and self.round==2),'Unsafe','summary deletion is only a verified rejected audit transition or its next correction')
        need(type(self.artifacts) is tuple and len(self.artifacts)<=64 and len(set(self.artifacts))==len(self.artifacts),'Unsafe','invalid host artifact allowlist')
        for name in self.artifacts:
            need(relative(name)==name and '/' not in name and name not in ('receipts.json','remediation-measurements.json'),'Unsafe','unexpected artifact name')
        need(not self.artifacts or self.quality_opt_in and self.phase=='after_audit_accepted','Unsafe','artifact inventory only for accepted quality audit')

    def specs(self):
        prefix='.agent-delivery/dispatch/'+self.slug
        # Round 1 implementation starts without summary. A round2 pre-implement
        # may follow actual rejected audit deletion; accepted/post-implementation
        # and pre-audit always require current handoff. Rejection absence is only
        # admitted with explicit *verified* host decision, not role prose.
        summary_required=self.phase in ('after_implement','before_audit','after_audit_accepted','after_audit_unverified') or (
            self.phase=='after_audit_rejected' and not self.summary_deletion_verified) or (self.phase=='before_implement' and self.round==2 and not self.summary_deletion_verified)
        audit_required=self.phase.startswith('after_audit_') or self.round==2 and self.phase=='before_implement'
        rules=[Spec(prefix+'.md',True),Spec(prefix+'.summary.md',summary_required),
               Spec(prefix+'.audit.md',audit_required),Spec(prefix+'.quality.json',self.quality_opt_in,forbidden=not self.quality_opt_in)]
        if self.phase=='after_audit_accepted' and self.quality_opt_in:
            base=prefix+'.quality-evidence/'+self.launch+'/'
            rules.append(Spec(base+'receipts.json',True))
            if self.structural:rules.append(Spec(base+'remediation-measurements.json',True))
            rules.extend(Spec(base+name,True) for name in self.artifacts)
        return tuple(rules)

@dataclass(frozen=True)
class GenerationDelta:
    """Exact expected host write declaration; does not perform or authorize it."""
    name:str
    before_sha:str|None
    after_sha:str|None

    def __post_init__(self):
        need(relative(self.name)==self.name and self.name.startswith('info/adl-task-pins/'),'Unsafe','only scoped coordinator protocol metadata')
        for h in (self.before_sha,self.after_sha):
            need(h is None or type(h) is str and re.fullmatch('[a-f0-9]{64}',h),'Unsafe','invalid declared generation digest')
        need(self.before_sha!=self.after_sha,'Unsafe','no-op generation delta')

class StagedRoleAdapter:
    """Owner-created synthetic adapter; no actual worker privilege separation.

    Changing profile/generation is an explicit trusted-controller API, not
    automatic launcher authority. Legacy readers may NOT fall through to this
    prototype unless every consumer and writer generation is migrated.
    """
    def __init__(self,worker,tree,common,own,store,profile,*,limits=None):
        need(profile.phase=='before_implement' and profile.round==1,'Unsafe','staged adapter starts one ordinary implementation task')
        self.profile=profile
        kw={} if limits is None else {'limits':limits}
        self.broker=ReadBroker(worker,tree,common,own,store,slug=profile.slug,branch=profile.branch,protocol=profile.specs(),**kw)
        self.broker.bootstrap_trusted_synthetic()
        self.generation=0
        self._host_generation_digest=self._generation_id()

    def _generation_id(self):
        protected=self.broker.trusted_protected
        entries=[(k[0],k[1],*v) for k,v in sorted(protected.items())]
        return sha(canon({'generation':self.generation,'protected':entries}))

    @property
    def generation_id(self):return self._host_generation_digest

    def use_profile(self,profile):
        old=self.profile
        need((profile.slug,profile.branch,profile.quality_opt_in)==(old.slug,old.branch,old.quality_opt_in),'Changed','foreign task, branch or policy')
        successors={'before_implement':{'after_implement'},'after_implement':{'before_audit'},
                    'before_audit':{'after_audit_accepted','after_audit_rejected','after_audit_unverified'},
                    'after_audit_rejected':{'before_implement'}}
        need(profile.phase in successors.get(old.phase,set()),'Changed','invalid role phase transition')
        next_round=old.round+(1 if old.phase=='after_audit_rejected' else 0)
        need(profile.round==next_round,'Changed','invalid receipt round')
        same_launch=old.phase in ('before_implement','before_audit')
        need((profile.launch==old.launch)==same_launch,'Changed','stale or foreign role launch')
        need(old.phase=='after_audit_rejected' or profile.structural==old.structural,'Changed','unapproved structural mode change')
        if old.phase=='after_audit_rejected':
            need(profile.summary_deletion_verified==old.summary_deletion_verified,'Changed','summary deletion provenance changed')
        self.profile=profile
        self.broker.protocol=profile.specs()
    def _stage_check_continuation(self, profile, previous):
        # Trusted host-side observation only, reserved by check_request's
        # single-writer journal before calling. Does not launch or authenticate
        # an auditor, grant native authority, or change the ordinary phase API.
        from read_broker import Snapshot
        old=self.profile
        need(isinstance(previous,Snapshot) and isinstance(profile,RoleProfile) and
             old.phase==profile.phase=='before_audit' and profile.launch!=old.launch and
             all(getattr(old,key)==getattr(profile,key) for key in
                 ('slug','branch','phase','round','quality_opt_in','structural','artifacts','summary_deletion_verified')),
             'Changed','invalid fresh staged check continuation')
        current=self.capture()
        previous.verify(phase='before_audit',launch=old.launch)
        need(current.manifest_id==previous.manifest_id and current._store==previous._store and
             current.generation==previous.generation,'Changed','stale check continuation source')
        self.profile=profile
        self.broker.protocol=profile.specs()
        fresh=self.capture()
        need(fresh.semantic_id==previous.semantic_id and fresh.candidate_id==previous.candidate_id and
             fresh.generation==previous.generation and fresh.refs==previous.refs and
             fresh.head==previous.head,'Changed','check continuation changes reviewed source')
        return fresh

    def capture(self,*,include_commit=False):
        return self.broker.capture(launch=self.profile.launch,phase=self.profile.phase,
                                   round=self.profile.round,include_commit=include_commit,generation=self.generation_id)

    def advance_declared_generation(self,deltas,*,previous_generation):
        """Observe already-done trusted synthetic coordinator writes exactly.
        No filesystem write here. Root-owned sidecar storage and caller
        authentication remain integration prerequisites, not inferred.
        """
        need(previous_generation==self.generation_id,'Changed','stale protected generation')
        need(type(deltas) is tuple and all(isinstance(x,GenerationDelta) for x in deltas) and len({x.name for x in deltas})==len(deltas),'Unsafe','invalid declared host delta')
        self.broker.scan(self.broker.tree,product=True)
        scan=self.broker.scan(self.broker.common)
        now=self.broker.identity(self.broker.protected(scan));old=self.broker.trusted_protected
        expected=dict(old)
        for d in deltas:
            # Exact current task pin namespace, not arbitrary cross-task records.
            basename=f'{self.broker.own.name}--{self.profile.slug}.json'
            root='info/adl-task-pins/'+basename
            need(d.name==root or d.name in {root+'.round',root+'.closure',root+'.pending'} or
                 re.fullmatch(re.escape(root)+r'\.transitions/[a-f0-9]{64}',d.name) is not None or
                 re.fullmatch(re.escape(root)+r'\.remediation-[12]\.json(?:\.evidence/[a-f0-9]{64})?',d.name) is not None,
                 'Unsafe','foreign or unknown protocol generation path')
            key=('common',d.name)
            before=old.get(key);after=now.get(key)
            need((before[2] if before is not None else None)==d.before_sha and
                 (after[2] if after is not None else None)==d.after_sha,'Changed','host delta bytes not exact')
            if d.after_sha is None:
                need(after is None,'Changed','unexpected protected deletion type')
                expected.pop(key,None)
            else:
                need(after==('bytes','100644',d.after_sha),'Unsafe','unexpected protocol mode/type')
                expected[key]=after
            # Only the exact declared parent directories may be created, none
            # can disappear implicitly; root caller must include all file deltas.
            p=Path(d.name).parent
            while str(p).startswith('info/adl-task-pins'):
                k=('common',str(p))
                if k not in expected:
                    need(now.get(k)==('directory','040000',None),'Changed','unexpected generation directory')
                    expected[k]=now[k]
                p=p.parent
        need(now==expected,'Changed','undeclared protected generation change')
        self.broker.trusted_protected=now
        self.generation+=1
        self._host_generation_digest=self._generation_id()
        return self.generation_id

    @staticmethod
    def legacy_projection(view):
        """Candidate map and bytes-only projection; no raw worker reread fallback."""
        view.verify()
        summary=[x for x in view.entries if x.root=='protocol' and x.name.endswith('.summary.md')]
        return {'candidate':view.candidate_id if len(summary)==1 and summary[0].kind!='missing' else None,'product_map':view.candidate_map(),'manifest':view.manifest_id,
                'launch':view.launch,'phase':view.phase,'generation':view.generation,'authority':False}

    @staticmethod
    def compare_rejected_audit(before,after):
        """Diagnostic no-commit audit invariants; not transition or verdict authority."""
        before.verify(phase='before_audit');after.verify(phase='after_audit_rejected',launch=before.launch)
        need((before.tree_path,before.branch,before.slug,before.round,before.generation)==(after.tree_path,after.branch,after.slug,after.round,after.generation),'Changed','foreign or changed audit generation')
        need(before.head==after.head and before.refs==after.refs and before.candidate_map()==after.candidate_map()
             and before.protected_map()==after.protected_map(),'Changed','audit changed reviewed product, refs or protected state')
        prefix='.agent-delivery/dispatch/'+before.slug
        spec=lambda v:[x for x in v.entries if x.root=='protocol' and x.name==prefix+'.quality.json']
        need(spec(before)==spec(after),'Changed','audit changed pinned acceptance spec')
        return {'status':'synthetic-rejected-audit-invariant-match','authority':False,'audited_credit':False}
