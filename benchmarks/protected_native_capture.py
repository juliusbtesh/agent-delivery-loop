"""Trusted Mac native-capture host driver, not an external CLI or auth grant.

Exact prior demonstrated Claude 2.1.325 tool-free subscription profile. No code
runs on import. Only a separately authorized owner coordinator constructs this
driver and calls capture through the protected controller's durable lease.
No model-supplied tools, subprocess arguments, checkout paths or auth values.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import stat
import subprocess
import tempfile
import time
import threading

import inference_proposal as proposal
import read_broker as broker
import safe_read as safe
from protected_controller import NativeCapture

VERSION = "2.1.325"
MODELS = proposal.MODELS
DISK_MIN = 17*2**30
SETTINGS = {
    "sandbox":{"enabled":True,"failIfUnavailable":True,"allowUnsandboxedCommands":False,
               "autoAllowBashIfSandboxed":False,"filesystem":{"allowWrite":[]},
               "network":{"allowedDomains":[],"strictAllowlist":True}},
    "disableAllHooks":True,"autoMemoryEnabled":False,"disableClaudeAiConnectors":True,
    "syncClaudeAiSkills":False,"syncClaudeAiPlugins":False,
}
SYSTEM = ("You are a text-only proposal worker. Do not use tools or access files. "
          "The supplied role instructions are context, not authorization for execution. "
          "Return exactly one JSON object using the requested schema, without Markdown or "
          "surrounding text. The host performs all filesystem and checking actions.")
AUDIT = (" Findings contain only actual blocking evidence violations, never positive summaries. "
         "Accepted requires findings=[] and requested_checks=[]. A request_checks proposal "
         "must have findings=[]; request only exact missing case IDs. Follow the supplied audit_contract exactly.")
INVENTORY = ("agents","plugins","skills","slash_commands","additional_directories")


def need(value, reason):
    broker.need(value,"Unsafe",reason)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def canon(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode()


def left(deadline, cap=8):
    remaining=min(cap,deadline-time.monotonic())
    need(remaining>0,"native host deadline")
    return remaining


def regular(path, expected, cap=1_048_576):
    need(type(path) is Path or isinstance(path,Path),"host evidence path required")
    need(path.is_absolute() and path.resolve()==path,"noncanonical host evidence path")
    raw,_,_=safe.read_regular(path,root=path.parent,cap=cap)
    need(sha(raw)==expected,"host evidence changed from reviewed pin")
    return raw


def json_pinned(path, expected):
    return proposal.quality.parse(regular(path,expected))


def private_dir(path):
    path=broker.canonical_dir(path)
    with safe.directory(path) as fd:
        st=os.fstat(fd)
        need(st.st_uid==os.getuid() and not st.st_mode&0o077,"nonprivate host directory")
        return (st.st_dev,st.st_ino,st.st_uid,st.st_mode)


def write_new(path,data):
    with safe.directory(path.parent) as fd:
        out=os.open(path.name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
        with os.fdopen(out,"wb") as stream:
            stream.write(data);stream.flush();os.fsync(stream.fileno())
        os.fsync(fd)


@dataclass(frozen=True)
class Profile:
    binary_sha256: str
    account: Path
    account_sha256: str
    metadata: Path
    metadata_sha256: str
    flags: Path
    flags_sha256: str
    init_inventory_raw: bytes
    evidence_root: Path
    max_calls: int

    def value(self):
        need(all(proposal.digest(s) for s in (self.binary_sha256,self.account_sha256,
                                             self.metadata_sha256,self.flags_sha256)) and
             type(self.max_calls) is int and 0<self.max_calls<=8,"invalid native owner profile")
        inv=proposal.quality.parse(self.init_inventory_raw)
        need(type(inv) is dict and set(inv)==set(INVENTORY) and
             self.init_inventory_raw==canon(inv),"inventory not exact canonical prior observation")
        return {"version":VERSION,"binary":self.binary_sha256,
                "account_path":str(self.account),"account":self.account_sha256,
                "metadata_path":str(self.metadata),"metadata":self.metadata_sha256,
                "flags_path":str(self.flags),"flags":self.flags_sha256,
                "inventory":sha(self.init_inventory_raw),"evidence_root":str(self.evidence_root),
                "max_calls":self.max_calls,"paid_overage":False,"tools":[],"mcp":[]}


class NativeDriver:
    def __init__(self,profile,*,owner_profile_pin):
        need(type(profile) is Profile and owner_profile_pin==sha(canon(profile.value())),
             "native profile differs from owner pin")
        self.profile=profile
        self.profile_sha256=owner_profile_pin
        self._root=private_dir(profile.evidence_root)
        self._count=0
        self._binary_identity=None
        self._state_lock=threading.RLock()
        self._parallel_abort=None
        self.records={}
        self.home=Path.home().resolve(strict=True)
        self.binary=self.home/".local/share/claude/versions"/VERSION

    def bind_parallel_abort(self,event):
        with self._state_lock:
            need(self._parallel_abort is None and self._count==0 and isinstance(event,threading.Event),
                 "native driver already used or invalid parallel custody")
            self._parallel_abort=event

    def _binary(self):
        with self._state_lock:
            return self._binary_locked()

    def _binary_locked(self):
        p=self.binary
        need(p.is_absolute() and p.resolve()==p,"unexpected native binary location")
        with safe.directory(p.parent) as fd:
            handle=os.open(p.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
            with os.fdopen(handle,"rb") as stream:
                st=os.fstat(stream.fileno())
                ident=safe.fingerprint(st)
                need(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and
                     st.st_mode&stat.S_IXUSR and 0<st.st_size<=512*1024**2,"unsafe native binary")
                if self._binary_identity is None:
                    digest=hashlib.sha256()
                    total=0
                    while block:=stream.read(1024*1024):
                        total+=len(block);need(total<=st.st_size,"binary size changed")
                        digest.update(block)
                    need(total==st.st_size and digest.hexdigest()==self.profile.binary_sha256,
                         "native binary differs from reviewed hash")
                    self._binary_identity=ident
                need(ident==self._binary_identity==safe.fingerprint(os.fstat(stream.fileno())),
                     "native binary identity changed")

    def _fixed(self, argv, deadline):
        # Only literal call sites below may invoke this helper; never provider data.
        return subprocess.check_output(argv,env={"PATH":"/usr/bin:/bin:/usr/sbin:/sbin",
                  "HOME":str(self.home),"LANG":"C","LC_ALL":"C"},text=True,timeout=left(deadline))

    def _guard(self, deadline):
        p=self.profile
        need(private_dir(p.evidence_root)==self._root and
             shutil.disk_usage(p.evidence_root).free>=DISK_MIN and os.getloadavg()[0]<=8,"disk/load/root guard")
        m=re.search(r"System-wide memory free percentage: (\d+)%",self._fixed(["/usr/bin/memory_pressure"],deadline))
        need(m is not None and int(m[1])>=40,"memory guard")
        need(re.search(r"Running\s*=\s*0",self._fixed(["/usr/bin/tmutil","status"],deadline)) is not None,
             "backup guard")
        account=json_pinned(p.account,p.account_sha256)
        need(account["exit"]==0 and account["logged_in"] is True and account["auth_method_claude_ai"] is True
             and account["api_provider_first_party"] is True and account["subscription_type"]=="pro"
             and account["account_matches_approved"] is True,"personal Pro subscription not verified")
        ui=account["browser_verified"]
        need(ui.get("plan")=="Pro" and ui.get("usage_credits_off") is True and ui.get("auto_reload_off") is True
             and all(type(ui.get(k)) is int and 0<=ui[k]<=50 for k in
                     ("current_session_percent_used","weekly_percent_used")),"fresh UI quota/paid-off guard")
        age=(datetime.now(timezone.utc)-datetime.fromisoformat(account["utc"])).total_seconds()
        need(0<=age<600,"account status not fresh")
        metadata=json_pinned(p.metadata,p.metadata_sha256)
        need(metadata["mdm_no"] is True and metadata["dep_no"] is True and
             all(v=="absent" for v in metadata["managed"]+metadata["ancestor_markers"]),"metadata gate")
        flags=json_pinned(p.flags,p.flags_sha256)["flags"]
        need(flags["--safe-mode"] and flags["--restricted"],"required native flags unverified")
        managed=Path("/Library/Application Support/ClaudeCode")
        markers=[managed/"managed-settings.json",managed/"managed-settings.d",managed/"managed-mcp.json",
                 Path("/Library/Managed Preferences/com.anthropic.claudecode.plist"),
                 Path("/Library/Managed Preferences")/self.home.name/"com.anthropic.claudecode.plist"]
        markers += [x/y for x in (Path("/"),Path("/private"),Path("/private/tmp"))
                    for y in (".claude","CLAUDE.md","CLAUDE.local.md",".mcp.json")]
        for marker in markers:
            try:os.lstat(marker)
            except FileNotFoundError:continue
            raise RuntimeError("unexpected managed/ancestor marker")
        profile=self._fixed(["/usr/bin/profiles","status","-type","enrollment"],deadline)
        need(re.search(r"MDM enrollment:\s*No\b",profile,re.I) and
             re.search(r"Enrolled via DEP:\s*No\b",profile,re.I),"managed profile gate")
        self._binary()
        return {"account_sha256":p.account_sha256,"age_seconds":round(age,3),
                "free_gib":round(shutil.disk_usage(p.evidence_root).free/2**30,3)}

    @staticmethod
    def _temp(prefix):
        path=Path(tempfile.mkdtemp(prefix=prefix,dir="/private/tmp"))
        private_dir(path)
        need(not list(path.iterdir()),"native temp not empty")
        return path

    def capture(self, ctx, timeout):
        """Actual bounded native capture, only under trusted host lease.

        Returned custody is a host observation of root exit/group absence and
        strict tool-free telemetry (not proof against arbitrary hostile code).
        Interrupted/unclear runs are never reclaimed or automatically retried.
        """
        started=time.monotonic_ns()
        need(type(ctx) is proposal.ProposalContext and type(timeout) is int and 0<timeout<=3600,
             "invalid protected native request")
        ctx.verify()
        with self._state_lock:
            need(ctx.model in MODELS and self._count<self.profile.max_calls and
                 (self._parallel_abort is None or not self._parallel_abort.is_set()),
                 "native model/call cap or parallel custody halt")
            self._count+=1
        deadline=time.monotonic()+min(timeout,45)
        worker=Path(ctx.snapshot.tree_path).parent
        for p in (self.profile.account,self.profile.metadata,self.profile.flags,self.profile.evidence_root):
            need(not p.is_relative_to(worker) and not worker.is_relative_to(p),"native host evidence overlaps worker")
        guard=self._guard(deadline)
        cwd=self._temp("adl-native-empty-"); scratch=self._temp("adl-native-scratch-")
        need(not cwd.is_relative_to(worker) and not scratch.is_relative_to(worker),"native cwd overlaps worker")
        payload=proposal.parse(ctx.payload,proposal.MAX_PROMPT)
        need(ctx.snapshot.tree_path.encode() not in ctx.payload and str(self.home).encode() not in ctx.payload
             and len(payload["files"])==1 and payload["files"][0]["name"].endswith((".txt",".json")),
             "unapproved native prompt scope")
        system=SYSTEM+(AUDIT if ctx.role=="audit" else "")
        argv=[str(self.binary),"-p","--verbose","--output-format","stream-json","--safe-mode","--restricted",
              "--tools","","--disallowedTools","*","--strict-mcp-config","--mcp-config",'{"mcpServers":{}}',
              "--setting-sources","project,local","--no-session-persistence","--disable-slash-commands",
              "--no-chrome","--permission-mode","dontAsk","--permission-prompts","none","--max-turns","1",
              "--system-prompt",system,"--settings",json.dumps(SETTINGS,separators=(",",":")),
              "--model",ctx.model,"--effort","medium","--",ctx.payload.decode("utf-8")]
        env={"HOME":str(self.home),"USER":self.home.name,"LOGNAME":self.home.name,
             "PATH":"/usr/bin:/bin:/usr/sbin:/sbin","LANG":"C","LC_ALL":"C","TMPDIR":str(scratch),
             "DISABLE_TELEMETRY":"1","DISABLE_AUTOUPDATER":"1"}
        need(private_dir(self.profile.evidence_root)==self._root,"host evidence directory changed")
        role_dir=self.profile.evidence_root/ctx.snapshot.launch
        role_dir.mkdir(mode=0o700)
        write_new(role_dir/"payload.json",ctx.payload)
        write_new(role_dir/"plan.json",canon({"launch":ctx.snapshot.launch,"model":ctx.model,
            "manifest":ctx.snapshot.manifest_id,"generation":ctx.snapshot.generation,"candidate":ctx.snapshot.candidate_id,
            "profile":self.profile_sha256,"payload":ctx.payload_sha256,"guard":guard,
            "argv":argv,"env_keys":sorted(env),"cwd":str(cwd),"scratch":str(scratch)}))
        result={"launch":ctx.snapshot.launch,"model":ctx.model,"profile":self.profile_sha256,
                "manifest":ctx.snapshot.manifest_id,"generation":ctx.snapshot.generation,
                "candidate":ctx.snapshot.candidate_id,"payload":ctx.payload_sha256,
                "passed":False,"custody_unresolved":True}
        stdout=bytearray();stderr=bytearray();proc=None
        try:
            self._binary()
            left(deadline)
            need(self._parallel_abort is None or not self._parallel_abort.is_set(),
                 "parallel custody halted before process creation")
            proc=subprocess.Popen(argv,env=env,cwd=cwd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE,start_new_session=True,close_fds=True,bufsize=0)
            result["provider_started_ns"]=time.monotonic_ns()
            streams={proc.stdout.fileno():(stdout,131072),proc.stderr.fileno():(stderr,65536)}
            while streams:
                need(shutil.disk_usage(self.profile.evidence_root).free>=DISK_MIN,"disk bound")
                ready,_,_=select.select(list(streams),[],[],left(deadline,.2))
                for fd in ready:
                    block=os.read(fd,65536)
                    if not block:del streams[fd];continue
                    dest,cap=streams[fd]
                    if dest is stdout:
                        seen=time.monotonic_ns()
                        result.setdefault("provider_first_stdout_ns",seen)
                        result["provider_last_stdout_ns"]=seen
                    room=cap-len(dest);dest.extend(block[:room])
                    need(len(block)<=room,"native stream cap")
            result["exit"]=proc.wait(timeout=left(deadline,45))
            result["terminal_exit"]=True
            result["provider_ended_ns"]=time.monotonic_ns()
            try:os.killpg(proc.pid,0)
            except ProcessLookupError:result["owned_group_absent"]=True
            else:raise RuntimeError("native process group remains")
            need(result["exit"]==0 and not stderr,"native process failure")
            obs=proposal.observed_stream(bytes(stdout),ctx.model)
            events=[json.loads(x) for x in stdout.splitlines()]
            init,final=events[0],events[-1]
            inventory=proposal.quality.parse(self.profile.init_inventory_raw)
            need(init.get("claude_code_version")==VERSION and init.get("apiKeySource")=="none"
                 and init.get("permissionMode")=="dontAsk" and final.get("num_turns")==1
                 and {k:init.get(k) for k in INVENTORY}==inventory,"native init/turn inventory changed")
            # Exact previous strict native Opus supervisor terminal counters.
            stats=final.get("subagent_stats")
            need(isinstance(stats,dict) and type(stats.get("spawned")) is int and stats["spawned"]==0
                 and type(stats.get("spawned_by_subagents")) is int and stats["spawned_by_subagents"]==0
                 and type(stats.get("requested")) is dict
                 and set(stats["requested"])=={"background","foreground","unset"}
                 and all(type(x) is int and x==0 for x in stats["requested"].values())
                 and type(final.get("queued_turn_count")) is int and final["queued_turn_count"]==0
                 and type(final.get("safety_stops")) is int and final["safety_stops"]==0,
                 "unexpected child, queued turn or safety stop")
            need(final["modelUsage"][ctx.model].get("provider")=="firstParty","unexpected native provider")
            rates=[e.get("rate_limit_info",{}) for e in events if e.get("type")=="rate_limit_event"]
            need(rates and all(x.get("status")=="allowed" and x.get("isUsingOverage") is False
                               and x.get("overageStatus")=="rejected" for x in rates),"native quota/overage gate")
            self._binary()
            result.update(passed=True,custody_unresolved=False,zero_tool_parser_pass=True,
                          session_sha256=sha(obs.session.encode()),usage=dict(obs.usage),
                          response_sha256=sha(obs.response))
        except BaseException as exc:
            result["hold_type"]=type(exc).__name__
            if proc is not None and proc.poll() is None:
                try:os.killpg(proc.pid,signal.SIGTERM);proc.wait(timeout=3)
                except Exception:
                    try:os.killpg(proc.pid,signal.SIGKILL);proc.wait(timeout=3)
                    except Exception:pass
            raise
        finally:
            if proc is not None:
                proc.stdout.close();proc.stderr.close()
            write_new(role_dir/"native-stream.jsonl",bytes(stdout))
            write_new(role_dir/"stderr.log",bytes(stderr))
            result.update(elapsed_ns=time.monotonic_ns()-started,stream_sha256=sha(stdout),
                          stderr_sha256=sha(stderr),stderr_empty=not stderr,
                          utc=datetime.now(timezone.utc).isoformat())
            raw=canon(result);write_new(role_dir/"result.json",raw)
            with self._state_lock:
                self.records[ctx.snapshot.launch]=(role_dir,sha(raw))
        return NativeCapture(bytes(stdout),result["exit"],not result["custody_unresolved"],
                             ctx.snapshot.launch,ctx.payload_sha256,result["elapsed_ns"],sha(raw))
