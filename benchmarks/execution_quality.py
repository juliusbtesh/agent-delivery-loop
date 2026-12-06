"""Optional scenario-owned quality checks, separate from required delivery gates."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import time


REPORT = 'execution-quality.json'
REPLAY_REPORT = 'execution-quality-replay.json'


def local_file(scenario, name):
    path = scenario / name
    if path.parent != scenario or path.resolve() != path or not path.is_file():
        raise ValueError('Quality files must be regular files in the scenario directory')
    return path


def evaluate(scenario, raw, run, deadline, runtime, *, retrospective=False):
    """Run a scenario evaluator with the same evidence format for any scenario."""
    declared = scenario / 'quality.json'
    if not declared.is_file():
        return None
    started = time.monotonic()
    report = {'run_id': run['run_id'], 'scenario': run['scenario'],
              'source': 'retrospective' if retrospective else 'measured',
              'score': None, 'checks': [], 'commit': None}
    try:
        config = json.loads(declared.read_text())
        checks = config['checks']
        if (not isinstance(checks, dict) or not checks
                or any(not re.fullmatch(r'[a-z][a-z0-9_]*', key) or not isinstance(label, str)
                       for key, label in checks.items())):
            raise ValueError('Quality checks require stable IDs and labels')
        report['rubric_version'] = config['version']
        report['checks'] = [{'id': key, 'label': label, 'status': 'unverified'} for key, label in checks.items()]
        scorer = local_file(scenario, config['evaluator'])
        sources = [declared, scorer, *(local_file(scenario, name) for name in config.get('sources', []))]
        report['rubric_sha256'] = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in sources}
        if time.monotonic() >= deadline:
            raise RuntimeError('Trial deadline reached before quality checks could start')
        spec = importlib.util.spec_from_file_location('scenario_quality', scorer)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        outcome = module.measure(raw, run, config, deadline, runtime)
        observed = outcome['checks']
        if set(observed) != checks.keys() or any(value not in ('pass', 'fail', 'unverified')
                                                 for value in observed.values()):
            raise ValueError('Quality evaluator did not return the declared checks')
        report['commit'] = outcome.get('commit')
        report['checks'] = [dict(check, status=observed[check['id']]) for check in report['checks']]
        report['details'] = outcome.get('details')
        if all(check['status'] != 'unverified' for check in report['checks']):
            report['score'] = {'passed': sum(value == 'pass' for value in observed.values()), 'total': len(checks)}
    except (OSError, ValueError, RuntimeError, ImportError, SyntaxError, TypeError, KeyError, AttributeError,
            subprocess.SubprocessError) as exc:
        report['reason'] = str(exc)
    report['elapsed_seconds'] = round(time.monotonic() - started, 6)
    runtime.write_result(report, raw / (REPLAY_REPORT if retrospective else REPORT))
    return report


def replay():
    parser = argparse.ArgumentParser(description='Evaluate the saved output of a measured benchmark run')
    parser.add_argument('report', type=Path, help='Path to the original measured result.json')
    args = parser.parse_args()
    import runner

    report_path = args.report.resolve()
    raw = report_path.parent
    if report_path.name != 'result.json' or not raw.is_relative_to(runner.ROOT / '.local'):
        parser.error('Select an original result.json from the local benchmark reports')
    run = json.loads(report_path.read_text())
    if run.get('kind') != 'run' or run.get('scenario') not in {p.name for p in runner.SCENARIOS.iterdir() if p.is_dir()}:
        parser.error('The report must be a measured run for a known scenario')
    scenario = runner.SCENARIOS / run['scenario']
    result = evaluate(scenario, raw, run, time.monotonic() + 25, runner, retrospective=True)
    if result is None:
        parser.error('This scenario does not declare quality checks')
    print(json.dumps({'score': result['score'], 'reason': result.get('reason'), 'report': str(raw / REPLAY_REPORT)}))
    return 0 if result['score'] is not None else 2


if __name__ == '__main__':
    raise SystemExit(replay())
