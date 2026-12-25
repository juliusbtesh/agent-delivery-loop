"""Local scheduler: real Git topology, real subprocesses, stand-ins only (no provider or network)."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import test_quality as fixtures

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/delivery-loop/scripts"))
import scheduler as s
sys.path.pop(0)

STANDIN = """import hashlib, json, os, pathlib, subprocess, sys, time
job = json.loads(sys.argv[1])
mode = sys.argv[2]
if mode == 'timeout':
    subprocess.Popen([sys.executable, '-c',
        'import time,pathlib;time.sleep(3);pathlib.Path("late").touch()'])
    time.sleep(20)
if mode == 'malformed':
    print('not a receipt')
    sys.exit(0)
if mode == 'blocked':
    print(json.dumps(dict(status='blocked', role=job['role'], provider=job['provider'],reason='fixture blocker')))
    sys.exit(2)
started = time.time_ns()
time.sleep(.20)
candidate = hashlib.sha256(job['worktree'].encode()).hexdigest()
if mode == 'stale' and job['role'] == 'audit':
    candidate = '0'*64
reply = dict(status='completed', exit_code=0, role=job['role'], provider=job['provider'],
             worktree=job['worktree'],slug=job['slug'],candidate=candidate)
if job['role'] == 'audit':
    reply.update(verdict='accepted',closure='committed',audited_commit='a'*40,head='a'*40,
                 owed_verification=[] if mode != 'owed' else ['real deployment'])
