"""Deterministic integration-entry tests. No role, provider or worker reads."""
import contextlib
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import delegation_bridge as bridge
import runner

launcher = bridge.launcher
P = launcher.SNAPSHOT_RUNTIME_PROTECTED
L = launcher.SNAPSHOT_RUNTIME_LEGACY

class SnapshotRuntimeRouteTests(unittest.TestCase):
    def host(self, mode):
        return bridge.DelegationBridge(Path('/invented/repo'), Path('/invented/raw'),
                                       0, {}, lambda *_: self.fail('Git called'),
                                       lambda *_: self.fail('role launched'),
                                       lambda *_: self.fail('role observed'),
                                       snapshot_runtime=mode)

    def test_runtime_selection_cannot_be_downgraded_by_missing_or_legacy_request(self):
        for request in (None, L, P):
            with self.subTest(request=request), self.assertRaisesRegex(launcher.Blocked, 'no legacy fallback'):
                launcher.require_runtime_route(P, request)
        with self.assertRaisesRegex(launcher.Blocked, 'no legacy fallback'):
            launcher.require_runtime_route(L, P)
        for invalid in (False, {}, '', 'unknown'):
            with self.assertRaisesRegex(launcher.Blocked, 'Unknown snapshot runtime'):
                launcher.require_runtime_route(L, invalid)
        self.assertIsNone(launcher.require_runtime_route())
        self.assertIsNone(launcher.require_runtime_route(L, L))

    def test_actual_native_entry_blocks_before_topology_or_pin(self):
        for role in ('pin', 'implement', 'audit'):
            with (self.subTest(role=role), patch.object(launcher, 'git', side_effect=AssertionError('Git')),
                    patch.object(launcher, 'read', side_effect=AssertionError('Raw read')),
                    patch.object(launcher, 'write_pin', side_effect=AssertionError('Pin write'))):
                with self.assertRaisesRegex(launcher.Blocked, 'no legacy fallback'):
                    launcher.task_state(role, '/invented/task', 'task', snapshot_runtime=P)

    def test_actual_cli_reports_blocked_not_completed(self):
        stream = io.StringIO()
        with (patch.object(launcher, 'task_state', side_effect=AssertionError('Legacy state')),
                patch.object(launcher, 'run_local', side_effect=AssertionError('Provider')),
                patch.object(launcher, 'run_bridge', side_effect=AssertionError('Bridge')),
                contextlib.redirect_stdout(stream)):
            code = launcher.main(['audit', '--provider', 'codex', '--worktree', '/invented/task',
                                  '--slug', 'task', '--snapshot-runtime', P])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(stream.getvalue())['status'], 'blocked')

    def test_host_gate_precedes_directory_or_worker_open(self):
        host = self.host(P)
        with (patch.object(bridge.Path, 'mkdir', side_effect=AssertionError('request folder')),
                patch.object(host.thread, 'start', side_effect=AssertionError('request worker'))):
            with self.assertRaisesRegex(launcher.Blocked, 'no legacy fallback'):
                host.__enter__()
        self.assertEqual(host.next_role, 'implement')
        self.assertEqual(host.records, [])

    def test_host_direct_first_reject_route_denied_before_legacy_resolution(self):
        for mode, request_mode in ((P,None), (P,L), (L,P)):
            host = self.host(mode)
            host.next_role = 'audit'  # Represents requested first independent audit.
            request = {'role':'audit','worktree':'/invented/task','slug':'task',
                       'launch_id':'1'*32,'provider':'codex','candidate':'a'*64}
            if request_mode is not None:
                request['snapshot_runtime'] = request_mode
            with (patch.object(bridge, 'bounded_file', side_effect=AssertionError('Raw handoff')),
                    patch.object(launcher, 'task_state', side_effect=AssertionError('Raw task state'))):
                with self.assertRaisesRegex(launcher.Blocked, 'no legacy fallback'):
                    host.dispatch(request, '1'*32)
            self.assertEqual(host.next_role, 'audit')
            self.assertEqual(host.records, [])
            self.assertIsNone(host.task)

    def test_owner_runner_refuses_before_provider_or_fixture(self):
        with (patch.object(sys, 'argv', ['runner.py', 'run', '--snapshot-runtime', P]),
                patch.object(runner, 'scenario_flags', side_effect=AssertionError('fixture')),
                patch.object(runner, 'Codex', side_effect=AssertionError('connector')),
                contextlib.redirect_stderr(io.StringIO())):
            with self.assertRaises(SystemExit) as ex:
                runner.main()
        self.assertEqual(ex.exception.code, 2)

    def test_legacy_default_reaches_existing_preconditions(self):
        # Do not run the legacy role; verify the old argument checks still fire.
        with self.assertRaisesRegex(launcher.Blocked, 'Unknown role'):
            launcher.task_state('incorrect', '/invented/task', 'task')
        with self.assertRaisesRegex(ValueError, 'out of order'):
            self.host(L).resolve({'role':'audit','worktree':'/invented/task','slug':'task'})
