"""Trusted host-only local closure execution. No CLI/provider or promotion.

Only the reviewed tiny linked-worktree adapter and cooperative exclusive
owner writer lease are supported. Git ref CAS is atomic; ref, index and
worktree are not one OS transaction. A durable unresolved marker precedes
all mutation and is retained permanently on uncertainty, with no rollback
or automatic retry. Other controller routes must honor this same lease.
"""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
import stat
import subprocess
import time

import protected_closure as closure

PROTOCOL = "protected-local-closure-execute/1"
CAP = 4 * 1024 * 1024


class Hold(ValueError):
    pass


def need(ok, reason):
    if not ok:
        raise Hold(reason)


def _birth(info):
    return [info.st_dev, info.st_ino, info.st_uid, stat.S_IFMT(info.st_mode)]


def _acl(fd):
    _, _, broker, _, _ = closure.modules()
    if os.uname().sysname == "Darwin":
        broker.backend_api.darwin_no_acl(fd)
    else:
        need(os.uname().sysname == "Linux", "Unsupported writer platform")


def private(fd, *, directory=False):
    i = os.fstat(fd)
    need((stat.S_ISDIR(i.st_mode) if directory else stat.S_ISREG(i.st_mode)) and
         i.st_uid == os.getuid() and not i.st_mode & 0o077 and
         (directory or i.st_nlink == 1), "Unsafe private lease state")
    _acl(fd)
    return i


def _new(fd, name, raw):
    need(type(raw) is bytes and 0 < len(raw) <= CAP, "Journal record bound")
    try:
        out = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                      0o600, dir_fd=fd)
    except FileExistsError as exc:
        raise Hold("Existing unresolved or consumed closure; no retry") from exc
    with os.fdopen(out, "wb") as stream:
        private(stream.fileno())
        stream.write(raw); stream.flush(); os.fsync(stream.fileno())
    os.fsync(fd)


def _exists(fd, name):
    try:
        os.stat(name, dir_fd=fd, follow_symlinks=False)
        return True
    except FileNotFoundError:
        return False


class WriterLease:
    """One owner-selected private root, actual common directory identity.

    Every trusted repository writer must use this same root and lock. A second
    root or hostile same-UID process is NOT prevented by this cooperative lock.
    Unresolved marker is repo-wide regardless of round/generation/task pin.
    """
    def __init__(self, root, adapter):
        _, _, _, safe, _ = closure.modules()
        self.root = Path(root)
        self.common = Path(adapter.broker.common)
        worker = Path(adapter.broker.worker)
        store = adapter.broker.store.path
        need(self.root.is_absolute() and
             all(not self.root.is_relative_to(p) and not p.is_relative_to(self.root)
                 for p in (worker, store)), "Writer lease overlaps worker or evidence")
        with safe.directory(self.root) as fd:
            self.identity = _birth(private(fd,directory=True))
        with safe.directory(self.common) as fd:
            i = os.fstat(fd)
            need(i.st_uid == os.getuid() and not i.st_mode & 0o022,
                 "Unsafe common Git directory")
            _acl(fd)
            self.repo_identity = _birth(i)
        self.key = closure.sha(closure.canon(self.repo_identity))
        self.active = "active-" + self.key

    def pin(self):
        return {"root_sha256": closure.sha(str(self.root).encode()),
                "root_identity": self.identity, "repository_identity": self.repo_identity}

    def verify(self, adapter, fd):
        _, _, _, safe, _ = closure.modules()
        need(_birth(private(fd,directory=True)) == self.identity and
             Path(adapter.broker.common) == self.common, "Changed lease identity")
        # Re-open by canonical name, not just an unlinked retained fd.
        with safe.directory(self.root) as other:
            need(_birth(private(other,directory=True)) == self.identity,"Replaced lease directory")
        with safe.directory(self.common) as other:
            info = os.fstat(other); _acl(other)
            need(_birth(info) == self.repo_identity and not info.st_mode & 0o022,
                 "Changed repository writer identity")

    @contextmanager
    def acquire(self, adapter):
        _, _, _, safe, _ = closure.modules()
        with safe.directory(self.root) as fd:
            self.verify(adapter,fd)
            lock = os.open("lock-"+self.key,os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
                           0o600,dir_fd=fd)
            try:
                private(lock)
                try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError as exc: raise Hold("Another repository writer owns lease") from exc
                need(not _exists(fd,self.active),"Unresolved repository closure; owner resolution required")
                yield fd
            finally:
                os.close(lock)


