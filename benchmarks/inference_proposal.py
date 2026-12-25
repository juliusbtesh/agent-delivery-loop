"""Bounded host-only inference proposal protocol; no launch, apply or execution.

An immutable plan is NOT a verified implementation, audit, transition receipt,
or authorization. No provider or model ever receives the actual host workspace.
"""
from dataclasses import dataclass
from pathlib import Path
import json
import os
import re
import sys

from read_broker import Snapshot, SnapshotFailure, sha, canon, need, relative, canonical_dir
import safe_read as safe
from claude_connector import Claude, scheduled_role_environment, token_counts
from delegation_bridge import launcher
quality = launcher.quality

PROTOCOL = 'inference-proposal-v1'
MAX_RESPONSE = 65536
MAX_STREAM = 512 * 1024
MAX_THINKING_TELEMETRY = 128000
MAX_PROMPT = 120000
MAX_FILE = 32768
MAX_FILES = 16
MODELS = ('claude-sonnet-5-5', 'claude-opus-5-5')
PHASE = {'implement':'before_implement', 'audit':'before_audit'}
HEX = re.compile('[a-f0-9]{64}')
IDENT = re.compile('[a-z][a-z0-9-]{0,47}')

def require(value, message):
    need(value, 'Unsafe', message)

def digest(value):
    return type(value) is str and HEX.fullmatch(value) is not None

def ident(value):
    return type(value) is str and IDENT.fullmatch(value) is not None

def parse(raw, cap=MAX_RESPONSE):
    require(type(raw) is bytes and 0 < len(raw) <= cap, 'JSON byte budget')
    try:
        return json.loads(raw.decode('utf-8'), object_pairs_hook=quality.no_duplicates,
                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError('nonfinite')))
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise SnapshotFailure('Unsafe', 'invalid or duplicate JSON') from exc

def exact(obj, keys):
    require(type(obj) is dict and set(obj)==set(keys), 'unexpected schema fields')

def text_bytes(value, cap):
    require(type(value) is str and '\x00' not in value, 'invalid text')
    try:
        result=value.encode('utf-8')
    except UnicodeError as exc:
        raise SnapshotFailure('Unsafe', 'invalid UTF-8 text') from exc
    require(len(result)<=cap, 'text budget')
    return result

def canonical_text(data, cap):
    require(type(data) is bytes and len(data)<=cap, 'byte budget')
    try:
        text=data.decode('utf-8')
    except UnicodeError as exc:
        raise SnapshotFailure('Unsafe','non-text snapshot entry') from exc
    text_bytes(text,cap)
    return text

@dataclass(frozen=True)
class FileRef:
    id: str
    name: str
    editable: bool = False

    def __post_init__(self):
        require(ident(self.id) and relative(self.name)==self.name and type(self.editable) is bool,
                'invalid logical file mapping')
        # No task state, policy, Git config, dotfiles or disguised control files.
        require(not any(p.startswith('.') for p in self.name.split('/'))
                and self.name not in ('BACKLOG.md', 'ADL_POLICY.json', 'AGENTS.md', 'CLAUDE.md')
                and self.name.endswith(('.py','.txt','.json','.css','.html')),
                'unsupported or protected logical file')

@dataclass(frozen=True)
class EvidenceRef:
    id: str
    case: str
    sha256: str
    size: int

    def __post_init__(self):
        require(ident(self.id) and ident(self.case) and digest(self.sha256)
                and type(self.size) is int and 0 < self.size <= MAX_FILE, 'invalid evidence reference')

@dataclass(frozen=True)
class ProposalContext:
    snapshot: Snapshot
    role: str
    model: str
    files: tuple[FileRef,...]
    checks: tuple[str,...]
    evidence: tuple[EvidenceRef,...]
    binding_bytes: bytes
    payload: bytes
    payload_sha256: str

    def binding(self):
        return parse(self.binding_bytes)

    def verify(self):
        self.snapshot.verify(phase=PHASE[self.role])
        current=_binding(self.snapshot,self.role,self.model,self.files,self.checks,self.evidence)
        require(canon(current)==self.binding_bytes, 'stale context or snapshot identity')
        # The immutable host object is not evidence of model attention.
        require(type(self.payload) is bytes and len(self.payload)<=MAX_PROMPT and
                sha(self.payload)==self.payload_sha256 and
                self.snapshot._store.get(self.payload_sha256,len(self.payload))==self.payload,
                'changed or oversized sealed prompt')

