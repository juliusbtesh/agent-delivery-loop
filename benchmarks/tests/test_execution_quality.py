import json
from pathlib import Path
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from execution_quality import REPORT, REPLAY_REPORT, evaluate
import runner


class ExecutionQualityTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name).resolve()
        self.scenario = root / 'sample-scenario'
        self.scenario.mkdir()
        self.raw = root / 'run'
        self.raw.mkdir()
        self.run = {'run_id': 'run', 'scenario': self.scenario.name, 'result': 'passed'}
        self.deadline = time.monotonic() + 5

    def declare(self, body):
        (self.scenario / 'quality.json').write_text(json.dumps({
            'version': '1.0.0', 'evaluator': 'quality.py', 'checks': {'edge_case': 'Recovers correctly'},
        }))
        (self.scenario / 'quality.py').write_text(body)

    def test_scenario_without_quality_checks_needs_no_configuration(self):
        self.assertIsNone(evaluate(self.scenario, self.raw, self.run, self.deadline, runner))
        self.assertEqual(list(self.raw.iterdir()), [])

    def test_non_browser_scenario_can_supply_its_own_quality_check(self):
        self.declare("def measure(raw, run, config, deadline, runtime):\n"
                     "    return {'checks': {'edge_case': 'fail'}}\n")
        original = self.raw / 'result.json'
        original.write_text(json.dumps(self.run))
        result = evaluate(self.scenario, self.raw, self.run, self.deadline, runner)
        self.assertEqual(result['score'], {'passed': 0, 'total': 1})
        self.assertEqual(result['source'], 'measured')
        self.assertEqual(json.loads(original.read_text()), self.run)
        self.assertTrue((self.raw / REPORT).exists())
        replay = evaluate(self.scenario, self.raw, self.run, self.deadline, runner, retrospective=True)
        self.assertEqual(replay['source'], 'retrospective')
        self.assertEqual(json.loads((self.raw / REPORT).read_text()), result)
        self.assertTrue((self.raw / REPLAY_REPORT).exists())

    def test_unavailable_checks_do_not_become_a_zero_score(self):
        self.declare("def measure(raw, run, config, deadline, runtime):\n"
                     "    raise RuntimeError('Browser unavailable')\n")
        result = evaluate(self.scenario, self.raw, self.run, self.deadline, runner)
        self.assertIsNone(result['score'])
        self.assertEqual(result['checks'][0]['status'], 'unverified')
        self.assertEqual(result['reason'], 'Browser unavailable')