def execution_approval(transaction, lease, journal, timestamp):
    """Owner-authenticated execution bytes, separate from plan authorization.

    Fixed neutral host identity; timestamp is owner-pinned, no agent-author
    impersonation, commit signing or caller-controlled commit message.
    """
    p = closure.parse(transaction.raw)
    need(type(timestamp) is int and 0 < timestamp < 2**31, "Invalid commit timestamp")
    return closure.canon({"protocol":PROTOCOL,"kind":"approve-exact-local-closure-execution",
        "transaction":transaction.sha256,"owner_pin":p["owner_pin"],
        "repository":p["repository"],"task":p["task"],"expected_refs":p["expected_refs"],
        "feature_ref":p["feature_ref"],"parent":p["parents"][0],"tree":p["closure_tree"],
        "writer_lease":lease.pin(),"closure_journal_sha256":closure.sha(str(journal.path).encode()),
        "timestamp":timestamp,"execute":True})


class _Git:
    """Exact existing canonical direct Git backend, fixed operations only."""
    def __init__(self, adapter, deadline):
        self.adapter=adapter; self.broker=adapter.broker; self.deadline=deadline

    def _run(self, args, data=None, index=None):
        _, _, broker, _, _=closure.modules()
        backend=self.broker.backend
        broker.backend_api.verify_backend(backend)
        remain=self.deadline-time.monotonic()
        need(remain>0,"Closure Git deadline")
        env=dict(broker.backend_api.GIT_ENV,GIT_DIR=str(self.broker.own),
                 GIT_COMMON_DIR=str(self.broker.common),GIT_WORK_TREE=str(self.broker.tree))
        if index is not None:
            env["GIT_INDEX_FILE"]=str(index)
        cmd=[backend["path"],"--no-optional-locks","-c","core.fsmonitor=false",
             "-c","core.hooksPath=/dev/null","-c","core.pager=cat",
             "-c","core.attributesFile=/dev/null","-c","core.excludesFile=/dev/null",
             "-c","core.fsync=all","-c","core.fsyncMethod=fsync","-C",str(self.broker.tree),*args]
        try:
            result=subprocess.run(cmd,input=data,stdin=subprocess.DEVNULL if data is None else None,
                                  env=env,cwd=self.broker.tree,capture_output=True,check=False,
                                  timeout=min(5,remain))
        except (OSError,subprocess.TimeoutExpired) as exc:
            raise Hold("Git operation failed or timed out; retain unresolved lease") from exc
        broker.backend_api.verify_backend(backend)
        need(result.returncode==0 and len(result.stdout)<=CAP and not result.stderr,
             "Git operation refused; retain unresolved lease")
        return result.stdout

    def refs(self):
        raw=self._run(["for-each-ref","--format=%(refname) %(objectname) %(symref)"])
        result={}
        for line in raw.decode("ascii").splitlines():
            name,oid,sym=line.split(" ",2)
            need(not sym and re.fullmatch(r"refs/heads/[A-Za-z0-9._/-]+",name) and
                 name not in result and re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}",oid),
                 "Unsupported ref or symbolic ref")
            result[name]=oid
        need(0<len(result)<=256,"Full ref inventory bound")
        return result

    def head(self):
        return self._run(["symbolic-ref","HEAD"]).decode("ascii").strip(), \
               self._run(["rev-parse","--verify","HEAD"]).decode("ascii").strip()

    def write_object(self, fmt, kind, data):
        need(kind in ("blob","tree","commit") and type(data) is bytes and len(data)<=CAP,
             "Unapproved object write")
        expected=closure.git_object(fmt,kind,data)
        actual=self._run(["hash-object","-w","-t",kind,"--stdin"],data).decode("ascii").strip()
        need(expected==actual,"Git object identity mismatch")
        return actual

    def read_tree_index(self, tree, index):
        self._run(["read-tree","--reset",tree],index=index)

    def index(self,index=None):
        raw=self._run(["ls-files","--stage","-z"],index=index)
        result={}
        for row in raw.split(b"\0"):
            if row:
                meta,name=row.split(b"\t",1)
                mode,oid,stage=meta.decode("ascii").split()
                name=name.decode("ascii")
                need(stage=="0" and name not in result,"Unsupported index stage")
                result[name]=(mode,oid)
        return result

    def cas(self, expected, feature, new):
        need(self.refs()==expected and self.head()==(feature,expected[feature]),
             "Stale full ref inventory before CAS")
        lines=["start"]
        for name,oid in sorted(expected.items()):
            if name!=feature: lines.append(f"verify {name} {oid}")
        lines.extend((f"update {feature} {new} {expected[feature]}","prepare","commit",""))
        self._run(["update-ref","--no-deref","--stdin"],"\n".join(lines).encode("ascii"))

    def committed(self, head):
        return self._run(["cat-file","commit",head])


