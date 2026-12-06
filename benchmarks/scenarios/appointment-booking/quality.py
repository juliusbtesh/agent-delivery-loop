"""Grade the quality observations from the same browser snapshot as delivery."""
import json
from pathlib import Path


def measure(raw, run, config, deadline, runtime):
    directory = raw / 'candidate-browser'
    manifest = json.loads((directory / 'manifest.json').read_text())
    delivery = json.loads((raw / 'delivery.json').read_text())
    if manifest['commit'] != delivery['branch_tips']['development']:
        raise ValueError('Quality evidence does not match the integrated commit')
    rows = json.loads((directory / 'browser.json').read_text())
    viewports = json.loads(Path(__file__).with_name('rubric.json').read_text())['viewports']
    if [[row.get('width'), row.get('height')] for row in rows] != viewports:
        raise ValueError('Quality evidence lacks the required viewports')
    checks = {}
    for key in config['checks']:
        values = [row.get(key) for row in rows]
        checks[key] = ('unverified' if any(type(value) is not bool for value in values)
                       else 'pass' if all(values) else 'fail')
    return {'commit': manifest['commit'], 'checks': checks}
