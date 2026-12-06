"""Grade the contract game quality observations from its scored browser snapshot."""
import json
from pathlib import Path

from local_delivery import measure_quality


def measure(raw, run, config, deadline, runtime):
    rubric = json.loads(Path(__file__).with_name('rubric.json').read_text())
    return measure_quality(raw, config, rubric['viewports'])
