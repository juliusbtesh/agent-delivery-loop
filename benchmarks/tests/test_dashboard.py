import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dashboard
from dashboard import ROOT, catalog


class DashboardTests(unittest.TestCase):
    def store(self, root, name, data):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
        return path

    def test_fresh_clone_uses_only_synthetic_examples(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / 'examples').mkdir()
            shutil.copyfile(ROOT / 'examples/dashboard.json', root / 'examples/dashboard.json')
            view, evidence = catalog(root)
            self.assertEqual(view['local'], [])
            self.assertEqual(len(view['examples']), 4)
            self.assertTrue(all(not row['evidence'] and row['source'] == 'examples' for row in view['examples']))
            self.assertFalse(evidence)

    def test_profiles_share_a_cohort_while_retaining_their_full_routing(self):
        common = {'scenario': 'responsive-checklist', 'rubric_version': '9.0.0',
                  'adl_revision': 'same-revision', 'base_routing_sha256': 'shared-route'}
        sol = dashboard.view(common | {'routing_sha256': 'sol-route'}, 'local', 'sol', {})
        terra = dashboard.view(common | {'routing_sha256': 'terra-route'}, 'local', 'terra', {})
        changed_fixture_route = dashboard.view(
            common | {'base_routing_sha256': 'other-route', 'routing_sha256': 'sol-route'}, 'local', 'other', {})
        self.assertEqual(sol['cohort'], terra['cohort'])
        self.assertNotEqual(sol['cohort'], changed_fixture_route['cohort'])
        self.assertNotEqual(sol['harness']['routing_sha256'], terra['harness']['routing_sha256'])

    def test_proposed_change_runs_group_by_their_snapshot_and_stay_out_of_comparisons(self):
        common = {'scenario': 'responsive-checklist', 'rubric_version': '9.0.0', 'adl_revision': 'same-revision',
                  'base_routing_sha256': 'shared-route', 'result': 'passed', 'adl_dirty': True}
        first = dashboard.view(common | {'proposed_changes': {'sha256': 'a' * 64}}, 'local', 'a', {})
        second = dashboard.view(common | {'proposed_changes': {'sha256': 'b' * 64}}, 'local', 'b', {})
        clean = dashboard.view(dict(common, adl_dirty=False, comparison_ready=True), 'local', 'c', {})
        self.assertIn('proposed aaaaaaaa', first['cohort'])
        self.assertNotEqual(first['cohort'], second['cohort'])
        self.assertNotEqual(first['cohort'], clean['cohort'])
        self.assertIn('proposed changes', json.dumps(first))

    def test_execution_quality_is_separate_from_the_delivery_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = '.local/openai/codex-cli/run'
            original = {'provider': 'openai', 'product': 'codex-cli', 'run_id': 'run',
                        'kind': 'run', 'result': 'passed', 'comparison_ready': True}
            self.store(root, path + '/result.json', original)
            replay = {'run_id': 'run', 'source': 'retrospective', 'score': {'passed': 0, 'total': 2}}
            self.store(root, path + '/execution-quality-replay.json', replay)
            runs, _ = catalog(root)
            row = runs['local'][0]
            self.assertEqual(row['result'], 'passed')
            self.assertTrue(row['comparable'])
            self.assertEqual(row['execution_quality'], replay)
            self.assertIn('Retrospective execution quality checks', [item['label'] for item in row['evidence']])

    def test_offline_replay_is_visible_alongside_the_original_result(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = '.local/openai/codex-cli/run'
            self.store(root, path + '/result.json', {
                'provider': 'openai', 'product': 'codex-cli', 'run_id': 'run', 'kind': 'run', 'result': 'failed',
            })
            replay = {'run_id': 'run', 'passed_gates': 13, 'total_gates': 13, 'scorer_revision': 'revision'}
            self.store(root, path + '/scoring-replay.json', replay)
            runs, _ = catalog(root)
            row = runs['local'][0]
            self.assertEqual(row['result'], 'failed')
            self.assertEqual(row['scoring_replay'], {k: v for k, v in replay.items() if k != 'run_id'})
            self.assertIn('Offline scoring replay', [item['label'] for item in row['evidence']])

    def test_catalog_merges_recovered_data_and_keeps_raw_evidence_local(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            sample = {'provider': 'openai', 'product': 'codex-cli', 'run_id': 'calibration', 'kind': 'run',
                      'result': 'timed_out', 'elapsed_seconds': 900, 'tokens': {'input': 100, 'cached': 80}}
            relative = '.local/openai/codex-cli/calibration'
            raw = self.store(root, relative + '/result.json', sample)
            self.store(root, relative + '/usage-recovered.json', {'run_id': 'calibration', 'usage': {
                'coverage': 'partial', 'observed_totals': {'input': 240, 'cached': 180},
            }})
            self.store(root, relative + '/agent.jsonl', {'private': True})
            self.store(root, 'results/openai/codex-cli/model/calibration.summary.json', sample | {'result': 'passed'})
            self.store(root, '.local/openai/codex-cli/probe/result.json',
                       sample | {'run_id': 'probe', 'kind': 'preflight'})
            data, evidence = catalog(root)
            self.assertEqual(len(data['local']), 1)
            row = data['local'][0]
            self.assertEqual(row['result'], 'timed_out')
            self.assertEqual(row['usage']['coverage'], 'partial')
            self.assertEqual(row['usage']['tokens']['uncached_input'], 60)
            self.assertEqual(evidence[row['key']]['result.json'], raw)
            self.assertNotIn('agent.jsonl', evidence[row['key']])
            self.assertNotIn(str(root), json.dumps(data))


    def test_assessment_and_nested_browser_evidence_are_visible(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            assessment = {'delivery': {'status': 'pass'}, 'workflow': {'status': 'fail'},
                          'evidence': {'status': 'complete', 'usage': 'complete', 'unverified_checks': []}}
            name = '.local/openai/codex-cli/agent'
            results = {'provider': 'openai', 'product': 'codex-cli', 'run_id': 'agent', 'kind': 'run',
                       'result': 'failed', 'assessment': assessment, 'gates': [
                           {'id': 'delivery_loop', 'category': 'relevance', 'dimension': 'workflow', 'status': 'fail'}]}
            self.store(root, name + '/result.json', results)
            manifest = {'commit': 'bound-commit'}
            self.store(root, name + '/candidate-browser/manifest.json', manifest)
            data, evidence = catalog(root)
            row = data['local'][0]
            self.assertEqual(row['assessment'], assessment)
            self.assertEqual(row['gates'][0]['dimension'], 'workflow')
            path = next(item['url'] for item in row['evidence'] if item['label'] == 'Browser commit and file hashes')
            handler = Mock(path=path, headers={'Host': '127.0.0.1:8730'})
            handler.server.server_port = 8730
            with patch.object(dashboard, 'catalog', return_value=(data, evidence)):
                dashboard.Handler.do_GET(handler)
            handler.send_data.assert_called_once()
            payload, mime = handler.send_data.call_args.args
            self.assertEqual(json.loads(payload), manifest)
            self.assertEqual(mime, 'application/json')

    def test_delivery_report_separates_facts_and_round_from_review_attempt(self):
        record = {
            'content_verdict': 'accepted',
            'local_closure': 'committed',
            'integration': 'not merged',
            'review_attempt': 2,
            'dispatch_round': 1,
        }
        snapshot = dict(record)
        rendered = dashboard.format_delivery_report(record)
        self.assertEqual(rendered, '\n'.join((
            'Content verdict (as supplied): accepted',
            'Local closure: committed',
            'Integration: not merged',
            'Review attempt: 2',
            'Dispatch round: 1',
        )))
        self.assertEqual(record, snapshot)

    def test_delivery_report_defaults_absent_and_invalid_facts_to_unknown(self):
        expected = '\n'.join((
            'Content verdict (as supplied): unknown/unobserved',
            'Local closure: unknown/unobserved',
            'Integration: unknown/unobserved',
            'Review attempt: unknown/unobserved',
            'Dispatch round: unknown/unobserved',
        ))
        for sample in (
            None,
            {},
            {'result': 'passed'},
            {'content_verdict': '   ', 'local_closure': True, 'integration': ['merged'],
             'review_attempt': -1, 'dispatch_round': False},
        ):
            with self.subTest(sample=sample):
                self.assertEqual(dashboard.format_delivery_report(sample), expected)

    def test_delivery_report_does_not_infer_between_facts(self):
        cases = (
            ({'content_verdict': 'accepted'}, 'Content verdict (as supplied): accepted'),
            ({'local_closure': 'committed'}, 'Local closure: committed'),
            ({'integration': 'merged'}, 'Integration: merged'),
            ({'review_attempt': 3}, 'Review attempt: 3'),
            ({'dispatch_round': 1}, 'Dispatch round: 1'),
        )
        for sample, present_line in cases:
            with self.subTest(sample=sample):
                lines = dashboard.format_delivery_report(sample).splitlines()
                self.assertEqual(len(lines), 5)
                self.assertIn(present_line, lines)
                unknown_lines = [line for line in lines if line.endswith(': unknown/unobserved')]
                self.assertEqual(len(unknown_lines), 4)

    def test_delivery_report_examples_are_labeled_synthetic_and_render_separate_facts(self):
        before = [dict(record) for _, record in dashboard.EXAMPLE_DELIVERY_RECORDS]
        rendered = dashboard.format_delivery_report_examples()
        self.assertTrue(
            rendered.startswith(
                'Synthetic presentation examples (invented; not real task acceptance or authority):'
            )
        )
        self.assertIn('[Synthetic example A (invented; distinct review attempt and dispatch round)]', rendered)
        self.assertIn('Content verdict (as supplied): accepted', rendered)
        self.assertIn('Local closure: committed', rendered)
        self.assertIn('Integration: not merged', rendered)
        self.assertIn('Review attempt: 2', rendered)
        self.assertIn('Dispatch round: 1', rendered)
        self.assertIn('[Synthetic example B (invented; legacy-only record with absent explicit facts)]', rendered)
        self.assertEqual(rendered.count(': unknown/unobserved'), 5)
        self.assertEqual([dict(record) for _, record in dashboard.EXAMPLE_DELIVERY_RECORDS], before)

    def test_legacy_view_unchanged_when_explicit_delivery_facts_absent(self):
        row = dashboard.view(
            {'provider': 'example', 'product': 'demo', 'run_id': 'r1', 'result': 'passed'},
            'local', 'k1', {},
        )
        for absent_key in ('content_verdict', 'local_closure', 'integration', 'review_attempt', 'dispatch_round'):
            self.assertNotIn(absent_key, row)


class SyntheticReportTests(unittest.TestCase):
    def invoke(self, *args):
        from contextlib import redirect_stdout
        from io import StringIO

        output = StringIO()
        with patch.object(sys, 'argv', ['dashboard.py', *args]), redirect_stdout(output), \
                patch.object(dashboard, 'ThreadingHTTPServer', side_effect=AssertionError), \
                patch.object(dashboard, 'catalog', side_effect=AssertionError), \
                patch.object(dashboard, 'read_json', side_effect=AssertionError):
            dashboard.main()
        return output.getvalue()

    def test_dashboard_default_and_explicit_port(self):
        for args, port in (([], 8730), (['--port', '8912'], 8912)):
            with self.subTest(args=args), patch.object(sys, 'argv', ['dashboard.py', *args]), \
                    patch.object(dashboard, 'ThreadingHTTPServer') as factory, \
                    patch('builtins.print') as announce:
                server = factory.return_value.__enter__.return_value
                server.server_port = port
                dashboard.main()
                factory.assert_called_once_with(('127.0.0.1', port), dashboard.Handler)
                server.serve_forever.assert_called_once_with()
                announce.assert_called_once_with(
                    f'ADL benchmark dashboard: http://127.0.0.1:{port}', flush=True)

    def test_documented_example(self):
        import shlex

        section = (ROOT / 'README.md').read_text().split(
            '## Preview a synthetic delivery report offline', 1)[1]
        command = shlex.split(section.split('```sh\n', 1)[1].split('```', 1)[0])
        self.assertEqual(command[:4], ['python3', '-B', 'benchmarks/dashboard.py', 'synthetic-report'])
        expected = section.split('```text\n', 1)[1].split('```', 1)[0]
        self.assertEqual(self.invoke(*command[3:]), expected)

    def test_unknowns(self):
        lines = self.invoke('synthetic-report').splitlines()
        self.assertIn('Synthetic preview only', lines[0])
        self.assertEqual(len(lines), 6)
        self.assertTrue(all(line.endswith(': unknown/unobserved') for line in lines[1:]))

    def test_acceptance_alone(self):
        text = self.invoke('synthetic-report', '--content-verdict', 'accepted')
        self.assertIn('Local closure: unknown/unobserved', text)
        self.assertIn('Integration: unknown/unobserved', text)

    def test_closure_does_not_imply_integration(self):
        text = self.invoke('synthetic-report', '--local-closure', 'committed',
                           '--integration', 'not merged', '--review-attempt', '0')
        self.assertIn('Local closure: committed', text)
        self.assertIn('Integration: not merged', text)
        self.assertIn('Review attempt: 0', text)
        self.assertIn('Dispatch round: unknown/unobserved', text)

    def test_rejects_other_inputs(self):
        from io import StringIO

        for args in (['synthetic-report', '--receipt', 'invented.json'],
                     ['synthetic-report', '--content-verdict', 'custom'],
                     ['synthetic-report', '--dispatch-round', '-1'],
                     ['--port', '8730', 'synthetic-report']):
            with self.subTest(args=args), patch.object(sys, 'stderr', StringIO()), \
                    self.assertRaises(SystemExit) as error:
                self.invoke(*args)
            self.assertEqual(error.exception.code, 2)


if __name__ == '__main__':
    unittest.main()
