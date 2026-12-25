"""Host-only one-use CSV data fixture consumer, not a general code runner.

No product code is executed, no provider capability is inferred, and no
ordinary ADL route, protected .round receipt, closure or audit credit is issued.
The actual provider launch/telemetry custody and wider H5/H6 remain separate.
"""
from dataclasses import dataclass,replace
from pathlib import Path
from contextlib import contextmanager
import csv
import fcntl
import io
import os
import re
import stat
import subprocess
from uuid import uuid4

import safe_read as safe
from read_broker import sha,canon,canonical_dir,SnapshotFailure,need,Store,backend_api
from role_snapshot_adapter import StagedRoleAdapter,RoleProfile
from inference_proposal import (PROTOCOL, ProposalContext, SealedProposal, FileRef, EvidenceRef,
                                verify_plan, parse, digest, exact)

SLUG='csv-sum'
BRANCH='feature/'+SLUG
PRODUCT='numbers.txt'
BASE_BACKLOG=b'# Backlog\n\n## csv-sum\nStatus: Todo\n'
BASE_IGNORE=b'.agent-delivery/dispatch/\n'
DISPATCH=b'# Dispatch: csv-sum - Round 1\n'
CASE_IDS=('boundary','failure','recovery','scope','sum')
HEADER=['item','a','b','total']
OPERANDS=[('alpha',2,3),('zero',0,0),('negative',-4,2)]
GOOD=b'item,a,b,total\nalpha,2,3,5\nzero,0,0,0\nnegative,-4,2,-2\n'
BAD=b'item,a,b,total\nalpha,2,3,4\nzero,0,0,0\nnegative,-4,2,-2\n'
POLICY=canon({'version':1,'risk_rules':[{'path_prefix':PRODUCT,'risk':'R1'}],'max_remediation_rounds':1})
CASE_TEXT={
    'scope':('diff','Only the single existing data file may change','one ordinary file, no refs or policy changes'),
    'sum':('success','All exact row totals equal the operands','every literal row sum correct'),
    'failure':('failure','Fixed host oracle rejects malformed and incorrect examples','both fixed bad controls rejected'),
    'boundary':('boundary','Zero and negative operand rows remain correct','both boundary totals correct'),
    'recovery':('recovery','Fixed host oracle returns valid result after bad data','good control accepted after malformed control'),
}
SPEC=canon({'version':1,'policy_sha256':sha(POLICY),'risk':'R1','cases':[
    {'id':key,'kind':kind,'scenario':scenario,'expected':expected,'check':'fixed-host-csv:'+key}
    for key,(kind,scenario,expected) in sorted(CASE_TEXT.items())]})
REGISTRY_SHA=sha(canon({'version':1,'kind':'host-fixed-csv-arithmetic','cases':CASE_TEXT,
                         'header':HEADER,'operands':OPERANDS,'good_sha256':sha(GOOD),'bad_sha256':sha(BAD)}))

def require(v,msg):
    need(v,'Unsafe',msg)

def _owner_dir(path):
    path=canonical_dir(path)
    with safe.directory(path) as fd:
        i=os.fstat(fd)
        require(i.st_uid==os.getuid() and not i.st_mode&0o077,'fixture directory not owner private')
        return path,(i.st_dev,i.st_ino,i.st_uid,i.st_mode)

def _write_new(fd,name,raw):
    require(type(raw) is bytes and 0<len(raw)<=65536,'host record size')
    out=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
    with os.fdopen(out,'wb') as stream:
        stream.write(raw);stream.flush();os.fsync(stream.fileno())
    os.fsync(fd)

def _exists(fd,name):
    try:os.stat(name,dir_fd=fd,follow_symlinks=False);return True
    except FileNotFoundError:return False

@dataclass(frozen=True)
class ResultSeal:
    sha256:str
    size:int
    phase_key:str

