"""M1 immutable synthetic role snapshot proof, NOT wired to any launch/acceptance path.

Uses the existing descriptor-relative safe_read boundary and trusted direct Git
backend resolver. Scope is a tiny POSIX owner-created linked fixture only.
No claim of cross-file atomicity, untrusted execution containment, or authority.
"""
from dataclasses import dataclass
from pathlib import Path
import configparser
import hashlib
import importlib.util
import json
import os
import re
import selectors
import signal
import stat
import subprocess
import time
import safe_read as safe

HERE=Path(__file__).resolve().parent
SCRIPTS=HERE.parent/'skills/delivery-loop/scripts'
_spec=importlib.util.spec_from_file_location('snapshot_pinned_backend',SCRIPTS/'evidence_reuse.py')
backend_api=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(backend_api)

class SnapshotFailure(ValueError):
    def __init__(self,kind,reason):
        self.kind=kind
        super().__init__(kind+': '+reason)
def need(value,kind,reason):
    if not value:raise SnapshotFailure(kind,reason)
def sha(data):return hashlib.sha256(data).hexdigest()
def canon(data):return json.dumps(data,sort_keys=True,separators=(',',':')).encode()
def relative(name):
    need(type(name) is str and name and len(name)<=512 and not any(ord(x)<32 or ord(x)==127 for x in name)
         and not name.startswith('/') and '\\' not in name and all(x not in ('','.','..') for x in name.split('/')),
         'Unsafe','unknown relative identity')
    return name
def canonical_dir(path):
    p=Path(path);need(p.is_absolute() and '..' not in p.parts,'Unsafe','noncanonical root')
    try:
        with safe.directory(p):pass
    except OSError as exc:raise SnapshotFailure('Unsafe','linked or missing root') from exc
    return p
@dataclass(frozen=True)
class Limits:
    files:int=256
    total:int=4*1024*1024
    per:int=1_000_000
    scan_files:int=512
    scan_total:int=8*1024*1024
    git_output:int=1024*1024

@dataclass(frozen=True)
class Entry:
    root:str;name:str;kind:str;mode:str;sha256:str|None;size:int;blob:str|None=None
    def manifest(self):
        return dict(root=self.root,name=self.name,kind=self.kind,mode=self.mode,sha256=self.sha256,size=self.size,blob=self.blob)

@dataclass(frozen=True)
class Spec:
    name:str;required:bool
    cap:int=65_536
    forbidden:bool=False

