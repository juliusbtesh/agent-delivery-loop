"""Serve the read-only ADL benchmark dashboard on this computer."""
import argparse
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / 'dashboard'
ASSETS = {
    '/': ('index.html', 'text/html; charset=utf-8'),
    '/styles.css': ('styles.css', 'text/css; charset=utf-8'),
    '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
}
EVIDENCE = {
    'result.json': 'Measured report',
    'scoring-replay.json': 'Offline scoring replay',
    'execution-quality.json': 'Execution quality checks',
    'execution-quality-replay.json': 'Retrospective execution quality checks',
    'usage-recovered.json': 'Recovered usage and timing',
    'review-quality-recovered.json': 'Recovered audit metrics',
    'delivery.json': 'Git and delivery evidence',
    'candidate-browser/browser.json': 'Browser assertions',
    'candidate-browser/manifest.json': 'Browser commit and file hashes',
    'feature-stage.json': 'Pre-integration feature diagnostics',
    'feature-browser/browser.json': 'Feature commit browser assertions',
    'feature-browser/manifest.json': 'Feature commit and file hashes',
    'audit-snapshot-index.json': 'Audit handoff index',
    'audit-verdict.md': 'Independent audit verdict',
    'audit-verdict.json': 'Independent audit result',
}
TOKENS = ('input', 'output', 'cached', 'uncached_input', 'cache_write', 'reasoning')
UNKNOWN_FACT = 'unknown/unobserved'


def _display_fact(value):
    if isinstance(value, str):
        text = value.strip()
        return text if text else UNKNOWN_FACT
    if type(value) is int and value >= 0:
        return str(value)
    return UNKNOWN_FACT


def format_delivery_report(record):
    """Render a read-only summary separating verdict, closure, integration,
    review attempt, and dispatch round without inferring across facts.
    """
    data = record if isinstance(record, dict) else {}
    return '\n'.join((
        f"Content verdict (as supplied): {_display_fact(data.get('content_verdict'))}",
        f"Local closure: {_display_fact(data.get('local_closure'))}",
        f"Integration: {_display_fact(data.get('integration'))}",
        f"Review attempt: {_display_fact(data.get('review_attempt'))}",
        f"Dispatch round: {_display_fact(data.get('dispatch_round'))}",
    ))


EXAMPLE_DELIVERY_RECORDS = (
    (
        'Synthetic example A (invented; distinct review attempt and dispatch round)',
        {
            'content_verdict': 'accepted',
            'local_closure': 'committed',
            'integration': 'not merged',
            'review_attempt': 2,
            'dispatch_round': 1,
        },
    ),
    (
        'Synthetic example B (invented; legacy-only record with absent explicit facts)',
        {
            'result': 'passed',
        },
    ),
)


def format_delivery_report_examples():
    """Render clearly labeled invented example records for human inspection.

    Pure presentation helper: never represents real task acceptance, authority,
    closure, or integration, and never accepts untrusted claims.
    """
    sections = [
        'Synthetic presentation examples (invented; not real task acceptance or authority):'
    ]
    for label, record in EXAMPLE_DELIVERY_RECORDS:
        sections.append(f'\n[{label}]\n{format_delivery_report(record)}')
    return '\n'.join(sections)


def read_json(path):
    try:
        if not path.is_symlink() and path.stat().st_size <= 3_000_000:
            return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        pass
    return None


def identity(report):
    parts = tuple(report.get(key) for key in ('provider', 'product', 'run_id'))
    return parts if all(isinstance(part, str) and part for part in parts) else None


def number(value):
    return value if type(value) in (int, float) and 0 <= value < float('inf') else None


def token_counts(row):
    totals = {key: number(row.get(key)) for key in TOKENS}
    if totals['uncached_input'] is None and totals['input'] is not None and totals['cached'] is not None:
        if totals['cached'] <= totals['input']:
            totals['uncached_input'] = totals['input'] - totals['cached']
    return totals