class Journal:
    """Authenticated host's private single-writer directory, no automatic reclaim."""
    def __init__(self,path):
        self.path,self.identity=_owner_dir(path)

    @contextmanager
    def lock(self):
        with safe.directory(self.path) as fd:
            i=os.fstat(fd)
            require((i.st_dev,i.st_ino,i.st_uid,i.st_mode)==self.identity,'host journal identity changed')
            lock=os.open('coordinator.lock',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600,dir_fd=fd)
            try:
                info=os.fstat(lock)
                require(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and info.st_uid==os.getuid()
                        and not info.st_mode&0o077,'unsafe journal lock')
                try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError as exc:raise SnapshotFailure('Changed','another host owns journal') from exc
                yield fd
            finally:os.close(lock)

    def reserve(self,fd,ctx):
        view=ctx.snapshot
        # This private journal is fixed to one fixture. Same phase/generation
        # cannot be replayed under a new launch; launch ID also globally unique here.
        key=sha(canon([view.tree_path,view.slug,view.phase,view.round]))
        launch='launch-'+view.launch
        phase='phase-'+key
        require(not _exists(fd,'active') and not _exists(fd,phase) and not _exists(fd,launch),
                'unresolved, replayed or already consumed phase/launch')
        reservation=canon({'protocol':PROTOCOL,'kind':'fixture-consumption-reserved',
                           'launch':view.launch,'phase':view.phase,'generation':view.generation,
                           'manifest':view.manifest_id,'phase_key':key,'binding_sha256':sha(ctx.binding_bytes)})
        # Active exists before any possible file mutation; interruption never
        # clears it automatically. No recovery or replay utility provided.
        _write_new(fd,'active',reservation)
        _write_new(fd,phase,reservation)
        _write_new(fd,launch,reservation)
        return key

    def finish(self,fd,key,store,receipt):
        data=canon(receipt)
        seal=ResultSeal(store.put(data),len(data),key)
        _write_new(fd,'result-'+key,canon({'sha256':seal.sha256,'size':seal.size,'phase_key':key}))
        os.unlink('active',dir_fd=fd);os.fsync(fd)
        return seal

    def load(self,fd,store,seal):
        require(isinstance(seal,ResultSeal) and digest(seal.sha256) and digest(seal.phase_key),
                'invalid fixture result seal')
        raw,_,_=safe.read_regular(self.path/('result-'+seal.phase_key),root=self.path,cap=65536)
        require(raw==canon({'sha256':seal.sha256,'size':seal.size,'phase_key':seal.phase_key}),
                'fixture result not recorded by host journal')
        return parse(store.get(seal.sha256,seal.size))

def _root(root):
    root,_=_owner_dir(root)
    require(root.parent==Path('/private/tmp') and
            re.fullmatch('adl-proposal-fixture-[A-Za-z0-9_-]{4,64}',root.name),
            'outside dedicated invented fixture')
    return root

def create_fixture(root,launch):
    """Construct only the exact invented fixture in an empty private temp root.

    No arbitrary commands from caller/model; trusted native Git binary and
    fixed environment, no remotes, no external input or product execution.
    """
    root=_root(root)
    require(type(launch) is str and re.fullmatch('[a-f0-9]{32}',launch) and not list(root.iterdir()),
            'fresh empty root and exact launch required')
    worker=root/'worker';worker.mkdir()
    sample=worker/'sample';sample.mkdir()
    tree=worker/'task';common=worker/'git-state'
    storepath=root/'store';storepath.mkdir(mode=0o700)
    journalpath=root/'journal';journalpath.mkdir(mode=0o700)
    backend=backend_api.resolve_backend()
    env=dict(backend_api.GIT_ENV,GIT_AUTHOR_NAME='Synthetic',GIT_AUTHOR_EMAIL='fixture@example.invalid',
             GIT_COMMITTER_NAME='Synthetic',GIT_COMMITTER_EMAIL='fixture@example.invalid')
    def git(*args):
        backend_api.verify_backend(backend)
        result=subprocess.run([backend['path'],'-c','core.hooksPath=/dev/null','-c','core.fsmonitor=false',
                               '-C',str(sample),*args],env=env,stdin=subprocess.DEVNULL,
                              capture_output=True,timeout=10)
        backend_api.verify_backend(backend)
        require(result.returncode==0 and len(result.stdout)+len(result.stderr)<=65536,
                'fixed fixture Git initialization failed')
    git('init','-q','-b','development','--separate-git-dir',str(common))
    (sample/'.gitignore').write_bytes(BASE_IGNORE)
    (sample/'BACKLOG.md').write_bytes(BASE_BACKLOG)
    (sample/'ADL_POLICY.json').write_bytes(POLICY)
    (sample/PRODUCT).write_bytes(BAD)
    git('add','.')
    git('commit','-qm','invented fixture baseline')
    git('worktree','add','-qb',BRANCH,str(tree),'development')
    directory=tree/'.agent-delivery'/'dispatch';directory.mkdir(parents=True)
    (directory/(SLUG+'.md')).write_bytes(DISPATCH)
    (directory/(SLUG+'.quality.json')).write_bytes(SPEC)
    adapter=StagedRoleAdapter(worker,tree,common,common/'worktrees/task',Store(storepath,worker),
                              RoleProfile(SLUG,BRANCH,launch,'before_implement',1,True))
    _all_refs(adapter,adapter.capture())
    return adapter,Journal(journalpath)