pathlib.Path(job['id']+'.timing').write_text(json.dumps([started,time.time_ns()]))
print(json.dumps(reply))
"""


def git(path, *args):
    return subprocess.run(["git", "-C", str(path), *args], capture_output=True, check=True,
                          text=True, env=s.delegate.git_environment()).stdout.strip()


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.states = self.root / "states"
        self.a = self.repo("a")
        self.b = self.repo("b")
        self.modes = {}

    def repo(self, name):
        repo = self.root / ("repo-" + name)
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        (repo / "seed").write_text("seed")
        git(repo, "add", "seed")
        git(repo, "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid",
            "commit", "-qm", "Seed")
        return self.worktree(repo, name)

    def worktree(self, repo, name):
        tree = self.root / ("tree-" + name)
        git(repo, "worktree", "add", "-q", "-b", "feature/" + name, str(tree), "main")
        return tree

    def pair(self, key, tree, deps=(), heavy=0, timeout=5):
        base = dict(worktree=str(tree), slug="task", provider="claude", model=None,
                    effort=None, timeout_seconds=timeout, paths=["src/app"],
                    resources={"sessions":1,"heavy":heavy})
        return [dict(base, id=key+"-impl", role="implement", depends_on=list(deps)),
                dict(base, id=key+"-audit", role="audit", depends_on=[key+"-impl"])]

    def plan(self, jobs, cap=2):
        return {"version":1,"continue_independent":True,"run_timeout_seconds":20,
                "resource_limits":{"sessions":cap,"heavy":1},"jobs":jobs}

    def cmd(self, job):
        return [sys.executable, "-c", STANDIN, json.dumps(job), self.modes.get(job["id"],"ok")]

    def execute(self, plan):
        return s.execute(plan, self.states, _command=self.cmd, _outer_grace=.15)

    def timing(self, tree, job):
        return json.loads((tree / (job+".timing")).read_text())

    def test_distinct_repositories_overlap_and_dependencies_wait(self):
        report = self.execute(self.plan(self.pair("a", self.a)+self.pair("b",self.b)))
        self.assertEqual(report["status"],"completed",report)
        a,b = self.timing(self.a,"a-impl"),self.timing(self.b,"b-impl")
        self.assertLess(max(a[0],b[0]),min(a[1],b[1]))
        self.assertGreaterEqual(self.timing(self.a,"a-audit")[0],a[1])
        self.assertFalse((self.states/"active.json").exists())
        self.assertEqual(report["jobs"]["a-impl"]["verified_outcome"], "implementation_candidate")
        self.assertEqual(report["jobs"]["a-audit"]["verified_outcome"], "audited_candidate")
        saved = self.states/"runs"/report["run_id"]/"state.json"
        self.assertEqual(json.loads(saved.read_text()),report)
        self.assertTrue(all(r["lease"] and r["launcher_pid"] and r["lease_status"] == "released"
                            for r in report["jobs"].values()))

    def test_same_real_repository_serialized_despite_distinct_paths(self):
        another=self.worktree(self.root/"repo-a","c")
        self.assertEqual(s.repo_identity(self.a)["repository"],s.repo_identity(another)["repository"])
        report=self.execute(self.plan(self.pair("a",self.a)+self.pair("c",another)))
        self.assertEqual(report["status"],"completed",report)
        self.assertGreaterEqual(self.timing(another,"c-impl")[0],self.timing(self.a,"a-audit")[1])

    def test_resource_slots_protect_heavy_jobs(self):
        report=self.execute(self.plan(self.pair("a",self.a,heavy=1)+self.pair("b",self.b,heavy=1)))
        self.assertEqual(report["status"],"completed",report)
        self.assertGreaterEqual(self.timing(self.b,"b-impl")[0],self.timing(self.a,"a-audit")[1])

    def test_cross_repo_dependency_waits_for_audited_commit(self):
        report=self.execute(self.plan(self.pair("a",self.a)+self.pair("b",self.b,["a-audit"])))
        self.assertEqual(report["status"],"completed",report)
        self.assertGreaterEqual(self.timing(self.b,"b-impl")[0],self.timing(self.a,"a-audit")[1])

    def test_independent_lane_continues_when_other_blocked(self):
        self.modes["a-impl"]="blocked"
        report=self.execute(self.plan(self.pair("a",self.a)+self.pair("b",self.b)))
        self.assertEqual(report["status"],"blocked",report)
        self.assertEqual(report["jobs"]["a-audit"]["state"],"blocked")
        self.assertNotIn("launcher_pid",report["jobs"]["a-audit"])
        self.assertEqual(report["jobs"]["b-audit"]["state"],"accepted")
        self.assertFalse((self.states/"active.json").exists())

    def test_owed_verification_does_not_release_dependency(self):
        self.modes["a-audit"]="owed"
        report=self.execute(self.plan(self.pair("a",self.a)+self.pair("b",self.b,["a-audit"])))
        self.assertEqual(report["status"],"blocked",report)
        self.assertIn("Owed verification",report["jobs"]["a-audit"]["reason"])
        self.assertNotIn("launcher_pid", report["jobs"]["b-impl"])

    def test_stale_candidate_cannot_be_credited_and_leaves_durable_hold(self):
        self.modes["a-audit"]="stale"
        plan=self.plan(self.pair("a",self.a))
        report=self.execute(plan)
        self.assertEqual(report["status"],"held_for_owner")
        self.assertIn("differs",report["jobs"]["a-audit"]["reason"])
        self.assertTrue((self.states/"active.json").exists())
        with self.assertRaisesRegex(s.Invalid,"Unresolved previous run"):
            self.execute(plan)

    def test_timeout_kills_only_owned_group_and_holds_unverified_nested_cleanup(self):
        self.modes["a-impl"]="timeout"
        unrelated=subprocess.Popen([sys.executable,"-c","import time; time.sleep(20)"],start_new_session=True)
        def clean_unrelated():
            unrelated.terminate()
            unrelated.wait(timeout=2)
        self.addCleanup(clean_unrelated)
        report=self.execute(self.plan(self.pair("a",self.a,timeout=1)))
        self.assertEqual(report["status"],"held_for_owner",report)
        self.assertTrue(report["jobs"]["a-impl"]["owned_launcher_reaped"])
        self.assertEqual(report["jobs"]["a-impl"]["lease_status"],"unresolved")
        self.assertIsNone(unrelated.poll())
        time.sleep(2.1)
        self.assertFalse((self.a/"late").exists())
        self.assertTrue((self.states/"active.json").exists())

    def test_real_shutdown_during_launcher_registration_reaps_known_child_and_holds(self):
        # Trigger real signals exactly after Popen created our child and before
        # it returns to execute(). No provider is launched; the stand-in has
        # no descendants and reports its actual inherited signal mask.
        child_code = ("import json,pathlib,signal,sys,time;"
                      "pathlib.Path(sys.argv[1]).write_text(json.dumps("
                      "[int(x) for x in signal.pthread_sigmask(signal.SIG_BLOCK, [])]));"
                      "time.sleep(8);pathlib.Path(sys.argv[2]).touch()")
        real_popen = subprocess.Popen
        real_stop = s.stop_owned
        previous = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
        for sig in previous:
            with self.subTest(signal=sig.name):
                state_root = self.root / ("states-" + sig.name)
                ready = self.root / (sig.name + ".mask")
                late = self.root / (sig.name + ".late")
                plan = self.plan(self.pair("a", self.a))
                owned = []

                def command(_job):
                    return [sys.executable, "-c", child_code, str(ready), str(late)]

                def create_then_signal(args, *a, **kw):
                    process = real_popen(args, *a, **kw)
                    if isinstance(args, list) and child_code in args:
                        owned.append(process)
                        deadline = time.monotonic() + 2
                        while not ready.exists() and time.monotonic() < deadline:
                            time.sleep(.01)
                        self.assertTrue(ready.exists(), "stand-in failed to report its mask")
                        self.assertIsNone(process.poll())
                        os.kill(os.getpid(), sig)
                    return process

                def signal_during_cleanup(process):
                    # Repeated real shutdowns must not interrupt owned cleanup.
                    os.kill(os.getpid(), sig)
                    return real_stop(process)

                try:
                    with patch.object(s.subprocess, "Popen", side_effect=create_then_signal), \
                         patch.object(s, "stop_owned", side_effect=signal_during_cleanup):
                        with self.assertRaises(KeyboardInterrupt):
                            s.execute(plan, state_root, _command=command, _outer_grace=.15)
                    self.assertEqual(len(owned), 1)
                    self.assertEqual(owned[0].poll(), -signal.SIGKILL)
                    self.assertFalse(late.exists())
                    mask = json.loads(ready.read_text())
                    self.assertNotIn(int(signal.SIGINT), mask)
                    self.assertNotIn(int(signal.SIGTERM), mask)
                    self.assertEqual({x: signal.getsignal(x) for x in previous}, previous)
                    self.assertTrue((state_root / "active.json").exists())
                    report = json.loads(next((state_root / "runs").glob("*/state.json")).read_text())
                    self.assertEqual(report["status"], "held_for_owner")
                    row = report["jobs"]["a-impl"]
                    self.assertEqual(row["state"], "unresolved")
                    self.assertEqual(row["lease_status"], "unresolved")
                    self.assertEqual(row["launcher_pid"], owned[0].pid)
                    self.assertIs(row["owned_launcher_reaped"], True)
                    self.assertNotIn("verified_outcome", row)
                    self.assertEqual(report["jobs"]["a-audit"]["state"], "blocked")
                    self.assertNotIn("launcher_pid", report["jobs"]["a-audit"])
                    with self.assertRaisesRegex(s.Invalid, "Unresolved previous run"):
                        s.execute(plan, state_root, _command=command, _outer_grace=.15)
                finally:
                    # A negative-control failure must not leak the actual child
                    # created by this fixture, even if the scheduler lost custody.
                    for process in owned:
                        if process.poll() is None:
                            real_stop(process)

    def test_malformed_response_fails_closed(self):
        self.modes["a-impl"]="malformed"
        report=self.execute(self.plan(self.pair("a",self.a)))
        self.assertEqual(report["status"],"held_for_owner",report)
        self.assertNotIn("launcher_pid",report["jobs"]["a-audit"])

    def test_validation_blocks_bad_graph_unknown_resource_alias_and_main_checkout(self):
        cases=[]
        cycle=self.pair("a",self.a,["b-audit"])+self.pair("b",self.b,["a-audit"])
        cases.append(cycle)
        cases.append(self.pair("a",self.a)+self.pair("b",self.b,["a-impl"]))
        bad=self.pair("a",self.a)
        bad[0]["resources"]={"sessions":1,"heavy":2}
        cases.append(bad)
        cases.append(self.pair("a",self.root/"repo-a"))
        bad=self.pair("a",self.a)
        bad[0]["worktree"] += "/"
        cases.append(bad)
        bad=self.pair("a",self.a)
        bad[1]["depends_on"]=[]
        cases.append(bad)
        cases.append(self.pair("a",self.a)+self.pair("b",self.a))
        for jobs in cases:
            with self.subTest(jobs=jobs),self.assertRaises(s.Invalid):
                s.validate_plan(self.plan(jobs))
        self.assertFalse(self.states.exists())

    def test_coordinator_lock_contention_and_state_root_inside_worktree(self):
        plan=self.plan(self.pair("a",self.a))
        jobs=s.validate_plan(plan)
        with s.RunStore(self.states,jobs,plan):
            with self.assertRaisesRegex(s.Invalid,"Another coordinator"):
                self.execute(plan)
        with self.assertRaisesRegex(s.Invalid,"may not be under"):
            s.execute(plan,self.a/"states",_command=self.cmd)

    def test_cli_plan_only_no_run_or_provider(self):
        path=self.root/"plan.json"
        path.write_text(json.dumps(self.plan(self.pair("a",self.a))))
        result=subprocess.run([sys.executable,str(Path(s.__file__)),"--plan",str(path)],
                              capture_output=True,text=True,check=True,timeout=10)
        self.assertEqual(json.loads(result.stdout)["status"],"validated_not_executed")
        self.assertFalse(self.states.exists())


class ActualLauncherScheduler(unittest.TestCase):
    def test_real_delegate_opt_in_policy_with_standin(self):
        # The existing isolated quality fixture uses a fake Claude CLI to produce
        # actual launcher-verified receipts. Make owed verification explicit.
        fixture=fixtures.QualityLauncherTests("test_gate_success_through_launcher")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        f=fixture.fixture
        fake=f.root/"bin"/"claude"
        data=fake.read_text()
        data=data.replace("    body = audit.read_text()", "    body = audit.read_text() + 'Owed verification: None\\n'",1)
        fake.write_text(data)
        self.assertIn("Owed verification: None", fake.read_text())
        plan={"version":1,"continue_independent":True,"run_timeout_seconds":30,
              "resource_limits":{"sessions":1},"jobs":[]}
        common=dict(worktree=str(f.tree),slug="task",provider="claude",model=None,effort=None,
                    timeout_seconds=10,paths=["app.txt"],resources={"sessions":1})
        plan["jobs"]=[dict(common,id="impl",role="implement",depends_on=[]),
                      dict(common,id="audit",role="audit",depends_on=["impl"])]
        path=f.root/"scheduler-plan.json"
        path.write_text(json.dumps(plan))
        root=f.root/"scheduler-state"
        # The exact public CLI executes exact delegate.py; only provider binary
        # resolution via test PATH is a fake. No remote model is invoked.
        result=subprocess.run([sys.executable,str(Path(s.__file__)),"--plan",str(path),
                               "--state-root",str(root),"--execute"],
                              env=dict(f.env,FAKE_MODE="quality-ok"),capture_output=True,text=True,timeout=30)
        report=json.loads(result.stdout)
        self.assertEqual(result.returncode,0,report)
        self.assertEqual(report["status"],"completed",report)
        self.assertEqual(report["jobs"]["impl"]["candidate"], report["jobs"]["audit"]["candidate"])
        receipt=root/"runs"/report["run_id"]/"audit.stdout"
        self.assertEqual(json.loads(receipt.read_text())["quality"]["readiness"],"audited_candidate")
        self.assertEqual(git(f.tree,"rev-parse","HEAD"), report["jobs"]["audit"]["audited_commit"])

    def test_real_delegate_inner_timeout_holds_lease_without_orphan_late_write(self):
        fixture=fixtures.QualityLauncherTests("test_gate_success_through_launcher")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        f=fixture.fixture
        fake=f.root/"bin"/"claude"
        data=fake.read_text()
        marker="mode = os.environ.get('FAKE_MODE', 'ok')"
        self.assertIn(marker,data)
        data=data.replace(marker,marker+"""