def read_real_runs(root):
    summaries = {}
    for path in sorted((root / 'results').glob('*/*/*/*.summary.json')):
        record = read_json(path)
        if isinstance(record, dict) and (key := identity(record)) and path.resolve().is_relative_to(root / 'results'):
            summaries[key] = (record, {'summary': path})
    for path in sorted((root / '.local').glob('*/*/*/result.json')):
        report = read_json(path)
        if not isinstance(report, dict) or report.get('kind') != 'run' or not (key := identity(report)):
            continue
        if not path.resolve().is_relative_to(root / '.local'):
            continue
        extra, files = summaries.get(key, ({}, {}))
        result = dict(extra, **report)
        for filename in ('usage-recovered.json', 'review-quality-recovered.json'):
            recovery = read_json(path.with_name(filename))
            if isinstance(recovery, dict):
                if filename == 'usage-recovered.json' and recovery.get('run_id') == result['run_id']:
                    for field in ('usage', 'timing'):
                        if recovery.get(field) and (not result.get(field) or field == 'usage' and
                                result[field].get('coverage') != 'complete' and recovery[field].get('coverage') == 'complete'):
                            result[field] = recovery[field]
                elif filename == 'review-quality-recovered.json' and not result.get('review_quality'):
                    result['review_quality'] = recovery
        for field in ('usage', 'timing', 'review_quality'):
            if not result.get(field) and extra.get(field):
                result[field] = extra[field]
        replay = read_json(path.with_name('scoring-replay.json'))
        if isinstance(replay, dict) and replay.get('run_id') == report['run_id']:
            result['scoring_replay'] = replay
        quality_files = ('execution-quality.json', 'execution-quality-replay.json')
        for name in reversed(quality_files):
            quality = read_json(path.with_name(name))
            if isinstance(quality, dict) and quality.get('run_id') == report['run_id']:
                result['execution_quality'] = quality
                files[name] = path.with_name(name)
        files.update({name: path.parent / name for name in EVIDENCE if (path.parent / name).is_file()
                      and name not in quality_files
                      and (name != 'scoring-replay.json' or 'scoring_replay' in result)})
        summaries[key] = (result, files)
    return summaries


def view(report, source, key, evidence):
    usage = report.get('usage') or {}
    settings = report.get('requested_settings') or {}
    gates = report.get('gates') or []
    if isinstance(gates, dict):
        gates = [{'id': name, 'status': status} for name, status in gates.items()]
    coverage = usage.get('coverage', 'coordinator_only' if any(
        value is not None for value in (report.get('tokens') or {}).values()
    ) else 'unavailable')
    dirty = bool(report.get('adl_dirty'))
    routing = (report.get('base_routing_sha256') or report.get('routing_sha256') or '')[:8]
    revision = (report.get('adl_revision') or '')[:8]
    cohort = ' · '.join(part for part in (
        report.get('scenario'), f"rubric {report['rubric_version']}" if report.get('rubric_version') else None,
        f'routing {routing}' if routing else None, f'ADL {revision}' if revision else None,
        (f"proposed {report['proposed_changes']['sha256'][:8]}" if report.get('proposed_changes')
         else 'uncommitted' if dirty else None)) if part) or 'Ungrouped'
    if source == 'examples' or report.get('comparison_ready'):
        why_not = None
    elif report.get('proposed_changes'):
        why_not = 'Measures uncommitted proposed changes; compare it with the clean baseline by hand'
    elif dirty:
        why_not = 'ADL had uncommitted changes, so the run cannot be reproduced'
    elif report.get('result') != 'passed':
        why_not = 'The run did not pass'
    elif coverage != 'complete':
        why_not = 'Token usage is incomplete'
    else:
        why_not = 'Not marked comparison-ready'
    keys = ('run_id', 'started_at', 'ended_at', 'provider', 'product', 'scenario', 'result',
            'blocker', 'last_completed_stage', 'adl_revision', 'rubric_version')
    return {key: report.get(key) for key in keys} | {
        'trial': report.get('trial'),
        'case': report.get('case'),
        'audit_case': report.get('audit_case'),
        'remediation_case': report.get('remediation_case'),
        'key': key, 'source': source, 'cohort': cohort, 'comparable': why_not is None, 'not_comparable_reason': why_not, 'profile': settings.get('profile'), 'model': settings.get('model'),
        'reasoning': settings.get('reasoning'), 'protocol': (report.get('protocol') or {}).get('version'),
        'wall_clock_cap_seconds': number(report.get('wall_clock_cap_seconds')),
        'role_models': report.get('observed_role_settings') or {},
        'bridge_handoffs': report.get('bridge_handoffs') or [],
        'elapsed_seconds': number(report.get('elapsed_seconds')), 'setup_seconds': number(report.get('setup_seconds')),
        'usage': {
            'coverage': coverage,
            'tokens': token_counts(usage.get('totals') or {}) if coverage == 'complete' else token_counts(
                usage.get('observed_totals') or report.get('tokens') or {}),
            'sessions': [{'role': row.get('role'), 'completed': row.get('completed'),
                          'tokens': token_counts(row.get('tokens') or {})} for row in usage.get('sessions', [])],
            'missing_sessions': len(usage.get('missing_session_refs') or []),
            'quota_windows': usage.get('quota_windows') or {},
        },
        'timing': report.get('timing') or {},
        'harness': {
            'routing_sha256': report.get('routing_sha256'),
            'tool_calls': number(report.get('tool_calls')),
            'friction': report.get('friction'),
            'context_loaded': report.get('context_loaded'),
            'interruptions': report.get('interruptions'),
            'skills_scope': report.get('skills_scope'),
            'skill_coverage': report.get('skill_coverage'),
            'skills_invoked': [{field: row.get(field) for field in ('skill', 'role', 'at')}
                               for row in report.get('skills_invoked') or [] if isinstance(row, dict)],
            'stages': [{field: row.get(field) for field in ('name', 'status', 'elapsed_seconds')}
                       for row in report.get('stages') or [] if isinstance(row, dict)],
        },
        'review': (report.get('review_quality') or {}).get('tasks') or {},
        'assessment': report.get('assessment'),
        'execution_quality': report.get('execution_quality'),
        'scoring_replay': {field: (report.get('scoring_replay') or {}).get(field)
                           for field in ('passed_gates', 'total_gates', 'scorer_revision')}
        if report.get('scoring_replay') else None,
        'approval_stop': report.get('approval_stop'),
        'feature_stage': report.get('feature_stage'),
        'gates': [{field: row.get(field) for field in ('id', 'category', 'dimension', 'status')}
                  for row in gates if isinstance(row, dict)],
        'evidence': [{'label': EVIDENCE.get(name, 'Local summary'), 'url': f'/evidence/{key}/{name}'} for name in evidence],
    }