def _protocol_entry(view,name):
    return view.lookup('protocol','.agent-delivery/dispatch/'+view.slug+name)

def _optional_protocol_hash(view,suffix):
    name='.agent-delivery/dispatch/'+view.slug+suffix
    rows=[e for e in view.entries if e.root=='protocol' and e.name==name]
    require(len(rows)==1,'missing immutable protocol identity')
    return None if rows[0].kind=='missing' else sha(view.lookup('protocol',name))


def _binding(view,role,model,files,checks,evidence):
    view.verify(phase=PHASE[role])
    require(digest(view.generation) and digest(view.manifest_id) and digest(view.candidate_id)
            and re.fullmatch('[a-f0-9]{32}',view.launch) is not None and
            type(view.round) is int and 1<=view.round<=2 and bool(view.refs), 'incomplete protected identity')
    policy=view.lookup('product','ADL_POLICY.json')
    spec=_protocol_entry(view,'.quality.json')
    summary_sha=_optional_protocol_hash(view,'.summary.md')
    prior_audit_sha=_optional_protocol_hash(view,'.audit.md')
    require(role!='audit' or digest(summary_sha),'audit needs immutable implementation summary')
    require(view.round!=1 or prior_audit_sha is None,'unexpected prior first-round audit')
    require(not (role=='implement' and view.round==1) or summary_sha is None,
            'stale first-round implementation summary')
    require(view.round!=2 or digest(prior_audit_sha),'correction needs immutable prior audit')
    # Existing quality parser and exact case inventory, not a model-assigned check list.
    quality.policy_from(policy)
    matrix=quality.dispatch_from(spec,sha(policy))
    cases=[row.get('id') for row in matrix['cases'] if type(row) is dict]
    require(len(cases)==len(matrix['cases']) and all(ident(i) for i in cases)
            and len(cases)==len(set(cases)) and checks==tuple(sorted(cases)) and bool(checks),
            'check IDs must exactly match pinned case inventory')
    file_rows=[]
    for f in files:
        entries=[e for e in view.entries if e.root=='product' and e.name==f.name]
        require(len(entries)==1 and entries[0].mode=='100644', 'only ordinary nonexecutables supported')
        data=view.lookup('product',f.name,cap=MAX_FILE)
        file_rows.append({'id':f.id,'name':f.name,'sha256':sha(data),'editable':f.editable})
    # Evidence is host-supplied sealed data, never a provider receipt. Include
    # byte identity, not an attestation of successful execution.
    for e in evidence:
        require(e.case in checks, 'foreign evidence case')
        view._store.get(e.sha256,e.size)
    return {'protocol':PROTOCOL,'role':role,'model':model,'effort':'medium','launch':view.launch,
            'phase':view.phase,'round':view.round,'candidate':view.candidate_id,'manifest':view.manifest_id,
            'semantic':view.semantic_id,'generation':view.generation,'head':view.head,
            'refs_sha256':sha(canon(view.refs)),'policy_sha256':sha(policy),'spec_sha256':sha(spec),
            'dispatch_sha256':sha(_protocol_entry(view,'.md')),'summary_sha256':summary_sha,
            'prior_audit_sha256':prior_audit_sha,'risk_floor':matrix['risk'],'files':file_rows,
            'checks':list(checks),'evidence':[{'id':e.id,'case':e.case,'sha256':e.sha256,'size':e.size} for e in evidence]}