def _all_refs(adapter,view):
    # Existing broker lists branch refs only. For this dedicated host fixture
    # additionally check every namespace via existing trusted direct backend.
    # There must be precisely the two invented branch refs, no tags or remotes.
    raw=backend_api.git(adapter.broker.backend,adapter.broker.tree,'for-each-ref',
                         '--format=%(refname) %(objectname)')
    try:refs=tuple(sorted(tuple(line.split(' ',1)) for line in raw.decode('ascii').splitlines()))
    except UnicodeError as exc:raise SnapshotFailure('Unsafe','invalid fixture refs') from exc
    require(refs==view.refs and {k for k,_ in refs}=={'refs/heads/development','refs/heads/'+BRANCH},
            'unexpected all-ref namespace or drift')
    return refs

def _fixture(ctx,adapter,journal):
    require(isinstance(ctx,ProposalContext) and isinstance(adapter,StagedRoleAdapter)
            and isinstance(journal,Journal),'actual host adapter required')
    tree=adapter.broker.tree
    root=tree.parent.parent
    _root(root)
    require(tree==root/'worker'/'task' and journal.path==root/'journal'
            and adapter.broker.store.path==root/'store','outside dedicated invented fixture')
    require(ctx.snapshot._store==adapter.broker.store and Path(ctx.snapshot.tree_path)==tree
            and ctx.snapshot.slug==SLUG and ctx.snapshot.branch==BRANCH
            and ctx.snapshot.round==1 and adapter.profile.slug==SLUG
            and adapter.profile.quality_opt_in and not adapter.profile.structural,
            'wrong task scope or unsupported round')
    require(ctx.checks==CASE_IDS and ctx.files==(FileRef('numbers',PRODUCT,ctx.role=='implement'),),
            'wrong fixed logical file or registry')
    current=adapter.capture()
    require(current.manifest_id==ctx.snapshot.manifest_id and current.semantic_id==ctx.snapshot.semantic_id
            and current.generation==ctx.snapshot.generation and current.refs==ctx.snapshot.refs
            and current.launch==ctx.snapshot.launch and current.phase==ctx.snapshot.phase
            and current.head==ctx.snapshot.head and current.candidate_id==ctx.snapshot.candidate_id,
            'current immutable state/refs/generation/phase drift')
    current.verify(phase=ctx.snapshot.phase,launch=ctx.snapshot.launch)
    _all_refs(adapter,current)
    require(current.lookup('product','BACKLOG.md')==BASE_BACKLOG
            and current.lookup('product','.gitignore')==BASE_IGNORE
            and current.lookup('protocol','.agent-delivery/dispatch/'+SLUG+'.md')==DISPATCH
            and current.lookup('product','ADL_POLICY.json')==POLICY
            and current.lookup('protocol','.agent-delivery/dispatch/'+SLUG+'.quality.json')==SPEC
            and set(current.candidate_map())=={'.gitignore','ADL_POLICY.json','BACKLOG.md',PRODUCT},
            'fixture policy, acceptance or product inventory changed')
    require(ctx.role!='implement' or current.lookup('product',PRODUCT)==BAD,'initial invented data changed')
    return current

def _replace_data(tree,before_sha,data):
    require(type(data) is bytes and 0<len(data)<=32768,'replacement budget')
    path=tree/PRODUCT
    before,identity,mode=safe.read_regular(path,root=tree,cap=32768)
    require(mode=='100644' and sha(before)==before_sha,'stale exact source bytes')
    with safe.directory(tree) as fd:
        require(safe.fingerprint(os.stat(PRODUCT,dir_fd=fd,follow_symlinks=False))==identity,
                'source changed before atomic write')
        name='.adl-host-atomic-'+uuid4().hex
        out=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
        try:
            with os.fdopen(out,'wb') as stream:
                os.fchmod(stream.fileno(),stat.S_IMODE(identity[5]))
                stream.write(data);stream.flush();os.fsync(stream.fileno())
            require(safe.fingerprint(os.stat(PRODUCT,dir_fd=fd,follow_symlinks=False))==identity,
                    'source changed during atomic write')
            os.replace(name,PRODUCT,src_dir_fd=fd,dst_dir_fd=fd);os.fsync(fd)
        finally:
            if _exists(fd,name):os.unlink(name,dir_fd=fd)
    check,_,mode=safe.read_regular(path,root=tree,cap=32768)
    require(check==data and mode=='100644','atomic replacement verification failed')

