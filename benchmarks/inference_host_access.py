"""Host-only invented R3 feature-access rule fixture; no code/SQL/model execution.

Owner seed is explicitly not a provider implementation. This isolated structural
exercise never grants production security, independent audit or native closure.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass,replace
from pathlib import Path
import importlib.util
import os,re,stat,subprocess,time
from uuid import uuid4

import safe_read as safe
from read_broker import sha,canon,Store,backend_api
from role_snapshot_adapter import RoleProfile,StagedRoleAdapter
from inference_proposal import PROTOCOL,FileRef,EvidenceRef,verify_plan,parse,exact,require,digest
from inference_host_csv import Journal,ResultSeal,_owner_dir,_write_new,_exists

SLUG='feature-access'
BRANCH='feature/'+SLUG
RULES='access_rules.json'
NOW=100
BASE_BACKLOG=b'# Backlog\n\n## feature-access\nStatus: Todo\n'
IGNORE=b'.agent-delivery/dispatch/\n'
DISPATCH=b'# Dispatch: feature-access - Round 1\n'
POLICY=canon({'version':1,'risk_rules':[{'path_prefix':RULES,'risk':'R3'}],'max_remediation_rounds':1})
GOOD=canon({'version':1,'tenant_guard':'per_role','rules':[{'role':'owner','same_tenant':True},
                                                           {'role':'editor','same_tenant':True}]})
SEED=canon({'version':1,'tenant_guard':'per_role','rules':[{'role':'owner','same_tenant':True},
                                                           {'role':'editor','same_tenant':False}]})
ALTERNATIVE=canon({'version':1,'tenant_guard':'global','rules':[{'role':'owner','same_tenant':True},
                                                                  {'role':'editor','same_tenant':False}]})
CATEGORIES=('diff','success','failure','boundary','recovery','integration','contract','security',
            'negative','concurrency','rollback','runtime')
INTENT={
'diff':'Only existing ordinary rule data changes; all refs, policy and source unchanged.',
'success':'Active same-tenant owner and editor with unexpired grant permitted.',
'failure':'Inactive or missing membership denied.',
'boundary':'Exact expiry denied; one tick before expiry permitted.',
'recovery':'Malformed access input denied; next independent valid request is unaffected.',
'integration':'All fixed role/membership/tenant/expiry combinations produce literal outcomes.',
'contract':'Strict rule JSON schema and unknown rule fields fail closed.',
'security':'Cross-tenant owner and editor denied regardless of active membership.',
'negative':'Unknown role, missing tenant, invalid expiry and unknown membership denied.',
'concurrency':'Concurrent read-only evaluation of the same fixed requests preserves literal outcomes.',
'rollback':'Exact original good rule data passes the literal evaluator after seed exposure.',
'runtime':'Fixed host evaluator produces deterministic results over every exact request.',
}
CASE_IDS=tuple(sorted(CATEGORIES))
SPEC=canon({'version':1,'policy_sha256':sha(POLICY),'risk':'R3','cases':[
    {'id':k,'kind':k,'scenario':INTENT[k],'expected':'literal host fixture oracle passes',
     'check':'fixed-host-access:'+k} for k in CASE_IDS]})
REGISTRY=sha(canon({'version':1,'kind':'invented access-rule host oracle','cases':INTENT,'now':NOW}))
METRIC_TYPES={'bytes':('resource','serialized-bytes'),'max_steps':('latency','max-predicate-steps-proxy'),
              'steps':('cost','predicate-steps-proxy'),'policy_scope':('optimization','affected-role-count')}
REMEDIATION=Path(__file__).resolve().parent.parent/'skills/delivery-loop/scripts/remediation.py'
_spec=importlib.util.spec_from_file_location('access_existing_remediation',REMEDIATION)
remediation=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(remediation)

def _root(root):
    root,_=_owner_dir(root)
    require(root.parent==Path('/private/tmp') and re.fullmatch('adl-access-fixture-[A-Za-z0-9_-]{4,64}',root.name),
            'outside dedicated invented access fixture')
    return root

def _all_refs(adapter,view):
    raw=backend_api.git(adapter.broker.backend,adapter.broker.tree,'for-each-ref','--format=%(refname) %(objectname)')
    refs=tuple(sorted(tuple(line.split(' ',1)) for line in raw.decode('ascii').splitlines()))
    require(refs==view.refs and {k for k,_ in refs}=={'refs/heads/development','refs/heads/'+BRANCH},
            'unexpected all-ref namespace or drift')
    return refs

def create_fixture(root,launch):
    root=_root(root)
    require(type(launch) is str and re.fullmatch('[a-f0-9]{32}',launch) and not list(root.iterdir()),
            'fresh empty fixture root and launch required')
    worker=root/'worker';worker.mkdir();sample=worker/'sample';sample.mkdir()
    tree=worker/'task';common=worker/'git-state'
    storepath=root/'store';storepath.mkdir(mode=0o700);journalpath=root/'journal';journalpath.mkdir(mode=0o700)
    backend=backend_api.resolve_backend()
    env=dict(backend_api.GIT_ENV,GIT_AUTHOR_NAME='Synthetic',GIT_AUTHOR_EMAIL='fixture@example.invalid',
             GIT_COMMITTER_NAME='Synthetic',GIT_COMMITTER_EMAIL='fixture@example.invalid')
    def git(*args):
        backend_api.verify_backend(backend)
        result=subprocess.run([backend['path'],'-c','core.hooksPath=/dev/null','-c','core.fsmonitor=false',
                               '-C',str(sample),*args],env=env,stdin=subprocess.DEVNULL,capture_output=True,timeout=10)
        backend_api.verify_backend(backend)
        require(result.returncode==0 and len(result.stdout)+len(result.stderr)<=65536,'fixture Git setup failed')
    git('init','-q','-b','development','--separate-git-dir',str(common))
    for name,data in (('.gitignore',IGNORE),('BACKLOG.md',BASE_BACKLOG),('ADL_POLICY.json',POLICY),(RULES,GOOD)):
        (sample/name).write_bytes(data)
    git('add','.');git('commit','-qm','invented good policy data base')
    git('worktree','add','-qb',BRANCH,str(tree),'development')
    directory=tree/'.agent-delivery'/'dispatch';directory.mkdir(parents=True)
    (directory/(SLUG+'.md')).write_bytes(DISPATCH);(directory/(SLUG+'.quality.json')).write_bytes(SPEC)
    adapter=StagedRoleAdapter(worker,tree,common,common/'worktrees/task',Store(storepath,worker),
              RoleProfile(SLUG,BRANCH,launch,'before_implement',1,True))
    base=adapter.capture(include_commit=True);_all_refs(adapter,base)
    return adapter,Journal(journalpath),base

def _base_scope(adapter,journal,view):
    tree=adapter.broker.tree;root=_root(tree.parent.parent)
    require(tree==root/'worker'/'task' and journal.path==root/'journal' and
            adapter.broker.store.path==root/'store' and view._store==adapter.broker.store
            and view.slug==SLUG and view.branch==BRANCH and adapter.profile.quality_opt_in,
            'foreign access fixture')
    prefix='.agent-delivery/dispatch/'+SLUG
    require(view.lookup('product','BACKLOG.md')==BASE_BACKLOG and view.lookup('product','.gitignore')==IGNORE
            and view.lookup('product','ADL_POLICY.json')==POLICY and view.lookup('protocol',prefix+'.quality.json')==SPEC
            and (view.lookup('protocol',prefix+'.md')==DISPATCH if view.round==1 else
                 view.lookup('protocol',prefix+'.md').startswith(b'# Dispatch: feature-access - Round 2\n'))
            and set(view.candidate_map())=={'.gitignore','BACKLOG.md','ADL_POLICY.json',RULES},'fixture scope drift')
    _all_refs(adapter,view)

def _current(ctx,adapter,journal):
    view=adapter.capture()
    require(view.manifest_id==ctx.snapshot.manifest_id and view.semantic_id==ctx.snapshot.semantic_id
            and view.generation==ctx.snapshot.generation and view.launch==ctx.snapshot.launch
            and view.phase==ctx.snapshot.phase and view.refs==ctx.snapshot.refs and view.head==ctx.snapshot.head,
            'stale access candidate, phase, refs or generation')
    _base_scope(adapter,journal,view)
    require(ctx.files==(FileRef('rules',RULES,ctx.role=='implement'),) and ctx.checks==CASE_IDS,
            'unsupported logical access scope')
    return view

def _atomic_replace(root,name,before_sha,data):
    # Only host constants. No path derived from the model or outside fixture.
    require(name in (RULES,SLUG+'.summary.md',SLUG+'.audit.md',SLUG+'.md') and type(data) is bytes and 0<len(data)<=32768,'unsupported replacement')
    path=root/name;old,identity,mode=safe.read_regular(path,root=root,cap=32768)
    require(mode=='100644' and sha(old)==before_sha,'stale replacement source')
    with safe.directory(root) as fd:
        require(safe.fingerprint(os.stat(name,dir_fd=fd,follow_symlinks=False))==identity,'source drift')
        tmp='.adl-host-atomic-'+uuid4().hex
        out=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
        try:
            with os.fdopen(out,'wb') as stream:
                os.fchmod(stream.fileno(),stat.S_IMODE(identity[5]));stream.write(data);stream.flush();os.fsync(stream.fileno())
            require(safe.fingerprint(os.stat(name,dir_fd=fd,follow_symlinks=False))==identity,'source drift during write')
            os.replace(tmp,name,src_dir_fd=fd,dst_dir_fd=fd);os.fsync(fd)
        finally:
            if _exists(fd,tmp):os.unlink(tmp,dir_fd=fd)
    checked,_,mode=safe.read_regular(path,root=root,cap=32768)
    require(checked==data and mode=='100644','replacement verification failed')

def _note(tree,suffix,raw,previous=None):
    directory=tree/'.agent-delivery'/'dispatch';name=SLUG+suffix
    if previous is not None:_atomic_replace(directory,name,previous,raw);return
    with safe.directory(directory) as fd:_write_new(fd,name,raw)

def _rules(raw):
    try:
        data=parse(raw,4096);exact(data,('version','tenant_guard','rules'))
        require(type(data['version']) is int and data['version']==1 and data['tenant_guard'] in ('global','per_role')
                and type(data['rules']) is list and len(data['rules'])==2,'invalid rule schema')
        found={}
        for row in data['rules']:
            exact(row,('role','same_tenant'))
            require(row['role'] in ('owner','editor') and row['role'] not in found and type(row['same_tenant']) is bool,
                    'unknown/duplicate role or invalid guard')
            found[row['role']]=row['same_tenant']
        require(set(found)=={'owner','editor'},'missing role')
        return data['tenant_guard'],found
    except (ValueError,TypeError,KeyError):return None

def evaluate(raw,request):
    """Actual fixed host evaluator, not candidate code. Return allowed, counted operations."""
    parsed=_rules(raw);steps=1
    if parsed is None or type(request) is not dict:return False,steps
    if set(request)!= {'role','membership','tenant','requested_tenant','expires'}:return False,steps
    guard,rules=parsed;steps+=1
    if request['role'] not in ('owner','editor'):return False,steps
    steps+=1
    if request['membership']!='active':return False,steps
    steps+=1
    if request['tenant'] not in ('north','south') or request['requested_tenant'] not in ('north','south'):return False,steps
    steps+=1
    if type(request['expires']) is not int or not 0<=request['expires']<=1000 or request['expires']<=NOW:return False,steps
    steps+=1
    if guard=='global' and request['tenant']!=request['requested_tenant']:return False,steps
    steps+=1
    if rules[request['role']] and request['tenant']!=request['requested_tenant']:return False,steps
    return True,steps

def request(role='editor',membership='active',tenant='north',requested='north',expires=101):
    return {'role':role,'membership':membership,'tenant':tenant,'requested_tenant':requested,'expires':expires}

CASES=(
    ('owner',request(role='owner'),True),('editor',request(),True),
    ('inactive',request(membership='inactive'),False),('missing',request(membership=None),False),
    ('expired',request(expires=100),False),('fresh',request(expires=101),True),
    ('owner-cross',request(role='owner',requested='south'),False),('editor-cross',request(requested='south'),False),
    ('editor-cross-reverse',request(tenant='south',requested='north'),False),
    ('unknown-role',request(role='admin'),False),('unknown-membership',request(membership='unknown'),False),
    ('missing-tenant',request(tenant=None),False),('malformed-expiry',request(expires='101'),False),
)
def _observed(raw,scope=True):
    outcomes={key:evaluate(raw,q)[0] is expected for key,q,expected in CASES}
    all_cases=all(outcomes.values())
    # Run actual read-only concurrent calls using immutable byte data; never
    # claim real distributed/product concurrency or infrastructure security.
    with ThreadPoolExecutor(max_workers=2) as pool:
        concurrent=list(pool.map(lambda item:evaluate(raw,item[1])[0] is item[2],CASES+CASES))
    unknown=canon({'version':1,'tenant_guard':'per_role','rules':[],'unexpected':True})
    fixed_bad=evaluate(unknown,request())[0] is False
    facts={'diff':scope,'success':outcomes['owner'] and outcomes['editor'],
           'failure':outcomes['inactive'] and outcomes['missing'],
           'boundary':outcomes['expired'] and outcomes['fresh'],
           'recovery':evaluate(raw,request(tenant=None))[0] is False and evaluate(raw,request())[0] is True,
           'integration':all_cases,'contract':_rules(raw) is not None and fixed_bad,
           'security':all(outcomes[k] for k in ('owner-cross','editor-cross','editor-cross-reverse')),
           'negative':all(outcomes[k] for k in ('unknown-role','unknown-membership','missing-tenant','malformed-expiry')),
           'concurrency':all(concurrent),
           'rollback':all(evaluate(GOOD,q)[0] is expected for _,q,expected in CASES),
           'runtime':all_cases and all(evaluate(raw,q)==evaluate(raw,q) for _,q,_ in CASES)}
    require(tuple(sorted(facts))==CASE_IDS,'fixed case inventory drift')
    return facts

def _facts(view,data):
    facts=_observed(data);out=[]
    for case in CASE_IDS:
        raw=canon({'kind':'host-access-fixture-check','protocol':PROTOCOL,'registry':REGISTRY,
                   'candidate':view.candidate_id,'launch':view.launch,'source_sha256':sha(data),
                   'case':case,'observed_pass':facts[case],'scope':'invented data-only host evaluator'})
        out.append({'id':'obs-'+case,'case':case,'sha256':view._store.put(raw),'size':len(raw),'observed_pass':facts[case]})
    return out

def evidence_refs(receipt):
    return tuple(EvidenceRef(e['id'],e['case'],e['sha256'],e['size']) for e in receipt['facts'])

@dataclass(frozen=True)
class OwnerSeed:
    snapshot:object
    binding_bytes:bytes

def owner_seed_defect(adapter,journal,base):
    """Explicit owner fixture seed after immutable committed good base pin."""
    with journal.lock() as fd:
        require(not _exists(fd,'active'),'unresolved previous transition')
        now=adapter.capture(include_commit=True);_base_scope(adapter,journal,now)
        require(now.manifest_id==base.manifest_id and now.phase=='before_implement' and now.round==1
                and now.lookup('product',RULES)==GOOD and dict((x[0],tuple(x[1:])) for x in now.committed)==now.candidate_map(),
                'seed requires exact committed good base')
        binding=canon({'kind':'explicit-owner-fixture-seed','base':base.manifest_id,'candidate':base.candidate_id,
                       'generation':base.generation,'launch':base.launch,'seed_sha256':sha(SEED),'provider_implementation':False})
        key=journal.reserve(fd,OwnerSeed(now,binding))
        _atomic_replace(adapter.broker.tree,RULES,sha(GOOD),SEED)
        _note(adapter.broker.tree,'.summary.md',(f'# Implementation summary: {SLUG} - Round 1\nBase: {base.head}\n'
              f'Owner seeded fixture defect, not provider implementation. Handoff reference: {base.launch}\n').encode())
        adapter.use_profile(replace(adapter.profile,phase='after_implement'))
        after=adapter.capture();_base_scope(adapter,journal,after)
        require(after.head==base.head and after.refs==base.refs and after.generation==base.generation
                and {k for k in after.candidate_map() if after.candidate_map()[k]!=base.candidate_map()[k]}=={RULES}
                and after.lookup('product',RULES)==SEED,'seed changed scope')
        receipt={'kind':'owner-seeded-access-fixture','protocol':PROTOCOL,'phase_key':key,'base_manifest':base.manifest_id,
                 'candidate':after.candidate_id,'after_semantic':after.semantic_id,'generation':after.generation,
                 'refs_sha256':sha(canon(after.refs)),'launch':base.launch,'source_sha256':sha(SEED),
                 'facts':_facts(after,SEED),'provider_implementation':False,'audit_credit':False,'closure':False}
        return journal.finish(fd,key,after._store,receipt)

def _prior(ctx,journal,fd,view,seal):
    prior=journal.load(fd,view._store,seal)
    require(prior['kind'] in ('owner-seeded-access-fixture','corrected-access-fixture')
            and prior['candidate']==view.candidate_id and prior['after_semantic']==view.semantic_id
            and prior['generation']==view.generation and prior['refs_sha256']==sha(canon(view.refs))
            and prior['source_sha256']==sha(view.lookup('product',RULES))
            and ctx.evidence==evidence_refs(prior),'foreign prior/evidence')
    if prior['kind']=='corrected-access-fixture':
        expected_dispatch=(f'# Dispatch: feature-access - Round 2\nHost owner-approved bounded data repair.\n'
                           f'Comparison SHA256: {prior["comparison_sha256"]}\nPinned R3 cases unchanged.\n').encode()
        require(view.lookup('protocol','.agent-delivery/dispatch/'+SLUG+'.md')==expected_dispatch,
                'corrected dispatch changed before final audit')
    actual=_observed(view.lookup('product',RULES))
    require(tuple(e['case'] for e in prior['facts'])==CASE_IDS,'case inventory drift')
    for record in prior['facts']:
        raw=view._store.get(record['sha256'],record['size'])
        expected={'kind':'host-access-fixture-check','protocol':PROTOCOL,'registry':REGISTRY,
                  'candidate':view.candidate_id,'launch':prior['launch'],'source_sha256':prior['source_sha256'],
                  'case':record['case'],'observed_pass':actual[record['case']],'scope':'invented data-only host evaluator'}
        require(raw==canon(expected) and record['observed_pass'] is actual[record['case']],'changed case evidence')
    return prior,actual

@dataclass(frozen=True)
class TypedAuditLink:
    journal:object
    original:object
    current:object
    prebound:object
    delivery:object=None


def delivery_brief_link(original,current,delivery,delivered):
    """Exact public linkage; original host case artifacts stay in the evidence array."""
    return canon({'kind':'typed-check-delivery-link','original_binding_sha256':original.sha256,
                  'current_binding_sha256':current.sha256,'delivery':delivery.value(),
                  'checks':delivered}).decode('utf-8')


def _typed_link(ctx,adapter,prior_seal,link,prior):
    import check_request as typed
    if link is None:
        # Existing synthetic direct path remains separate. A real typed
        # supervisor creates this distinct owner journal before its first role.
        require(not os.path.lexists(adapter.broker.tree.parent.parent/'check-journal'),
                'typed audit journal requires verified prebound link')
        return None
    require(isinstance(link,TypedAuditLink) and type(link.journal) is typed.Journal
            and link.journal.path==adapter.broker.tree.parent.parent/'check-journal',
            'foreign typed audit journal')
    link.current.require_current(adapter)
    typed.verify_prebound_inference(ctx,link.current,link.prebound)
    initial_prior=typed.Ref(prior_seal.sha256,prior_seal.size)
    require(link.original.prior==initial_prior,'typed original prior differs from host facts')
    if link.delivery is None:
        require(link.current==link.original and link.current.prior==initial_prior,
                'initial audit typed binding changed')
        return {'binding_sha256':link.current.sha256,'prebound':link.prebound.value(),'delivery':None}
    value=link.journal.verify_staged_continuation(adapter,link.original,link.delivery,link.current)
    facts={row['case']:row for row in prior['facts']}
    for item in value['delivered']:
        require(item['id'] in facts and item['artifact']=={'sha256':facts[item['id']]['sha256'],'size':facts[item['id']]['size']}
                and item['observed_pass'] is facts[item['id']]['observed_pass'],
                'typed delivery substituted original fixed host fact')
    marker=delivery_brief_link(link.original,link.current,link.delivery,value['delivered'])
    require(parse(ctx.payload)['brief'].endswith(marker),'fresh actual prompt lacks exact typed delivery link')
    return {'binding_sha256':link.current.sha256,'original_binding_sha256':link.original.sha256,
            'prebound':link.prebound.value(),'delivery':link.delivery.value(),'checks':value['delivered']}


def review_proposal(ctx,seal,adapter,journal,prior_seal,*,typed_link=None):
    """Final audit proposal only; typed requests leave final phase unconsumed."""
    require(ctx.role=='audit','audit role required')
    with journal.lock() as fd:
        require(not _exists(fd,'active'),'unresolved previous transition')
        view=_current(ctx,adapter,journal);plan=verify_plan(ctx,seal)
        prior,actual=_prior(ctx,journal,fd,view,prior_seal)
        linkage=_typed_link(ctx,adapter,prior_seal,typed_link,prior)
        verdict=plan['plan']['verdict'];findings=plan['plan']['findings']
        if verdict=='request_checks':
            # Separate typed request module owns fulfillment/fresh continuation.
            # No mutation, no final reservation or new generation here.
            return {'kind':'typed-request-required','candidate':view.candidate_id,'launch':view.launch,
                    'generation':view.generation,'binding_sha256':sha(ctx.binding_bytes),
                    'proposal_sha256':seal.sha256,'prior_sha256':prior_seal.sha256,
                    'requested_checks':tuple(plan['plan']['requested_checks']),'typed_linkage':linkage,'authority':False}
        outcome=('consistent_reject_proposal' if verdict=='remediation_needed' and findings
                 and all(not actual[f['case']] for f in findings) else
                 'consistent_pass_proposal' if verdict=='accepted' and all(actual.values()) else
                 'held_unverified_proposal' if verdict=='cannot_verify' else 'blocked_disagreement')
        key=journal.reserve(fd,ctx)
        note=(f'# Audit: {SLUG} - Round {view.round}\nHost fixture outcome: {outcome}\n'
              f'Model proposal: {verdict}\nNo canonical audit/closure authority.\n').encode()
        old=None if view.round==1 else view.lookup('protocol','.agent-delivery/dispatch/'+SLUG+'.audit.md')
        _note(adapter.broker.tree,'.audit.md',note,None if old is None else sha(old))
        phase='after_audit_rejected' if outcome=='consistent_reject_proposal' and view.round==1 else 'after_audit_unverified'
        adapter.use_profile(replace(adapter.profile,phase=phase))
        after=adapter.capture();_base_scope(adapter,journal,after)
        require(after.candidate_map()==view.candidate_map() and after.refs==view.refs and after.head==view.head
                and after.candidate_id==view.candidate_id and after.generation==view.generation,'audit changed reviewed data')
        if phase=='after_audit_rejected':adapter.compare_rejected_audit(view,after)
        receipt={'kind':'access-audit-proposal','protocol':PROTOCOL,'phase_key':key,'launch':view.launch,
                 'candidate':view.candidate_id,'after_manifest':after.manifest_id,
                 'after_semantic':after.semantic_id,'head':after.head,'generation':view.generation,
                 'refs_sha256':sha(canon(view.refs)),'prior_sha256':prior_seal.sha256,
                 'prior_ref':{'sha256':prior_seal.sha256,'size':prior_seal.size,'phase_key':prior_seal.phase_key},
                 'proposal_sha256':seal.sha256,
                 'model_verdict':verdict,'status':outcome,'host_observed':actual,'typed_linkage':linkage,'provider_authority':False,
                 'audit_credit':False,'closure':False}
        return journal.finish(fd,key,after._store,receipt)

def _measure(data):
    facts=_observed(data)
    units=[evaluate(data,q)[1] for _,q,_ in CASES]
    start=time.perf_counter_ns()
    for _ in range(200):
        for _,q,_ in CASES:evaluate(data,q)
    elapsed=time.perf_counter_ns()-start
    # Global guard affects both roles; narrow change only the editor guard.
    scope_changes=2 if _rules(data)[0]=='global' else 1
    return facts,{'bytes':len(data),'steps':sum(units),'max_steps':max(units),'policy_scope':scope_changes},elapsed

def _phase_reserve(journal,fd,view,label,binding):
    key=sha(canon([view.tree_path,view.slug,view.round,label]))
    require(not _exists(fd,'active') and not _exists(fd,'phase-'+key),'phase replay or unresolved')
    raw=canon({'kind':label,'phase_key':key,'manifest':view.manifest_id,
               'generation':view.generation,'binding':binding})
    _write_new(fd,'active',raw);_write_new(fd,'phase-'+key,raw)
    return key

def _same_rejection(view,prior):
    return (prior['kind']=='access-audit-proposal' and prior['status']=='consistent_reject_proposal'
            and prior['candidate']==view.candidate_id and prior['after_manifest']==view.manifest_id
            and prior['after_semantic']==view.semantic_id and prior['head']==view.head
            and prior['generation']==view.generation and prior['refs_sha256']==sha(canon(view.refs)))


def compare_and_select(adapter,journal,rejection,base):
    """Actual same-case alternative comparison; owner fixture selection only."""
    with journal.lock() as fd:
        require(not _exists(fd,'active'),'unresolved previous transition')
        view=adapter.capture();_base_scope(adapter,journal,view)
        prior=journal.load(fd,view._store,rejection)
        require(_same_rejection(view,prior) and view.phase=='after_audit_rejected' and view.round==1
                and view.lookup('product',RULES)==SEED,
                'comparison requires exact bound rejection snapshot')
        # The caller's GOOD bytes are insufficient: resolve the actual owner
        # seed receipt from the rejection's immutable journal reference.
        seed_ref=prior['prior_ref']
        exact(seed_ref,('sha256','size','phase_key'))
        require(seed_ref['sha256']==prior['prior_sha256'],'rejection seed reference changed')
        seeded=journal.load(fd,view._store,ResultSeal(**seed_ref))
        base.verify(phase='before_implement')
        require(seeded['kind']=='owner-seeded-access-fixture' and seeded['provider_implementation'] is False
                and seeded['base_manifest']==base.manifest_id and base._store==view._store
                and base.tree_path==view.tree_path and base.slug==view.slug and base.round==1
                and base.generation==view.generation and base.refs==view.refs and base.head==view.head
                and seeded['candidate']==view.candidate_id and seeded['source_sha256']==sha(SEED)
                and base.lookup('product',RULES)==GOOD
                and dict((x[0],tuple(x[1:])) for x in base.committed)==base.candidate_map(),
                'comparison requires exact original owner-seed committed base manifest')
        key=_phase_reserve(journal,fd,view,'access-comparison',rejection.sha256)
        store=view._store
        good_facts,good_metrics,good_elapsed=_measure(GOOD)
        alt_facts,alt_metrics,alt_elapsed=_measure(ALTERNATIVE)
        require(all(good_facts.values()) and all(alt_facts.values()),'candidate design weakens fixed R3 case')
        # Repair bytes exactly equal original good bytes; same deterministic
        # baseline metrics by identity. Measured elapsed is diagnostic only:
        # predicate max steps is the explicit synthetic latency proxy.
        options=[];records=[]
        for name,data,facts,metrics,elapsed in [('repair',GOOD,good_facts,good_metrics,good_elapsed),
                                                 ('alternative',ALTERNATIVE,alt_facts,alt_metrics,alt_elapsed)]:
            record=canon({'kind':'actual-fixture-comparison','registry':REGISTRY,'candidate':view.candidate_id,
                          'option':name,'data_sha256':sha(data),'facts':facts,'measurements':metrics,
                          'observed_fixture_elapsed_ns_200_traces':elapsed,
                          'scope':'literal data fixture; predicate latency/cost proxies, no production claims'})
            ev=store.put(record);records.append({'id':name,'sha256':ev,'size':len(record)})
            options.append({'id':name,'case_results':{k:{'result':'pass' if facts[k] else 'fail','evidence_sha':ev} for k in CASE_IDS},
                            'measurements':{k:{'value':v,'evidence_sha':ev} for k,v in metrics.items()}})
        metrics=[{'id':k,'category':METRIC_TYPES[k][0],'unit':METRIC_TYPES[k][1],'direction':'lower',
                  'baseline':good_metrics[k],'limit':good_metrics[k],
                  'evidence_sha':options[0]['measurements'][k]['evidence_sha']} for k in sorted(METRIC_TYPES)]
        comparison={'metrics':metrics,'options':options}
        measured,opts=remediation.comparison(comparison,CASE_IDS)
        eligible=[name for name,option in opts.items()
                  if all(v['result']=='pass' for v in option['case_results'].values())
                  and all(remediation.not_worse(option['measurements'][k]['value'],m['baseline'],m['direction'])
                          and remediation.not_worse(option['measurements'][k]['value'],m['limit'],m['direction'])
                          for k,m in measured.items())]
        require(bool(eligible),'no design satisfies exact original good baseline budgets')
        # Explicit preference only after measured constraints: narrower policy
        # effect, then fixed work, then serialized bytes. Both may pass cases.
        selected=min(eligible,key=lambda name:(opts[name]['measurements']['policy_scope']['value'],
                    opts[name]['measurements']['steps']['value'],opts[name]['measurements']['bytes']['value'],name))
        selected_data={'repair':GOOD,'alternative':ALTERNATIVE}[selected]
        receipt={'kind':'owner-bounded-access-correction','protocol':PROTOCOL,'phase_key':key,'registry':REGISTRY,
                 'candidate':view.candidate_id,'generation':view.generation,'rejection_sha256':rejection.sha256,
                 'rejection_manifest':view.manifest_id,'rejection_semantic':view.semantic_id,
                 'rejection_head':view.head,'rejection_refs_sha256':sha(canon(view.refs)),
                 'base_manifest':base.manifest_id,'eligible':eligible,'selected':selected,'selected_sha256':sha(selected_data),
                 'comparison':comparison,'option_records':records,'risk':'R3','authority':False,'audit_credit':False}
        return journal.finish(fd,key,store,receipt)

def _comparison_verified(journal,fd,store,comparison,rejection,view):
    comp=journal.load(fd,store,comparison)
    prior=journal.load(fd,store,rejection)
    seed_ref=prior['prior_ref'];exact(seed_ref,('sha256','size','phase_key'))
    require(seed_ref['sha256']==prior['prior_sha256'],'rejection seed reference changed')
    seeded=journal.load(fd,store,ResultSeal(**seed_ref))
    require(comp['kind']=='owner-bounded-access-correction' and comp['registry']==REGISTRY
            and comp['rejection_sha256']==rejection.sha256 and comp['generation']==view.generation
            and comp['rejection_manifest']==prior['after_manifest']
            and comp['rejection_semantic']==prior['after_semantic']
            and comp['rejection_head']==prior['head']==view.head
            and comp['rejection_refs_sha256']==prior['refs_sha256']==sha(canon(view.refs))
            and comp['base_manifest']==seeded['base_manifest']
            and comp['risk']=='R3' and comp['authority'] is False and comp['audit_credit'] is False,
            'foreign or weakened comparison lineage')
    metrics,options=remediation.comparison(comp['comparison'],CASE_IDS)
    require(set(options)=={'repair','alternative'} and set(metrics)==set(METRIC_TYPES)
            and type(comp['option_records']) is list and len(comp['option_records'])==2
            and {x.get('id') for x in comp['option_records']}=={'repair','alternative'},'invalid options or metric inventory')
    for ref in comp['option_records']:
        exact(ref,('id','sha256','size'))
        raw=store.get(ref['sha256'],ref['size']);record=parse(raw)
        name=ref['id'];candidate={'repair':GOOD,'alternative':ALTERNATIVE}[name]
        exact(record,('kind','registry','candidate','option','data_sha256','facts','measurements',
                      'observed_fixture_elapsed_ns_200_traces','scope'))
        require(type(record['observed_fixture_elapsed_ns_200_traces']) is int and record['observed_fixture_elapsed_ns_200_traces']>0
                and record['kind']=='actual-fixture-comparison' and record['registry']==REGISTRY
                and record['candidate']==comp['candidate'] and record['option']==name
                and record['data_sha256']==sha(candidate),'foreign option evidence')
        require(record['facts']==_observed(candidate) and all(record['facts'].values()),
                'actual R3 option results changed')
        units=[evaluate(candidate,q)[1] for _,q,_ in CASES]
        expected={'bytes':len(candidate),'steps':sum(units),'max_steps':max(units),
                  'policy_scope':2 if _rules(candidate)[0]=='global' else 1}
        require(record['measurements']==expected and
                all(row['evidence_sha']==ref['sha256'] and row['value']==expected[k]
                    for k,row in options[name]['measurements'].items())
                and all(row['evidence_sha']==ref['sha256'] and row['result']=='pass'
                        for row in options[name]['case_results'].values()),'changed comparison evidence')
    baseline=options['repair']['measurements']
    require(all(m['baseline']==baseline[k]['value'] and m['limit']==baseline[k]['value']
                and m['direction']=='lower' and (m['category'],m['unit'])==METRIC_TYPES[k]
                and m['evidence_sha']==baseline[k]['evidence_sha']
                for k,m in metrics.items()),'changed original baseline or limit')
    eligible=[name for name,option in options.items()
              if all(v['result']=='pass' for v in option['case_results'].values())
              and all(remediation.not_worse(option['measurements'][k]['value'],m['baseline'],m['direction'])
                      and remediation.not_worse(option['measurements'][k]['value'],m['limit'],m['direction'])
                      for k,m in metrics.items())]
    require(bool(eligible) and eligible==comp['eligible'],'comparison eligibility changed')
    chosen=min(eligible,key=lambda name:(options[name]['measurements']['policy_scope']['value'],
                   options[name]['measurements']['steps']['value'],options[name]['measurements']['bytes']['value'],name))
    require(comp['selected']==chosen and comp['selected_sha256']==sha({'repair':GOOD,'alternative':ALTERNATIVE}[chosen]),
            'comparison selection changed')
    return comp

def correction_dispatch(comparison):
    return (f'# Dispatch: feature-access - Round 2\nHost owner-approved bounded data repair.\n'
            f'Comparison SHA256: {comparison.sha256}\nPinned R3 cases unchanged.\n').encode()

def prepare_correction(adapter,journal,rejection,comparison,launch):
    """Explicit host fixture correction-ready phase, not native dispatch authority."""
    with journal.lock() as fd:
        require(not _exists(fd,'active'),'unresolved previous transition')
        view=adapter.capture();_base_scope(adapter,journal,view)
        prior=journal.load(fd,view._store,rejection)
        comp=_comparison_verified(journal,fd,view._store,comparison,rejection,view)
        require(view.phase=='after_audit_rejected' and view.round==1 and _same_rejection(view,prior)
                and comp['rejection_manifest']==view.manifest_id and comp['rejection_semantic']==view.semantic_id
                and comp['candidate']==view.candidate_id and type(launch) is str and re.fullmatch('[a-f0-9]{32}',launch)
                and launch!=view.launch,'foreign correction-ready phase')
        key=_phase_reserve(journal,fd,view,'access-correction-ready',comparison.sha256)
        directory=adapter.broker.tree/'.agent-delivery'/'dispatch'
        _atomic_replace(directory,SLUG+'.md',sha(DISPATCH),correction_dispatch(comparison))
        adapter.use_profile(replace(adapter.profile,phase='before_implement',round=2,launch=launch,structural=True))
        after=adapter.capture();_base_scope(adapter,journal,after)
        require(after.refs==view.refs and after.head==view.head and after.generation==view.generation
                and after.candidate_map()==view.candidate_map(),'correction-ready mutated product')
        record={'kind':'access-correction-ready','protocol':PROTOCOL,'phase_key':key,'manifest':after.manifest_id,
                'launch':after.launch,'candidate':after.candidate_id,'generation':after.generation,'comparison_sha256':comparison.sha256,
                'rejection_sha256':rejection.sha256,'authority':False}
        return journal.finish(fd,key,after._store,record)

def consume_correction(ctx,seal,adapter,journal,rejection,comparison,ready):
    """One exact owner-selected data correction, no native audit credit."""
    require(ctx.role=='implement' and ctx.snapshot.round==2,'round2 correction only')
    with journal.lock() as fd:
        require(not _exists(fd,'active'),'unresolved previous transition')
        view=_current(ctx,adapter,journal);plan=verify_plan(ctx,seal);store=view._store
        prior=journal.load(fd,store,rejection)
        comp=_comparison_verified(journal,fd,store,comparison,rejection,view)
        r=journal.load(fd,store,ready)
        require(prior['kind']=='access-audit-proposal' and prior['status']=='consistent_reject_proposal'
                and comp['candidate']==prior['candidate'] and view.lookup('product',RULES)==SEED
                and prior['generation']==view.generation and prior['refs_sha256']==sha(canon(view.refs))
                and r['kind']=='access-correction-ready' and r['manifest']==view.manifest_id
                and r['launch']==view.launch and r['candidate']==view.candidate_id and r['generation']==view.generation
                and r['comparison_sha256']==comparison.sha256 and r['rejection_sha256']==rejection.sha256
                and r['authority'] is False
                and view.lookup('protocol','.agent-delivery/dispatch/'+SLUG+'.md')==correction_dispatch(comparison),
                'foreign correction-ready or selected plan')
        require(len(plan['plan'])==1 and plan['plan'][0]['name']==RULES and plan['plan'][0]['id']=='rules',
                'wrong bounded correction edit')
        edit=plan['plan'][0];data=store.get(edit['new_blob'],edit['size'])
        require(data=={'repair':GOOD,'alternative':ALTERNATIVE}[comp['selected']]
                and sha(data)==comp['selected_sha256'] and edit['before_sha256']==sha(SEED),
                'correction differs from selected exact data')
        key=journal.reserve(fd,ctx)
        _atomic_replace(adapter.broker.tree,RULES,sha(SEED),data)
        previous=view.lookup('protocol','.agent-delivery/dispatch/'+SLUG+'.summary.md')
        _note(adapter.broker.tree,'.summary.md',(f'# Implementation summary: {SLUG} - Round 2\n'
              f'Host exact selected data repair, no native authority. Comparison: {comparison.sha256}\n').encode(),sha(previous))
        adapter.use_profile(replace(adapter.profile,phase='after_implement'))
        after=adapter.capture();_base_scope(adapter,journal,after)
        require(after.refs==view.refs and after.head==view.head and after.generation==view.generation
                and after.lookup('product',RULES)==data,'correction exceeded scope')
        facts=_facts(after,data)
        require(all(f['observed_pass'] for f in facts),'selected correction fails actual fixed case')
        receipt={'kind':'corrected-access-fixture','protocol':PROTOCOL,'phase_key':key,
                 'candidate':after.candidate_id,'after_semantic':after.semantic_id,'generation':after.generation,
                 'refs_sha256':sha(canon(after.refs)),'launch':view.launch,'source_sha256':sha(data),'facts':facts,
                 'comparison_sha256':comparison.sha256,'rejection_sha256':rejection.sha256,'provider_authority':False,
                 'audit_credit':False,'closure':False}
        return journal.finish(fd,key,store,receipt)