def prepare(view,role,model,files,checks,*,brief,skill,evidence=()):
    require(isinstance(view,Snapshot) and role in PHASE and model in MODELS,
            'unsupported role/model/snapshot')
    require(type(files) is tuple and 0<len(files)<=MAX_FILES and all(isinstance(f,FileRef) for f in files)
            and len({f.id for f in files})==len({f.name for f in files})==len(files)
            and (role=='implement' and any(f.editable for f in files) or role=='audit' and not any(f.editable for f in files)),
            'invalid logical role scope')
    require(type(checks) is tuple and type(evidence) is tuple and len(evidence)<=32 and
            all(isinstance(e,EvidenceRef) for e in evidence) and len({e.id for e in evidence})==len(evidence),
            'invalid check or evidence inventory')
    binding=_binding(view,role,model,files,checks,evidence)
    require(type(skill) is bytes and 0<len(skill)<=65536, 'invalid host-pinned role instructions')
    # Skill bytes are exact canonical source selected by host; no native Skill
    # invocation or proof of attention claimed by this protocol.
    expected=(Path(__file__).resolve().parent.parent/'skills'/('delivery-'+role)/'SKILL.md').read_bytes()
    require(skill==expected,'role instructions differ from exact private source')
    acceptance=quality.parse(_protocol_entry(view,'.quality.json'))
    # Check bodies/commands remain host-only; expose exact case intent and IDs.
    acceptance=dict(acceptance,cases=[{k:v for k,v in row.items() if k!='check'} for row in acceptance['cases']])
    public={'protocol':PROTOCOL,'binding_sha256':sha(canon(binding)),
            'role':role,'launch':view.launch,'candidate':view.candidate_id,
            'brief':canonical_text(text_bytes(brief,8192),8192),
            'skill_sha256':sha(skill),'role_instructions':canonical_text(skill,65536),
            'policy':quality.parse(view.lookup('product','ADL_POLICY.json')),
            'acceptance':acceptance,
            'files':[dict(id=f.id,name=f.name,sha256=sha(data),editable=f.editable,content=canonical_text(data,MAX_FILE))
                     for f in files for data in (view.lookup('product',f.name,cap=MAX_FILE),)],
            'evidence':[dict(id=e.id,case=e.case,sha256=e.sha256,content=canonical_text(view._store.get(e.sha256,e.size),MAX_FILE))
                        for e in evidence],
            'checks':list(checks),
            'response_schema':('Return one JSON object: protocol,binding_sha256,launch,candidate,edits,summary; each edit id,before_sha256,new_text.'
                               if role=='implement' else
                               'Return exactly one JSON object with protocol,binding_sha256,launch,candidate,verdict,findings,requested_checks. No extra fields. Findings are ONLY actual blocking evidence violations, never passing checks, praise, positive evidence summaries, or general review commentary. For accepted, findings MUST be [] and requested_checks MUST be []. For remediation_needed, findings MUST be nonempty and evidence-bound; requested_checks MUST be []. For request_checks, requested_checks MUST be a nonempty unique list of exact supplied check IDs; do not invent commands or IDs. For cannot_verify, requested_checks MUST be []; findings may be [] if evidence is unavailable, or contain only actual blocking evidence-bound violations. Each finding has exactly case,evidence_id,detail; match the supplied evidence ID to its case. Use the audit_contract instructions; do not include the contract itself in your response.'),
            'boundary':'Proposal only. No tools, commands, paths, receipts, commits or authority; host validates and runs fixed checks.'}
    if role=='audit':
        public['audit_contract']={
            'required_fields':['protocol','binding_sha256','launch','candidate','verdict','findings','requested_checks'],
            'additional_fields':False,
            'finding_rule':'Only actual blocking evidence violations; never passing cases or review summaries.',
            'finding_fields':['case','evidence_id','detail'],
            'accepted':{'findings_exact':[],'requested_checks_exact':[],
                        'requires_evidence_for_every_case':True},
            'remediation_needed':{'findings_minimum':1,'each_finding_evidence_bound':True,'requested_checks_exact':[]},
            'request_checks':{'requested_checks_minimum':1,'unique_exact_check_ids':list(checks),
                              'findings_rule':'Only actual blocking evidence-bound violations, otherwise [].'},
            'cannot_verify':{'requested_checks_exact':[],
                             'findings_rule':'Use [] for missing/unavailable evidence; otherwise only actual blocking evidence-bound violations.'},
            'accepted_example':{'protocol':PROTOCOL,'binding_sha256':sha(canon(binding)),
                                'launch':view.launch,'candidate':view.candidate_id,'verdict':'accepted',
                                'findings':[],'requested_checks':[]},
            'example_note':'Use the accepted shape only if the observed evidence supports acceptance. Otherwise follow the corresponding verdict contract.'
        }
    payload=canon(public)
    require(len(payload)<=MAX_PROMPT and view.tree_path.encode() not in payload,
            'prompt budget or actual workspace leaked')
    return ProposalContext(view,role,model,files,checks,evidence,canon(binding),payload,view._store.put(payload))

