"""Execution quality checks against the exact committed checklist browser input."""
import hashlib
import json
from pathlib import Path
import re
import tempfile


def matching_source(raw, files, maximum):
    for snapshot in sorted((raw / 'agent-browser').glob('*.pages')):
        if snapshot.is_symlink() or not snapshot.is_dir():
            continue
        contents = {}
        for name, digest in files.items():
            path = snapshot / name
            if path.is_symlink() or not path.is_file() or path.stat().st_size > maximum:
                break
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                break
            contents[name] = data
        if contents.keys() == files.keys():
            return contents
    return None


def candidate_files(raw, run, manifest, deadline, runtime):
    commit, files = manifest['commit'], manifest['files_sha256']
    if not re.fullmatch(r'[0-9a-f]{40,64}', commit) or 'index.html' not in files or any(
        Path(name).name != name or Path(name).suffix not in runtime.BROWSER_SUFFIXES
        or not re.fullmatch(r'[0-9a-f]{64}', digest) for name, digest in files.items()
    ):
        raise ValueError('The candidate manifest does not name a valid browser snapshot')
    repo = Path(run['fixture_path'])
    if repo.is_dir():
        contents = {name: runtime.git(repo, 'cat-file', 'blob', f'{commit}:{name}', deadline=deadline, binary=True)
                    for name in files}
        if any(len(contents[name]) > runtime.BROWSER_FILE_LIMIT
               or hashlib.sha256(contents[name]).hexdigest() != digest for name, digest in files.items()):
            raise ValueError('Committed files do not match the recorded candidate')
        return contents
    contents = matching_source(raw, files, runtime.BROWSER_FILE_LIMIT)
    if contents is None:
        raise ValueError('No retained files match the recorded candidate hashes')
    return contents


def measure(raw, run, config, deadline, runtime):
    browser = raw / 'candidate-browser'
    manifest = json.loads((browser / 'manifest.json').read_text())
    delivery = json.loads((raw / 'delivery.json').read_text())
    if delivery['browser_commit'] != manifest['commit']:
        raise ValueError('Quality must measure the same commit as delivery verification')
    contents = candidate_files(raw, run, manifest, deadline, runtime)
    with tempfile.TemporaryDirectory(prefix='adl-quality-snapshot-') as tmp:
        area = Path(tmp)
        for name, data in contents.items():
            (area / name).write_bytes(data)
        output = area / 'observations.json'
        script = Path(__file__).with_name('quality-check.mjs')
        stage = runtime.bounded_stage([
            'node', str(runtime.ROOT / 'browser-check.mjs'), runtime.available_browser(),
            str(area / 'index.html'), str(area / 'browser'), json.dumps(config['cases']), str(script),
        ], area, deadline, output)
        if stage['status'] != 'passed':
            raise RuntimeError('Quality browser check returned ' + stage['status'])
        details = json.loads(output.read_text())
    if set(details) != config['checks'].keys() or any(
            type(outcome['passed']) is not bool for outcome in details.values()):
        raise ValueError('Invalid checklist quality observations')
    return {'commit': manifest['commit'],
            'checks': {key: 'pass' if outcome['passed'] else 'fail' for key, outcome in details.items()},
            'details': details}
