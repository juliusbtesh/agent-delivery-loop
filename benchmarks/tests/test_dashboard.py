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