@dataclass(frozen=True)
class InferenceObservation:
    session: str
    model: str
    stream_sha256: str
    response: bytes
    usage: tuple

def observed_stream(raw,model):
    """Strictly recognize host-captured native tool-free completed turn bytes.

    Caller must separately establish custody, actual argv, auth and isolation.
    No fabricated native Skill invocation or provider authority.
    """
    require(model in MODELS and type(raw) is bytes and 0<len(raw)<=MAX_STREAM,'native stream budget')
    lines=raw.splitlines()
    require(1<=len(lines)<=512 and all(lines),'native frame inventory')
    rows=[parse(line,MAX_STREAM) for line in lines]
    require(all(type(r) is dict for r in rows),'invalid stream frame')
    init=[r for r in rows if r.get('type')=='system' and r.get('subtype')=='init']
    final=[r for r in rows if r.get('type')=='result']
    require(len(init)==len(final)==1 and rows[0]==init[0] and rows[-1]==final[0],'ambiguous native lifecycle')
    init,final=init[0],final[0]
    sid=init.get('session_id')
    require(type(sid) is str and 0<len(sid)<=128 and init.get('model')==model
            and init.get('tools')==[] and init.get('mcp_servers')==[]
            and final.get('session_id')==sid and final.get('subtype')=='success'
            and final.get('is_error') is False and not final.get('permission_denials'),
            'unverified tool-free root completion')
    response=text_bytes(final.get('result'),MAX_RESPONSE)
    messages=[]
    thinking_total=0
    thinking_frames=set()
    assistant_seen=False
    for r in rows:
        require(r.get('type') in ('system','assistant','result','rate_limit_event')
                and (r.get('type')!='system' or r.get('subtype') in ('init','thinking_tokens')),
                'unknown or unexpected native frame')
        require(not r.get('parent_tool_use_id') and r.get('session_id',sid)==sid
                and not (r.get('subtype')=='session_state_changed' and r.get('state')=='requires_action')
                and (r.get('rate_limit_info') or {}).get('status')!='rejected','foreign/denied native session')
        if r.get('type')=='system' and r.get('subtype')=='thinking_tokens':
            # Installed native 2.1.325 emitted this exact numeric progress
            # frame in a genuine tool-free proposal. It is an estimate, not
            # actual usage, text or proof of model thought.
            exact(r,('type','subtype','estimated_tokens','estimated_tokens_delta','session_id','uuid'))
            estimate,delta,uid=r['estimated_tokens'],r['estimated_tokens_delta'],r['uuid']
            require(not assistant_seen and r['session_id']==sid and
                    type(uid) is str and re.fullmatch('[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',uid)
                    and uid not in thinking_frames and type(estimate) is int and type(delta) is int
                    and 0<delta<=estimate<=MAX_THINKING_TELEMETRY and estimate==thinking_total+delta,
                    'invalid or foreign thinking token progress frame')
            thinking_frames.add(uid);thinking_total=estimate
        if r.get('type')=='assistant':
            assistant_seen=True
            msg=r.get('message')
            require(type(msg) is dict and msg.get('model')==model and type(msg.get('content')) is list,
                    'missing exact assistant model')
            pieces=[]
            for block in msg['content']:
                require(type(block) is dict and block.get('type') in ('text','thinking','redacted_thinking'),
                        'unexpected tool/assistant content')
                if block['type']=='text':pieces.append(text_bytes(block.get('text'),MAX_RESPONSE))
            if pieces:messages.append(b''.join(pieces))
        # Tool attempts can occur in user/system frames too.
        stack=[r]
        while stack:
            value=stack.pop()
            if type(value) is dict:
                require(value.get('type') not in ('tool_use','tool_result','server_tool_use','mcp_tool_use',
                                                  'mcp_tool_result') and not value.get('tool_use_id'),
                        'unexpected native tool event')
                stack.extend(value.values())
            elif type(value) is list:stack.extend(value)
    require(bool(messages) and messages[-1]==response,'final result differs from actual assistant text')
    models=final.get('modelUsage')
    require(type(models) is dict and set(models)=={model},'unverified model usage')
    usage=token_counts(models[model],camel=True)
    require(all(usage[k] is not None for k in ('input','output','cached','cache_write')),'incomplete native usage')
    if thinking_frames:
        # Validate final actual thinking usage independently; estimates are
        # not calibrated actual counts and must not be compared or added.
        actual=models[model].get('thinkingTokens')
        require(type(actual) is int and 0<actual<=MAX_THINKING_TELEMETRY,
                'missing or out-of-bound final thinking usage')
    return InferenceObservation(sid,model,sha(raw),response,tuple(sorted(usage.items())))