def _protocol_note(tree,suffix,raw):
    directory=tree/'.agent-delivery'/'dispatch'
    with safe.directory(directory) as fd:_write_new(fd,SLUG+suffix,raw)

def _arithmetic(data):
    """Fixed host checker operating only on bounded literal CSV data."""
    if type(data) is not bytes or not 0<len(data)<=32768:return None
    try:
        rows=list(csv.reader(io.StringIO(data.decode('ascii'),newline=''),strict=True))
        if len(rows)!=1+len(OPERANDS) or rows[0]!=HEADER:return None
        totals=[]
        for row,(name,a,b) in zip(rows[1:],OPERANDS):
            if len(row)!=4 or row[:3]!=[name,str(a),str(b)] or not re.fullmatch('-?[0-9]{1,4}',row[3]):return None
            totals.append(int(row[3]))
        return tuple(total==a+b for total,(_,a,b) in zip(totals,OPERANDS))
    except (UnicodeError,csv.Error,ValueError):return None

def _facts(data,scope):
    arithmetic=_arithmetic(data)
    result={'scope':bool(scope),'sum':bool(arithmetic and all(arithmetic)),
            'boundary':bool(arithmetic and all(arithmetic[1:])),
            'failure':_arithmetic(b'not,csv\n') is None and _arithmetic(BAD)==(False,True,True),
            'recovery':_arithmetic(b'bad\n') is None and _arithmetic(GOOD)==(True,True,True)}
    require(tuple(sorted(result))==CASE_IDS,'host checker registry drift')
    return result

def _evidence(store,snapshot,data,scope):
    facts=_facts(data,scope);records=[]
    for case in CASE_IDS:
        raw=canon({'protocol':PROTOCOL,'kind':'actual-host-csv-data-check','registry_sha256':REGISTRY_SHA,
                   'candidate':snapshot.candidate_id,'launch':snapshot.launch,'source_sha256':sha(data),
                   'case':case,'observed_pass':facts[case]})
        records.append({'id':'obs-'+case,'case':case,'sha256':store.put(raw),'size':len(raw),'observed_pass':facts[case]})
    return records

def evidence_refs(result):
    return tuple(EvidenceRef(e['id'],e['case'],e['sha256'],e['size']) for e in result['facts'])

def _common(ctx,seal,key):
    return {'protocol':PROTOCOL,'kind':'host-csv-fixture-result','phase_key':key,
            'binding_sha256':sha(ctx.binding_bytes),'proposal_sha256':seal.sha256,
            'launch':ctx.snapshot.launch,'before_manifest':ctx.snapshot.manifest_id,
            'generation':ctx.snapshot.generation,'registry_sha256':REGISTRY_SHA,
            'provider_authority':False,'audit_credit':False,'closure':False}

def consume_implementation(ctx,seal,adapter,journal):
    """Apply one exact existing data file and observe real fixed checks once."""
    require(ctx.role=='implement','implementation role required')
    with journal.lock() as fd:
        require(not _exists(fd,'active'),'unresolved previous fixture transition')
        before=_fixture(ctx,adapter,journal);plan=verify_plan(ctx,seal)
        require(len(plan['plan'])==1 and plan['plan'][0]['name']==PRODUCT
                and plan['plan'][0]['id']=='numbers','wrong single fixed edit')
        edit=plan['plan'][0];store=before._store
        data=store.get(edit['new_blob'],edit['size'])
        key=journal.reserve(fd,ctx)
        _replace_data(adapter.broker.tree,edit['before_sha256'],data)
        note=(f'# Implementation summary: {SLUG} - Round 1\nBase: {before.head}\n'
              f'Handoff ID: {before.launch}\nHost fixture proposal applied; no native role or audit credit.\n').encode()
        _protocol_note(adapter.broker.tree,'.summary.md',note)
        adapter.use_profile(replace(adapter.profile,phase='after_implement'))
        after=adapter.capture()
        _all_refs(adapter,after)
        a,b=before.candidate_map(),after.candidate_map()
        changed={k for k in a.keys()|b.keys() if a.get(k)!=b.get(k)}
        require(changed=={PRODUCT} and after.refs==before.refs and after.head==before.head
                and after.generation==before.generation and after.lookup('product',PRODUCT)==data
                and after.lookup('protocol','.agent-delivery/dispatch/'+SLUG+'.quality.json')==SPEC,
                'post-apply candidate/refs/generation drift')
        facts=_evidence(store,after,data,True)
        receipt=dict(_common(ctx,seal,key),status='applied_checked',after_manifest=after.manifest_id,
                     candidate=after.candidate_id,after_semantic=after.semantic_id,head=after.head,
                     refs_sha256=sha(canon(after.refs)),source_sha256=sha(data),facts=facts)
        return journal.finish(fd,key,store,receipt)