def _tree_objects(git,fmt,entries):
    # Same exact path/mode/OID rules as the prospective closure validator.
    expected=closure.tree_oid(fmt,entries)
    node={}
    for name,(mode,oid) in entries.items():
        branch=node
        for part in name.split("/")[:-1]: branch=branch.setdefault(part,{})
        branch[name.split("/")[-1]]=(mode,oid)
    def emit(branch):
        rows=[]
        for name,value in branch.items():
            is_dir=type(value) is dict
            mode,oid=("40000",emit(value)) if is_dir else value
            rows.append((name+("/" if is_dir else ""),mode.encode()+b" "+name.encode()+b"\0"+bytes.fromhex(oid)))
        return git.write_object(fmt,"tree",b"".join(row[1] for row in sorted(rows)))
    actual=emit(node)
    need(expected==actual,"Created tree differs from approved tree")
    return actual


def _file_identity(i):
    return (i.st_dev,i.st_ino,i.st_uid,i.st_gid,i.st_size,i.st_mtime_ns,i.st_ctime_ns,i.st_mode,i.st_nlink)


def _ordinary(parent,name):
    # Exact regular one-link file, no writable group/world or extended ACL.
    fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=parent)
    try:
        i=os.fstat(fd); _acl(fd)
        need(stat.S_ISREG(i.st_mode) and i.st_nlink==1 and i.st_uid==os.getuid() and
             not i.st_mode & (0o7000|0o022|0o111) and 0<=i.st_size<=CAP,"Unsafe closure file")
        with os.fdopen(os.dup(fd),"rb") as stream: data=stream.read(CAP+1)
        need(len(data)==i.st_size and _file_identity(os.fstat(fd))==_file_identity(i),"Closure file drift")
        return data,i
    finally: os.close(fd)


def _replace(directory,name,expected,new,nonce):
    _,_,_,safe,_=closure.modules()
    with safe.directory(directory) as fd:
        i=os.fstat(fd); _acl(fd)
        need(i.st_uid==os.getuid() and not i.st_mode&0o022,"Unsafe closure directory")
        old,old_stat=_ordinary(fd,name)
        need(old==expected,"Closure file changed before replace")
        tmp=".adl-closure-"+nonce+"-"+name
        out=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
        with os.fdopen(out,"wb") as stream:
            os.fchmod(stream.fileno(),stat.S_IMODE(old_stat.st_mode))
            _acl(stream.fileno())
            stream.write(new);stream.flush();os.fsync(stream.fileno())
        again,again_stat=_ordinary(fd,name)
        need(again==old and _file_identity(again_stat)==_file_identity(old_stat),"Closure file drift before replace")
        os.replace(tmp,name,src_dir_fd=fd,dst_dir_fd=fd)
        os.fsync(fd)
        after,_=_ordinary(fd,name)
        need(after==new,"Closure physical replace not verified")


def _post_view(adapter,view,entries,refs,head):
    fresh=adapter.capture(include_commit=True)
    need(fresh.candidate_map()==entries and fresh.protected_map()==view.protected_map() and
         fresh.refs==tuple(sorted(refs.items())) and fresh.head==head and
         fresh.branch==view.branch and fresh.slug==view.slug and fresh.round==view.round and
         fresh.generation==view.generation and fresh.launch==view.launch and fresh.phase==view.phase and
         tuple(e for e in fresh.entries if e.root=="protocol")==tuple(e for e in view.entries if e.root=="protocol"),
         "Physical reviewed tree, protocol or refs differ")
    return fresh