def prepare_command(ctx,executable,cwd,environment):
    """Build exact tool-disabled argv without invoking provider or checking auth."""
    ctx.verify()
    require(isinstance(executable,Path) and executable.is_absolute() and '..' not in executable.parts,
            'host-pinned executable required')
    cwd=canonical_dir(cwd)
    worker=Path(ctx.snapshot.tree_path).parent
    require(not cwd.is_relative_to(worker) and not worker.is_relative_to(cwd) and
            not cwd.is_relative_to(ctx.snapshot._store.path) and
            not ctx.snapshot._store.path.is_relative_to(cwd),'inference cwd overlaps host data')
    with safe.directory(cwd) as fd:
        info=os.fstat(fd)
        require(info.st_uid==os.getuid() and not info.st_mode&0o077 and not os.listdir(fd),
                'inference cwd must be empty owner-private')
    client=Claude(ctx.model,'medium',bridge=True);client.executable=str(executable)
    return [sys.executable,str(Path(__file__).resolve().with_name('claude_connector.py')),'stream',
            *client.argv(cwd,ctx.payload.decode('utf-8'),inference_only=True)],scheduled_role_environment(environment)

@dataclass(frozen=True)
class SealedProposal:
    sha256: str
    size: int
    binding_sha256: str

def derive_plan(ctx,response):
    """Pure, common validation and derivation: no store writes or execution."""
    proposal=parse(response)
    common=('protocol','binding_sha256','launch','candidate')
    require(type(proposal) is dict,'proposal must be object')
    binding=ctx.binding()
    require(all(proposal.get(k)==v for k,v in zip(common,(PROTOCOL,sha(ctx.binding_bytes),binding['launch'],binding['candidate']))),
            'foreign launch/candidate/context')
    blobs=[]
    if ctx.role=='implement':
        exact(proposal,(*common,'edits','summary'))
        text_bytes(proposal['summary'],4096)
        edits=proposal['edits']
        require(type(edits) is list and 0<len(edits)<=len(ctx.files),'edit count')
        seen=set();mapped={f['id']:f for f in binding['files']}
        plan=[]
        for edit in edits:
            exact(edit,('id','before_sha256','new_text'))
            key=edit['id'];require(ident(key) and key in mapped and key not in seen and mapped[key]['editable'],
                                    'unknown, duplicate or read-only edit')
            row=mapped[key];require(edit['before_sha256']==row['sha256'],'stale base file digest')
            data=text_bytes(edit['new_text'],MAX_FILE)
            require(sha(data)!=row['sha256'],'no-op edit')
            seen.add(key);plan.append((row,data))
        blobs=[(sha(data),data) for row,data in plan]
        plan=[{'id':row['id'],'name':row['name'],'before_sha256':row['sha256'],
               'new_sha256':sha(data),'new_blob':sha(data),'size':len(data)}
              for row,data in plan]
    else:
        exact(proposal,(*common,'verdict','findings','requested_checks'))
        verdict=proposal['verdict'];findings=proposal['findings'];requested=proposal['requested_checks']
        require(verdict in ('accepted','remediation_needed','cannot_verify','request_checks')
                and type(findings) is list and len(findings)<=32 and type(requested) is list
                and len(requested)<=len(ctx.checks) and all(ident(c) and c in ctx.checks for c in requested)
                and len(set(requested))==len(requested),'invalid audit proposal')
        evidence={e.id:e.case for e in ctx.evidence}
        for finding in findings:
            exact(finding,('case','evidence_id','detail'))
            case,eid=finding['case'],finding['evidence_id']
            require(ident(case) and ident(eid) and evidence.get(eid)==case,'unbound finding evidence')
            require(bool(text_bytes(finding['detail'],2048)),'empty finding')
        require((verdict=='request_checks')==bool(requested) and not (verdict=='accepted' and findings)
                and not (verdict=='remediation_needed' and not findings)
                and not (verdict=='accepted' and {e.case for e in ctx.evidence}!=set(ctx.checks)),
                'inconsistent or incompletely evidenced audit proposal')
        plan={'verdict':verdict,'findings':findings,'requested_checks':requested}
    return plan,tuple(blobs)