def consume_audit(ctx,seal,adapter,journal,implementation):
    """Separate actual host facts from semantic audit proposal, no audit credit."""
    require(ctx.role=='audit','audit role required')
    with journal.lock() as fd:
        require(not _exists(fd,'active'),'unresolved previous fixture transition')
        before=_fixture(ctx,adapter,journal);plan=verify_plan(ctx,seal)
        store=before._store
        prior=journal.load(fd,store,implementation)
        exact(prior,('protocol','kind','phase_key','binding_sha256','proposal_sha256','launch',
                     'before_manifest','generation','registry_sha256','provider_authority','audit_credit',
                     'closure','status','after_manifest','candidate','after_semantic','head','refs_sha256','source_sha256','facts'))
        require(prior['protocol']==PROTOCOL and prior['kind']=='host-csv-fixture-result'
                and prior['status']=='applied_checked' and prior['phase_key']==implementation.phase_key
                and prior['registry_sha256']==REGISTRY_SHA and prior['generation']==before.generation
                and prior['candidate']==before.candidate_id and prior['launch']!=before.launch
                and prior['after_semantic']==before.semantic_id and prior['head']==before.head
                and prior['refs_sha256']==sha(canon(before.refs))
                and all(prior[k] is False for k in ('provider_authority','audit_credit','closure'))
                and ctx.evidence==evidence_refs(prior),'foreign implementation or evidence')
        data=before.lookup('product',PRODUCT)
        require(sha(data)==prior['source_sha256'],'audited source differs from observed source')
        observed=_facts(data,True)
        for fact in prior['facts']:
            raw=store.get(fact['sha256'],fact['size']);record=parse(raw)
            expected={'protocol':PROTOCOL,'kind':'actual-host-csv-data-check','registry_sha256':REGISTRY_SHA,
                      'candidate':before.candidate_id,'launch':prior['launch'],'source_sha256':sha(data),
                      'case':fact['case'],'observed_pass':observed[fact['case']]}
            require(raw==canon(expected) and fact['observed_pass'] is observed[fact['case']],
                    'implementation facts changed')
        require(tuple(f['case'] for f in prior['facts'])==CASE_IDS,'case inventory changed')
        verdict=plan['plan']['verdict'];findings=plan['plan']['findings']
        if verdict=='accepted':
            outcome='consistent_pass_proposal' if all(observed.values()) else 'blocked_disagreement'
        elif verdict=='remediation_needed':
            outcome=('consistent_reject_proposal' if findings and all(not observed[f['case']] for f in findings)
                     else 'blocked_disagreement')
        else:outcome='held_unverified_proposal'
        key=journal.reserve(fd,ctx)
        # No canonical ADL verdict, no marker claiming audited acceptance.
        note=(f'# Audit: {SLUG} - Round 1\nHandoff ID: {before.launch}\nCandidate: {before.candidate_id}\n'
              f'Host fixture outcome: {outcome}\nModel proposal: {verdict}\nNo native verdict, closure or audit credit.\n').encode()
        _protocol_note(adapter.broker.tree,'.audit.md',note)
        # Even a consistent model proposal is not authenticated genuine audit
        # authority here. Keep after-audit-unverified; do not open round two.
        adapter.use_profile(replace(adapter.profile,phase='after_audit_unverified'))
        after=adapter.capture()
        _all_refs(adapter,after)
        require(after.candidate_map()==before.candidate_map() and after.refs==before.refs
                and after.head==before.head and after.generation==before.generation
                and after.candidate_id==before.candidate_id,'audit changed reviewed product or protected identity')
        receipt=dict(_common(ctx,seal,key),status=outcome,after_manifest=after.manifest_id,
                     candidate=before.candidate_id,implementation_result=implementation.sha256,
                     model_verdict=verdict,host_observed=observed)
        return journal.finish(fd,key,store,receipt)
