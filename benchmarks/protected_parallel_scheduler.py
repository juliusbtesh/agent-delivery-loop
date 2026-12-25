"""Trusted in-process parallel scheduler for the supported R0/R1 data roles.

One registered owner coordinator, one shared reviewed NativeDriver, per-repo
WriterLease and existing task RoleJournal. No arbitrary worker commands, no
external CLI authority, no closure/promotion. Unknown custody stops new work;
already-owned bounded native captures may finish before the durable run holds.
"""
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from pathlib import Path
import time
from uuid import uuid4

import scheduler as s
import delegate
import protected_native_capture as native
import protected_closure_execute as closure
import read_broker as broker


def parallel_pin(host,plan,leases):
    """Exact draft for independent owner coordinator approval; not authentication."""
    return broker.sha(broker.canon([host.manifest_ref,host.owner_runtime_pin,
            s.quality.digest(s.quality.canonical(plan)),
            sorted((tree,lease.pin()) for tree,lease in leases.items()),
            "owner-authorized-distinct-repository-native-overlap"]))


def execute(plan,root,host,ref,leases,owner_pin):
    host,jobs=s.protected_plan(plan,root,host,ref)
    cap=plan["resource_limits"]["sessions"]
    s.need(type(cap) is int and 2<=cap<=host.registration.session_limit,"explicit parallel session cap required")
    s.need(type(leases) is dict and set(leases)==set(host.tasks) and
           all(type(lease) is closure.WriterLease for lease in leases.values()),
           "missing exact repository writer leases")
    s.need(type(owner_pin) is str and owner_pin==parallel_pin(host,plan,leases),"parallel owner pin mismatch")
    driver=getattr(host.runtime.capture,"__self__",None)
    s.need(isinstance(driver,native.NativeDriver) and host.runtime.native_profile_sha256==driver.profile_sha256,
           "parallel route requires reviewed native supervisor, no fallback")
    repo_roots={}; repo_workers={}
    all_private=[]; task_private=[]
    for tree,task in host.tasks.items():
        lease=leases[tree]
        s.need(type(lease) is closure.WriterLease and lease.common==task.adapter.broker.common,
               "foreign repository writer lease")
        repo=next(j["repository"] for j in jobs.values() if j["worktree"]==tree)
        prior=repo_roots.setdefault(repo,(lease.root,lease.repo_identity))
        s.need(prior==(lease.root,lease.repo_identity),"same repo requires same exclusive writer root")
        worker=task.adapter.broker.worker
        s.need(repo_workers.setdefault(repo,worker)==worker,"same repo requires one worker root")
        task_private.extend((task.adapter.broker.store.path,task.journal,task.typed_journal))
        all_private.extend((worker,task.adapter.broker.store.path,task.journal,task.typed_journal))
        s.need(not s.within(root,lease.root) and not s.within(lease.root,root),"scheduler state overlaps writer lease")
    workers=list(repo_workers.values())
    disjoint=lambda a,b:not s.within(a,b) and not s.within(b,a)
    s.need(all(disjoint(a,b) for i,a in enumerate(workers) for b in workers[i+1:]),
           "distinct repositories need disjoint worker roots")
    s.need(all(disjoint(a,b) for i,a in enumerate(task_private) for b in task_private[i+1:]) and
           all(disjoint(a,b) for a in task_private for b in workers),"task custody roots overlap")
    roots=[v[0] for v in repo_roots.values()]
    s.need(len(roots)==len(set(roots)) and all(not s.within(a,b) and not s.within(b,a)
           for i,a in enumerate(roots) for b in roots[i+1:]),"distinct repositories need disjoint writer lease roots")
    s.need(all(not s.within(a,b) and not s.within(b,a) for a in roots for b in all_private),
           "writer lease overlaps task custody")
    s.need(all(disjoint(driver.profile.evidence_root,p) for p in all_private+roots+[root]) and
           all(disjoint(p,w) for p in (driver.profile.account,driver.profile.metadata,driver.profile.flags)
               for w in workers),"native evidence/input overlaps another worker")
    # Preflight leases before actual launch. Reacquire per role and hold
    # through all immutable captures/checks/apply. No other writers authorized.
    for tree,task in host.tasks.items():
        with leases[tree].acquire(task.adapter):pass
    abort=host.enable_parallel(cap)
    driver.bind_parallel_abort(abort)
    states={key:{"state":"queued","role":job["role"],"repository":job["repository"]}
            for key,job in jobs.items()}
    report={"status":"running","jobs":states,"authority":False,"peak_role_leases":0}
    deadline=time.monotonic()+plan["run_timeout_seconds"]
    active={};held=False

    def request_for(key):
        j=jobs[key]
        return dict(job_id=key,role=j["role"],provider=j["provider"],model=j["model"],effort=j["effort"],
                    timeout_seconds=j["timeout_seconds"],worktree=j["worktree"],slug=j["slug"])

    def invoke(key,grant,token,run):
        started=time.monotonic_ns()
        try:
            task=host.tasks[grant.worktree]
            with leases[grant.worktree].acquire(task.adapter):
                remaining=int(deadline-time.monotonic())
                s.need(remaining>0 and not abort.is_set(),"parallel custody halted before leased role")
                result=delegate.protected_role(host,ref,request_for(key),lease=token,run=run,max_timeout=remaining)
            host.release(grant,token,run)
            return result,started,time.monotonic_ns()
        except BaseException:
            # Set immediately (do not wait for coordinator poll).
            host.halt_parallel()
            raise

    with s.RunStore(root,jobs,plan) as store:
        report["run_id"]=store.run_id
        store.snapshot(report)
        pool=ThreadPoolExecutor(max_workers=cap)
        try:
            while active or any(row["state"]=="queued" for row in states.values()):
                if time.monotonic()>=deadline and active:
                    held=True;host.halt_parallel()
                # Reap first; don't launch after known unresolved custody.
                for key,future in list(active.items()):
                    if not future.done():continue
                    active.pop(key)
                    try:
                        result,started,ended=future.result()
                        states[key].update(result=result,started_ns=started,ended_ns=ended,lease_status="released",
                                           state="accepted" if result["status"]=="implementation_candidate" else "blocked")
                    except BaseException as exc:
                        held=True;host.halt_parallel()
                        states[key].update(state="unresolved",lease_status="unresolved",reason=type(exc).__name__)
                    store.snapshot(report)
                if abort.is_set():held=True
                if not held and time.monotonic()<deadline:
                    chosen=s.quality.select_ready(s.graph_rows(jobs,states),plan["resource_limits"])
                    for key in chosen:
                        if abort.is_set() or time.monotonic()>=deadline:break
                        grant=host.registration.role(**request_for(key))
                        token=uuid4().hex
                        states[key].update(state="running",lease=token,lease_status="held")
                        store.snapshot(report)  # Durable lease before worker thread.
                        try:
                            host.claim(grant,token,store.run_id)
                            active[key]=pool.submit(invoke,key,grant,token,store.run_id)
                            report["peak_role_leases"]=max(report["peak_role_leases"],len(active))
                            store.snapshot(report)
                        except BaseException as exc:
                            held=True;host.halt_parallel()
                            states[key].update(state="unresolved",lease_status="unresolved",reason=type(exc).__name__)
                            store.snapshot(report)
                            break
                if not active:
                    break
                wait(tuple(active.values()),timeout=.05,return_when=FIRST_COMPLETED)
        except BaseException:
            held=True;host.halt_parallel()
            for key in active:
                states[key].update(state="unresolved",lease_status="unresolved",reason="Coordinator interrupted")
            report["status"]="held_for_owner"
            store.finish(report,resolved=False)
            raise
        finally:
            # Trusted reviewed native supervisor enforces process deadlines.
            # Python cannot kill a dishonest/hung host hook; external owner
            # supervision must kill the coordinator, preserving active marker.
            pool.shutdown(wait=True,cancel_futures=False)
        for row in states.values():
            if row["state"]=="queued":
                row.update(state="blocked",reason="Unresolved custody" if held else "No accepted closure/dependency or budget")
            elif row["state"]=="accepted":
                row["state"]="implementation_candidate"
        report["status"]="held_for_owner" if held else "held_closure_required"
        store.finish(report,resolved=not held)
        return report