if mode == 'scheduler-hang':
    subprocess.Popen([sys.executable,'-c','import time,pathlib;time.sleep(3);pathlib.Path("provider-late").touch()'])
    time.sleep(20)
""",1)
        fake.write_text(data)
        plan={"version":1,"continue_independent":True,"run_timeout_seconds":20,
              "resource_limits":{"sessions":1},"jobs":[]}
        common=dict(worktree=str(f.tree),slug="task",provider="claude",model=None,effort=None,
                    timeout_seconds=1,paths=["app.txt"],resources={"sessions":1})
        plan["jobs"]=[dict(common,id="impl",role="implement",depends_on=[]),
                      dict(common,id="audit",role="audit",depends_on=["impl"])]
        path=f.root/"scheduler-plan.json"
        path.write_text(json.dumps(plan))
        root=f.root/"scheduler-state"
        result=subprocess.run([sys.executable,str(Path(s.__file__)),"--plan",str(path),
                               "--state-root",str(root),"--execute"],
                              env=dict(f.env,FAKE_MODE="scheduler-hang"),capture_output=True,text=True,timeout=20)
        report=json.loads(result.stdout)
        self.assertEqual(result.returncode,2,report)
        self.assertEqual(report["status"],"held_for_owner",report)
        self.assertIn("timed out", report["jobs"]["impl"]["reason"])
        self.assertEqual(report["jobs"]["impl"]["lease_status"],"unresolved")
        self.assertNotIn("launcher_pid", report["jobs"]["audit"])
        self.assertTrue((root/"active.json").exists())
        time.sleep(2.1)
        self.assertFalse((f.tree/"provider-late").exists())


if __name__ == "__main__":
    unittest.main()
