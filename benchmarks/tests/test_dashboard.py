import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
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


if __name__ == '__main__':
    unittest.main()