def execute(transaction, *, lease, closure_journal, execution_raw, execution_pin, timestamp, **current):
    """Execute only the exact owner-approved transaction under private lease.

    The caller is an already authenticated host/controller. Never call with
    worker-provided authorization, native custody, repo identity or lease root.
    Actual provider custody is validated by closure.prepare's host trust contract.
    A successful receipt proves local Git closure only, never promotion.
    """
    need(type(transaction) is closure.Transaction and type(lease) is WriterLease and
         type(closure_journal) is closure.ClosureJournal,"Trusted closure inputs required")
    adapter=current["adapter"]
    view=current["binding"].snapshot
    need(not lease.root.is_relative_to(closure_journal.path) and
         not closure_journal.path.is_relative_to(lease.root) and
         not lease.root.is_relative_to(current["journal"].path) and
         not current["journal"].path.is_relative_to(lease.root),"Closure lease overlaps journals")
    need(closure.digest(execution_pin) and closure.sha(execution_raw)==execution_pin and
         execution_raw==execution_approval(transaction,lease,closure_journal,timestamp),
         "Missing independently approved closure execution")
    p=closure.parse(transaction.raw)
    feature=p["feature_ref"]; expected=p["expected_refs"]; parent=p["parents"][0]
    fmt=p["object_format"]
    need(feature=="refs/heads/feature/"+view.slug and expected==dict(view.refs) and
         parent==view.head==expected.get(feature),"Foreign closure head/ref")
    entries={k:tuple(v) for k,v in p["closure_entries"].items()}
    reviewed=view.candidate_map()
    need(set(entries)==set(reviewed) and
         {k for k in entries if entries[k]!=reviewed[k]}=={"BACKLOG.md"} and
         closure.tree_oid(fmt,entries)==p["closure_tree"] and
         closure.tree_oid(fmt,reviewed)==p["reviewed_tree"],"Foreign closure tree")
    _,_,_,safe,_=closure.modules()
    deadline=time.monotonic()+60
    git=_Git(adapter,deadline)
    with lease.acquire(adapter) as fd:
        # No object/index/worktree/ref mutation before durable reservation.
        current["binding"].require_current(adapter)
        need(git.refs()==expected and git.head()==(feature,parent),"Pre-closure refs differ")
        key=closure.sha(closure.canon([p["repository"],p["task_pin"],p["task"],feature,
                                      p["round"],p["generation"]]))
        _new(fd,lease.active,closure.canon({"protocol":PROTOCOL,"status":"unresolved",
             "transaction":transaction.sha256,"execution_pin":execution_pin,"phase":key,
             "task":view.slug,"expected_refs":expected,"feature_ref":feature,"new_tree":p["closure_tree"]}))
        # The repo-wide marker must precede even the phase reservation so a
        # crash between the two cannot permit a later generation to proceed.
        reserved=closure_journal.reserve(transaction,**current)
        need(reserved["phase_key"]==key,"Foreign closure phase")
        # From here on any exception (including interruption or CAS failure)
        # leaves active state and phase reservation forever; no rollback/retry.
        lease.verify(adapter,fd)
        for path,(mode,oid) in entries.items():
            data=transaction.backlog_after if path=="BACKLOG.md" else view.lookup("product",path,cap=CAP)
            need(closure.git_object(fmt,"blob",data)==oid,"Reviewed blob differs from final tree")
            need(git.write_object(fmt,"blob",data)==oid,"Created blob mismatch")
        tree=_tree_objects(git,fmt,entries)
        need(tree==p["closure_tree"],"Created closure tree differs")
        identity=f"ADL Host Closure <closure@example.invalid> {timestamp} +0000"
        commit_bytes=(f"tree {tree}\nparent {parent}\nauthor {identity}\ncommitter {identity}\n\n"
                      f"ADL local closure: {view.slug}\n").encode("ascii")
        new=git.write_object(fmt,"commit",commit_bytes)
        _new(fd,"prepared-"+key,closure.canon({"transaction":transaction.sha256,"commit":new,"tree":tree}))
        index=lease.root/("index-"+key)
        need(not _exists(fd,index.name) and not _exists(fd,index.name+".lock"),"Foreign prepared index")
        git.read_tree_index(tree,index)
        need(git.index(index)==entries,"Prepared index differs from closure tree")
        prepared_index,_,_=safe.read_regular(index,root=lease.root,cap=CAP)
        need(not os.path.lexists(adapter.broker.own/"index.lock"),"Another Git index writer observed")
        with safe.directory(adapter.broker.own) as own:
            before_index,_=_ordinary(own,"index")
        current["binding"].require_current(adapter)
        lease.verify(adapter,fd)
        # The actual worktree and index are separately atomically replaced.
        # CAS must follow, then exact post verification; a crash between
        # operations is detected by the durable unresolved marker.
        old=view.lookup("product","BACKLOG.md")
        _replace(adapter.broker.tree,"BACKLOG.md",old,transaction.backlog_after,key)
        need(not os.path.lexists(adapter.broker.own/"index.lock"),"Another Git index writer observed")
        _replace(adapter.broker.own,"index",before_index,prepared_index,key)
        _post_view(adapter,view,entries,expected,parent)
        need(git.index()==entries and git.refs()==expected,"Pre-CAS physical state differs")
        lease.verify(adapter,fd)
        git.cas(expected,feature,new)
        after_refs=dict(expected);after_refs[feature]=new
        result=_post_view(adapter,view,entries,after_refs,new)
        need(result.commit_parents==(parent,) and {n:(m,o) for n,m,o in result.committed}==entries and
             git.committed(new)==commit_bytes and git.index()==entries and git.refs()==after_refs and
             git.head()==(feature,new),"Post-CAS parent/tree/index/ref verification failed")
        lease.verify(adapter,fd)
        receipt={"protocol":PROTOCOL,"status":"local-closure-verified",
            "transaction":transaction.sha256,"execution_pin":execution_pin,"phase_key":key,
            "old_head":parent,"new_head":new,"tree":tree,"feature_ref":feature,
            "refs":after_refs,"physical_manifest":result.manifest_id,
            "local_closure_verified":True,"audit_credit":False,"promotion":False,"release":False}
        _new(fd,"completed-"+key,closure.canon(receipt))
        os.unlink(lease.active,dir_fd=fd);os.fsync(fd)
        return receipt