def catalog(root=ROOT):
    local_root = root.resolve()
    real = read_real_runs(local_root)
    local = []
    evidence = {}
    for record_id, (report, candidates) in real.items():
        key = sha256(json.dumps(record_id).encode()).hexdigest()[:20]
        files = {name: path for name, path in candidates.items() if not path.is_symlink() and any(
            path.resolve().is_relative_to(local_root / area) for area in ('.local', 'results')
        )}
        evidence[key] = files
        local.append(view(report, 'local', key, files))
    examples = read_json(local_root / 'examples' / 'dashboard.json') or []
    samples = [view(row, 'examples', f'example-{index}', {}) for index, row in enumerate(examples)
               if isinstance(row, dict)]
    local.sort(key=lambda item: item.get('started_at') or '', reverse=True)
    return {'local': local, 'examples': samples}, evidence


class Handler(BaseHTTPRequestHandler):
    def send_data(self, data, content_type):
        self.send_response(200)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                                  "object-src 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        # Keep DNS rebinding and external previews from receiving local results.
        port = self.server.server_port
        if self.headers.get('Host') not in (f'127.0.0.1:{port}', f'localhost:{port}'):
            self.send_error(403)
            return
        path = urlsplit(self.path).path
        if path in ASSETS:
            filename, mime = ASSETS[path]
            self.send_data((STATIC / filename).read_bytes(), mime)
            return
        if path == '/api/runs':
            self.send_data(json.dumps(catalog()[0], allow_nan=False).encode(), 'application/json')
            return
        parts = path.split('/', 3)
        if len(parts) == 4 and parts[1] == 'evidence':
            file = catalog()[1].get(parts[2], {}).get(parts[3])
            payload = read_json(file) if file else None
            if payload is not None:
                self.send_data(json.dumps(payload, indent=2, allow_nan=False).encode(), 'application/json')
                return
        self.send_error(404)

    def log_message(self, *_):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int)
    report = parser.add_subparsers(dest='command').add_parser(
        'synthetic-report', help='print invented values offline and exit', allow_abbrev=False)
    report.add_argument('--content-verdict', choices=('accepted', 'rejected'))
    report.add_argument('--local-closure', choices=('committed', 'no-commit'))
    report.add_argument('--integration', choices=('merged', 'not merged'))
    report.add_argument('--review-attempt', type=int)
    report.add_argument('--dispatch-round', type=int)
    args = parser.parse_args()
    if args.command == 'synthetic-report':
        if args.port is not None:
            parser.error('--port is for the dashboard only')
        for number in (args.review_attempt, args.dispatch_round):
            if number is not None and number < 0:
                report.error('attempt and round must be nonnegative')
        print('Synthetic preview only. No evidence verified or authority granted.')
        print(format_delivery_report(vars(args)))
        return
    if args.port is None:
        args.port = 8730
    try:
        with ThreadingHTTPServer(('127.0.0.1', args.port), Handler) as server:
            print(f'ADL benchmark dashboard: http://127.0.0.1:{server.server_port}', flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
