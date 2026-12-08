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


if __name__ == '__main__':
    unittest.main()