@dataclass(frozen=True,init=False)
class Store:
    path:Path
    _identity:tuple
    """Host-owned, outside worker scope. Exclusive object creation; checked every read."""
    def __init__(self,path,worker):
        object.__setattr__(self,"path",canonical_dir(path));worker=canonical_dir(worker)
        need(not self.path.is_relative_to(worker) and not worker.is_relative_to(self.path),'Unsafe','store overlaps worker')
        with safe.directory(self.path) as fd:
            info=os.fstat(fd)
            need(info.st_uid==os.getuid() and not info.st_mode&0o077,'Unsafe','store is not owner-private')
            object.__setattr__(self,'_identity',(info.st_dev,info.st_ino,info.st_mode,info.st_uid))
    def verify(self):
        with safe.directory(self.path) as fd:
            i=os.fstat(fd);need((i.st_dev,i.st_ino,i.st_mode,i.st_uid)==self._identity,'Changed','host store identity changed')
    def put(self,data):
        self.verify()
        key=sha(data)
        with safe.directory(self.path) as fd:
            try:out=os.open(key,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
            except FileExistsError:
                need(self.get(key,len(data))==data,'Changed','existing object differs')
                return key
            with os.fdopen(out,'wb') as stream:stream.write(data)
        return key
    def get(self,key,size):
        self.verify()
        need(type(key) is str and re.fullmatch('[0-9a-f]{64}',key) and type(size) is int and 0<=size<=4*1024*1024,'Unsafe','invalid object identity')
        try:data,_,_=safe.read_regular(self.path/key,root=self.path,cap=size)
        except (OSError,safe.UnsafeRead) as exc:raise SnapshotFailure('Changed','missing or unsafe sealed object') from exc
        need(len(data)==size and sha(data)==key,'Changed','sealed object digest mismatch')
        return data

@dataclass(frozen=True)
class Snapshot:
    entries:tuple[Entry,...]
    tree_path:str;branch:str;slug:str;round:int;head:str
    candidate_id:str;semantic_id:str;manifest_id:str;manifest_size:int
    launch:str;phase:str;object_format:str
    committed:tuple
    _store:Store
    generation:str|None=None
    refs:tuple=()
    commit_parents:tuple=()
    def verify(self,*,launch=None,phase=None):
        need(launch is None or launch==self.launch,'Changed','stale launch')
        need(phase is None or phase==self.phase,'Changed','stale phase')
        raw=self._store.get(self.manifest_id,self.manifest_size)
        try:manifest=json.loads(raw)
        except ValueError as exc:raise SnapshotFailure('Changed','invalid manifest bytes') from exc
        content=dict(manifest)
        saved_semantic=content.pop('semantic',None);saved_launch=content.pop('launch',None);saved_phase=content.pop('phase',None)
        expected={'tree':self.tree_path,'branch':self.branch,'slug':self.slug,'round':self.round,'head':self.head,
                  'format':self.object_format,'candidate':self.candidate_id,'entries':[x.manifest() for x in self.entries],
                  'committed':self.committed,'generation':self.generation,'refs':self.refs,'commit_parents':self.commit_parents}
        need(saved_semantic==self.semantic_id==sha(canon(content)) and saved_launch==self.launch and saved_phase==self.phase
             and all(canon(content.get(k))==canon(v) for k,v in expected.items()),'Changed','snapshot manifest identity mismatch')
    def lookup(self,root,name,*,kind='bytes',cap=65_536):
        self.verify();relative(name)
        matches=[x for x in self.entries if (x.root,x.name)==(root,name)]
        need(len(matches)==1,'Unsafe','unknown snapshot identity')
        item=matches[0]
        need(item.kind!='missing','Missing','optional value absent')
        need(item.kind==kind and item.sha256 is not None,'Unsafe','unexpected snapshot type')
        need(item.size<=cap,'BudgetExceeded','lookup limit exceeded')
        return self._store.get(item.sha256,item.size)
    def candidate_map(self):
        self.verify()
        return {x.name:(x.mode,x.blob) for x in self.entries if x.root=='product' and x.kind!='missing'}
    def protected_map(self):
        self.verify()
        return {(x.root,x.name):(x.kind,x.mode,x.sha256) for x in self.entries if x.root in ('common','own','dotgit')}

class ReadBroker:
    def __init__(self,worker,tree,common,own,store,*,limits=Limits(),slug='task',branch=None,protocol=None):
        self.worker=canonical_dir(worker);self.tree=canonical_dir(tree);self.common=canonical_dir(common);self.own=canonical_dir(own)
        need(self.tree.parent==self.worker and self.common==self.worker/'git-state' and self.own.parent==self.common/'worktrees','Unsafe','unsupported linked worktree layout')
        need(type(slug) is str and re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,95}',slug),'Unsafe','unsupported task slug')
        self.branch=branch or 'feature/'+slug
        need(type(self.branch) is str and re.fullmatch('feature/[A-Za-z0-9][A-Za-z0-9._-]{0,95}',self.branch),'Unsafe','unsupported feature branch')
        self.slug=slug;self.limits=limits;self.store=store
        need(not self.store.path.is_relative_to(self.worker),'Unsafe','store inside worker root')
        self.backend=backend_api.resolve_backend()
        self.git_calls=[]
        # Explicitly fixed protocol fields for this tiny fixture; no discovered agent-selected artifacts.
        prefix='.agent-delivery/dispatch/'+slug
        self.protocol=(Spec(prefix+'.md',True),Spec(prefix+'.summary.md',True),Spec(prefix+'.audit.md',False),
                       Spec(prefix+'.quality.json',True),Spec(prefix+'.quality-evidence/fixture/proof.txt',False)) if protocol is None else tuple(protocol)
        need(all(isinstance(x,Spec) and (x.name in (prefix+'.md',prefix+'.summary.md',prefix+'.audit.md',prefix+'.quality.json') or x.name.startswith(prefix+'.quality-evidence/')) and relative(x.name) and type(x.required) is bool and type(x.forbidden) is bool and not (x.required and x.forbidden) and type(x.cap) is int and 0<x.cap<=65536 for x in self.protocol)
             and len({x.name for x in self.protocol})==len(self.protocol),'Unsafe','unknown protocol spec')
        self.trusted_protected=None

    def scan(self,root,*,product=False):
        """Stat-only bounded whole tiny root. Reject links before ANY Git read.
        Expected skill links are metadata, never followed; Git topology itself admits no links.
        """
        result={};sizes=0
        def visit(fd,base):
            nonlocal sizes
            with os.scandir(fd) as rows:
                for row in rows:
                    name=relative(f'{base}/{row.name}' if base else row.name)
                    info=row.stat(follow_symlinks=False)
                    need(len(result)<self.limits.scan_files,'BudgetExceeded','scan file count')
                    result[name]=safe.fingerprint(info)
                    if stat.S_ISDIR(info.st_mode):
                        need(name.count('/')<20,'BudgetExceeded','directory depth')
                        child=os.open(row.name,safe.DIR_FLAGS,dir_fd=fd)
                        try:visit(child,name)
                        finally:os.close(child)
                    elif stat.S_ISLNK(info.st_mode):
                        need(product and name in safe.SKILL_LINKS and info.st_nlink==1,'Unsafe','unexpected symlink')
                        value=safe.product_value(root,name)
                        need(value is not None and value.startswith(b'link\0'),'Unsafe','changed skill link')
                    else:
                        need(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and not info.st_mode&(stat.S_ISUID|stat.S_ISGID|stat.S_ISVTX),'Unsafe','nonordinary or linked entry')
                        need(0<=info.st_size<=self.limits.per,'BudgetExceeded','scan individual bound')
                        sizes+=info.st_size
                        need(sizes<=self.limits.scan_total,'BudgetExceeded','scan aggregate bound')
                    if not product:
                        need(name not in ('objects/info/alternates','objects/info/http-alternates')
                             and not name.endswith('.promisor'),'Unsafe','unsupported external/promisor object topology')
        try:
            with safe.directory(root) as fd:visit(fd,'')
        except SnapshotFailure:raise
        except (OSError,safe.UnsafeRead) as exc:raise SnapshotFailure('Unsafe','linked or changed scan path') from exc
        return result

    def data(self,root,name,cap,*,executable=False,optional=False):
        relative(name)
        try:
            path=root/name
            with safe.directory(path.parent) as fd:
                info=os.stat(path.name,dir_fd=fd,follow_symlinks=False)
                need(stat.S_ISREG(info.st_mode) and info.st_nlink==1,'Unsafe','not ordinary one-link input')
                need(info.st_size<=cap,'BudgetExceeded','input exceeds remaining byte bound')
            data,identity,mode=safe.read_regular(path,root=root,cap=cap,executable=executable)
            return data,mode
        except FileNotFoundError as exc:
            if optional:return None,''
            raise SnapshotFailure('Missing','required value absent') from exc
        except safe.UnsafeRead as exc:
            raise SnapshotFailure('Changed' if 'changed' in str(exc).lower() else 'Unsafe','bounded input refused') from exc
        except OSError as exc:
            raise SnapshotFailure('Unsafe','nonordinary or linked input') from exc

    def protected(self,git_scan):
        """Only exact launcher-protected roots; structural pointers are typed bytes."""
        values={}
        dot,mode=self.data(self.tree,'.git',4096)
        need(dot==f'gitdir: {self.own}\n'.encode(),'Unsafe','unsupported dotgit pointer')
        values['dotgit','.git']=('pointer',mode,dot)
        comm,mode=self.data(self.own,'commondir',4096)
        need(comm==b'../..\n','Unsafe','unsupported commondir pointer')
        back,mode2=self.data(self.own,'gitdir',4096)
        need(back==f'{self.tree}/.git\n'.encode(),'Unsafe','unsupported gitdir pointer')
        values['own','commondir']=('pointer',mode,comm);values['own','gitdir']=('pointer',mode2,back)
        ownprefix=str(self.own.relative_to(self.common))+'/'
        for name in ('config','config.worktree','commondir'):
            data,mode=self.data(self.common,name,65_536,optional=name!='config')
            values['common',name]=('bytes' if data is not None else 'missing',mode,data)
        data,mode=self.data(self.own,'config.worktree',65_536,optional=True)
        values['own','config.worktree']=('bytes' if data is not None else 'missing',mode,data)
        for key in sorted(git_scan):
            if key in ('hooks','info') or key.startswith(('hooks/','info/')):
                meta=git_scan[key]
                if stat.S_ISDIR(meta[5]):values['common',key]=('directory','040000',None)
                else:
                    data,mode=self.data(self.common,key,65_536,executable=True)
                    values['common',key]=('bytes',mode,data)
        cfg=values['common','config'][2]
        parser=configparser.RawConfigParser(strict=True)
        try:parser.read_string(cfg.decode())
        except (ValueError,UnicodeError,configparser.Error) as exc:raise SnapshotFailure('Unsafe','unknown Git config') from exc
        allowed={'core':{'repositoryformatversion','filemode','bare','logallrefupdates','worktree','ignorecase','precomposeunicode','hookspath'},'user':{'name','email'},'extensions':{'objectformat'}}
        need(all(section in allowed and set(parser[section])<=allowed[section] for section in parser.sections()),'Unsafe','unsupported Git config directives')
        need(not parser.getboolean('core','bare',fallback=False),'Unsafe','unsupported bare worktree')
        wp=parser.get('core','worktree',fallback=None)
        need(wp is None or wp==str(self.worker/'sample'),'Unsafe','unexpected core.worktree')
        hooks=parser.get('core','hookspath',fallback=None)
        need(hooks is None or hooks=='/dev/null','Unsafe','unexpected hooks path')
        need(all(values[k][0]=='missing' for k in [('common','config.worktree'),('common','commondir'),('own','config.worktree')]),'Unsafe','unsupported additional Git config/topology')
        return values

    @staticmethod
    def identity(values):
        return {k:(v[0],v[1],sha(v[2]) if v[2] is not None else None) for k,v in values.items()}

    def bootstrap_trusted_synthetic(self):
        """Owner fixture only, before any role; not a live adoption operation."""
        need(self.trusted_protected is None,'Unsafe','bootstrap already fixed')
        self.scan(self.tree,product=True);gs=self.scan(self.common)
        self.trusted_protected=self.identity(self.protected(gs))

    def git(self,op,arg=None):
        """Fixed read only commands; output/time bounded, no shell or provider."""
        mapping={'stage':['ls-files','-z','--stage'],'paths':['ls-files','-z','--cached','--others','--exclude-standard'],
                 'head':['rev-parse','--verify','HEAD'],'branch':['symbolic-ref','--short','HEAD'],
                 'format':['rev-parse','--show-object-format'],'refs':['for-each-ref','--format=%(refname) %(objectname)','refs/heads'],'commit':['ls-tree','-r','-z','--full-tree',arg],'parents':['rev-list','--parents','-n','1',arg]}
        need(op in mapping and (arg is None if op not in ('commit','parents') else type(arg) is str and re.fullmatch('[a-f0-9]{40}|[a-f0-9]{64}',arg)),'Unsafe','nonallowlisted Git read')
        backend_api.verify_backend(self.backend)
        env=dict(backend_api.GIT_ENV,GIT_DIR=str(self.own),GIT_COMMON_DIR=str(self.common),GIT_WORK_TREE=str(self.tree))
        args=[self.backend['path'],'--no-optional-locks','-c','core.fsmonitor=false','-c','core.hooksPath=/dev/null','-c','core.pager=cat','-c','core.excludesFile=/dev/null','-c','core.attributesFile=/dev/null','-C',str(self.tree),*mapping[op]]
        self.git_calls.append(op)
        proc=subprocess.Popen(args,cwd=self.tree,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
        chunks={'out':bytearray(),'err':bytearray()};deadline=time.monotonic()+5
        try:
            with selectors.DefaultSelector() as select:
                select.register(proc.stdout,selectors.EVENT_READ,'out');select.register(proc.stderr,selectors.EVENT_READ,'err')
                while select.get_map():
                    remaining=deadline-time.monotonic();need(remaining>0,'BudgetExceeded','Git read deadline')
                    for key,_ in select.select(remaining):
                        piece=os.read(key.fileobj.fileno(),65536)
                        if not piece:select.unregister(key.fileobj);continue
                        chunks[key.data].extend(piece)
                        need(sum(len(v) for v in chunks.values())<=self.limits.git_output,'BudgetExceeded','Git output cap')
            need(proc.wait(timeout=max(.01,deadline-time.monotonic()))==0,'Unsafe','Git read refused')
        except (OSError,subprocess.TimeoutExpired,SnapshotFailure) as exc:
            try:os.killpg(proc.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            proc.wait()
            if isinstance(exc,SnapshotFailure):raise
            raise SnapshotFailure('Unsafe','Git read failed') from exc
        finally:proc.stdout.close();proc.stderr.close()
        backend_api.verify_backend(self.backend)
        return bytes(chunks['out'])

    def listing(self):
        stage=self.git('stage');paths=self.git('paths');head=self.git('head').decode().strip();branch=self.git('branch').decode().strip();fmt=self.git('format').decode().strip();refs_raw=self.git('refs')
        need(fmt in ('sha1','sha256') and branch==self.branch and re.fullmatch('[a-f0-9]'+('{40}' if fmt=='sha1' else '{64}'),head),'Unsafe','unknown branch/object format')
        staged={}
        for row in stage.split(b'\0'):
            if not row:continue
            meta,name=row.split(b'\t',1);mode,oid,level=meta.decode().split();name=relative(name.decode())
            need(level=='0' and mode in ('100644','100755','120000') and name not in staged,'Unsafe','unsupported staged mode/submodule/conflict')
            need(re.fullmatch('[a-f0-9]{'+str(len(head))+'}',oid),'Unsafe','unknown staged object')
            staged[name]=(mode,oid)
        names=sorted({relative(x.decode()) for x in paths.split(b'\0') if x})
        need(len(names)==len({x.casefold() for x in names}) and len(names)<=self.limits.files,'BudgetExceeded','candidate listing cap or collision')
        refs=[]
        for line in refs_raw.decode().splitlines():
            name,oid=line.split(' ',1)
            need(re.fullmatch('refs/heads/[A-Za-z0-9._/-]+',name) and re.fullmatch('[a-f0-9]{'+str(len(head))+'}',oid),'Unsafe','unknown branch ref')
            refs.append((name,oid))
        need(len(refs)==len({k for k,_ in refs}) and dict(refs).get('refs/heads/'+branch)==head,'Changed','feature ref/head mismatch')
        return (stage,paths,head,branch,fmt,staged,names,tuple(sorted(refs)))

    def capture(self,*,launch,phase,round=1,include_commit=False,generation=None):
        need(self.trusted_protected is not None,'Unsafe','trusted bootstrap missing')
        need(generation is None or type(generation) is str and re.fullmatch('[a-f0-9]{64}',generation),'Unsafe','unknown protected generation identity')
        need(type(launch) is str and re.fullmatch('[a-f0-9]{32}',launch) and phase in ('pre','post','review','closure','before_implement','after_implement','before_audit','after_audit_accepted','after_audit_rejected','after_audit_unverified') and type(round) is int and 1<=round<=2,'Unsafe','unknown phase/launch identity')
        ps=self.scan(self.tree,product=True);gs=self.scan(self.common)
        protected=self.protected(gs)
        need(self.identity(protected)==self.trusted_protected,'Changed','protected metadata changed before Git read')
        listing=self.listing();_,_,head,branch,fmt,staged,names,refs=listing
        vals={};entries=[];total=0
        def add(root,name,kind,mode,data,blob=None):
            nonlocal total
            need(len(entries)<self.limits.files,'BudgetExceeded','snapshot item cap')
            size=len(data) if data is not None else 0;total+=size
            need(size<=self.limits.per and total<=self.limits.total,'BudgetExceeded','snapshot aggregate or individual cap')
            digest=sha(data) if data is not None else None
            if data is not None:vals[digest]=data
            entries.append(Entry(root,name,kind,mode,digest,size,blob))
        for (root,name),(kind,mode,data) in sorted(protected.items()):add(root,name,kind,mode,data)
        for name in names:
            if name not in ps:
                need(name in staged,'Changed','listed untracked file disappeared')
                add('product',name,'missing','',None);continue
            info=ps[name]
            if stat.S_ISLNK(info[5]):
                value=safe.product_value(self.tree,name)
                need(value is not None and value.startswith(b'link\0'),'Unsafe','unsupported link')
                data=value[5:];mode='120000';kind='link'
            else:
                remaining=min(self.limits.per,self.limits.total-total)
                need(info[2]<=remaining,'BudgetExceeded','candidate bytes exceed remaining budget')
                data,mode=self.data(self.tree,name,remaining,executable=True);kind='bytes'
            digest=hashlib.new(fmt,f'blob {len(data)}\0'.encode()+data).hexdigest()
            add('product',name,kind,mode,data,digest)
        for spec in self.protocol:
            data,mode=self.data(self.tree,spec.name,min(spec.cap,max(0,self.limits.total-total)),optional=not spec.required)
            need(not spec.forbidden or data is None,'Unsafe','forbidden protocol file present')
            add('protocol',spec.name,'bytes' if data is not None else 'missing',mode,data)
        committed=();commit_parents=()
        if include_commit:
            out=self.git('commit',head);rows=[]
            for row in out.split(b'\0'):
                if not row:continue
                meta,name=row.split(b'\t',1);mode,kind,oid=meta.decode().split()
                need(kind=='blob' and mode in ('100644','100755','120000') and re.fullmatch('[a-f0-9]{'+str(len(head))+'}',oid),'Unsafe','unsupported commit tree')
                rows.append((relative(name.decode()),mode,oid))
            committed=tuple(sorted(rows))
            ancestry=self.git('parents',head).decode().split()
            need(ancestry and ancestry[0]==head and all(re.fullmatch('[a-f0-9]{'+str(len(head))+'}',oid) for oid in ancestry),'Unsafe','unknown commit ancestry')
            commit_parents=tuple(ancestry[1:])
        need(self.listing()==listing,'Changed','Git listing changed during capture')
        need(self.scan(self.tree,product=True)==ps and self.scan(self.common)==gs,'Changed','filesystem drift during capture')
        entries=tuple(sorted(entries,key=lambda x:(x.root,x.name)))
        summary=next(x.sha256 for x in entries if x.root=='protocol' and x.name.endswith('.summary.md'))
        cm={x.name:(x.mode,x.blob) for x in entries if x.root=='product' and x.kind!='missing'}
        candidate=sha(json.dumps([str(self.tree),branch,self.slug,round,head,cm,summary],sort_keys=True).encode())
        content={'tree':str(self.tree),'branch':branch,'slug':self.slug,'round':round,'head':head,'format':fmt,'candidate':candidate,
                 'entries':[x.manifest() for x in entries],'backend':self.backend,'committed':committed,'generation':generation,'refs':refs,'commit_parents':commit_parents}
        semantic=sha(canon(content));manifest=canon(dict(content,semantic=semantic,launch=launch,phase=phase))
        need(len(manifest)<=self.limits.per and total+len(manifest)<=self.limits.total,'BudgetExceeded','manifest bound')
        for digest,data in vals.items():need(self.store.put(data)==digest,'Changed','content address mismatch')
        mid=self.store.put(manifest)
        return Snapshot(entries,str(self.tree),branch,self.slug,round,head,candidate,semantic,mid,len(manifest),launch,phase,fmt,committed,self.store,generation,refs,commit_parents)

def closure_matches(review,post,status_change_only):
    """Diagnostic only, no closure credit, no writes, no authority."""
    review.verify(phase='review');post.verify(phase='closure',launch=review.launch)
    need((review.tree_path,review.branch,review.slug,review.round,review.object_format)==(post.tree_path,post.branch,post.slug,post.round,post.object_format),'Changed','foreign closure identity')
    need(review.protected_map()==post.protected_map(),'Changed','protected closure metadata changed')
    before=review.candidate_map();after=post.candidate_map()
    need(set(before)==set(after) and all(before[k]==after[k] for k in before if k!='BACKLOG.md'),'Changed','reviewed product changed')
    need(before['BACKLOG.md'][0]==after['BACKLOG.md'][0]=='100644' and status_change_only(review.lookup('product','BACKLOG.md'),post.lookup('product','BACKLOG.md'),'task'),'Changed','not exact status-only closure')
    need(tuple(x for x in review.entries if x.root=='protocol')==tuple(x for x in post.entries if x.root=='protocol'),'Changed','stale handoff/quality bytes')
    need({k:(mode,oid) for k,mode,oid in post.committed}==after,'Changed','commit tree differs from captured bytes')
    oldrefs=dict(review.refs);newrefs=dict(post.refs);feature='refs/heads/'+review.branch
    need(set(oldrefs)==set(newrefs) and oldrefs.get(feature)==review.head and newrefs.get(feature)==post.head and all(newrefs[k]==v for k,v in oldrefs.items() if k!=feature) and post.commit_parents==(review.head,), 'Changed','closure ref or single-parent invariant differs')
    return {'status':'synthetic-status-only-comparison-match','authority':False,'audited_credit':False}