RECEIPT_FIELDS=('protocol','kind','binding','binding_sha256','prompt_sha256',
                'stream_sha256','stream_size','response_sha256','response_size',
                'session','model','usage','plan','authority','applied','checks_executed','audit_credit')

def receipt_for(ctx,raw_stream,observed,plan):
    """Derive the complete canonical non-authoritative receipt from verified input."""
    return {'protocol':PROTOCOL,'kind':'proposal-plan-only','binding':ctx.binding(),
            'binding_sha256':sha(ctx.binding_bytes),'prompt_sha256':sha(ctx.payload),
            'stream_sha256':sha(raw_stream),'stream_size':len(raw_stream),
            'response_sha256':sha(observed.response),'response_size':len(observed.response),
            'session':observed.session,'model':observed.model,'usage':dict(observed.usage),'plan':plan,
            'authority':False,'applied':False,'checks_executed':False,'audit_credit':False}

def seal_plan(ctx,raw_stream):
    """Validate actual stream response and seal a PLAN ONLY in existing host store."""
    ctx.verify()
    observed=observed_stream(raw_stream,ctx.model)
    plan,blobs=derive_plan(ctx,observed.response)
    receipt=receipt_for(ctx,raw_stream,observed,plan)
    store=ctx.snapshot._store
    for key,blob in (*blobs,(receipt['stream_sha256'],raw_stream),
                     (receipt['response_sha256'],observed.response)):
        require(store.put(blob)==key,'sealed object identity changed')
    encoded=canon(receipt)
    return SealedProposal(store.put(encoded),len(encoded),receipt['binding_sha256'])

def verify_plan(ctx,seal):
    """Read the exact sealed plan; no execution or protected round mutation."""
    ctx.verify()
    require(isinstance(seal,SealedProposal) and seal.binding_sha256==sha(ctx.binding_bytes),
            'stale sealed plan binding')
    data=ctx.snapshot._store.get(seal.sha256,seal.size)
    value=parse(data,MAX_STREAM)
    exact(value,RECEIPT_FIELDS)
    # Check bounds before resolving content-addressed inputs; none of these
    # references supplies authority. Re-derive the whole plan and receipt.
    require(value['protocol']==PROTOCOL and value['kind']=='proposal-plan-only'
            and type(value['stream_size']) is int and 0<value['stream_size']<=MAX_STREAM
            and type(value['response_size']) is int and 0<value['response_size']<=MAX_RESPONSE,
            'invalid proposal receipt bounds')
    store=ctx.snapshot._store
    raw=store.get(value['stream_sha256'],value['stream_size'])
    observed=observed_stream(raw,ctx.model)
    response=store.get(value['response_sha256'],value['response_size'])
    require(response==observed.response,'sealed native response changed')
    plan,blobs=derive_plan(ctx,response)
    expected=receipt_for(ctx,raw,observed,plan)
    # Compare canonical serialized bytes, not Python object equality: booleans
    # and integers compare equal in Python and unexpected schema fields must
    # never be accepted. Content addressing alone is not derivation proof.
    require(data==canon(expected),'receipt or plan differs from validated response')
    for key,blob in blobs:
        require(store.get(key,len(blob))==blob,'sealed plan edit changed')
    return expected
