"""Common timing report built from the wrapper and normalized session evidence."""
import datetime as dt


def difference(start, end):
    if start is None or end is None:
        return None
    start = dt.datetime.fromisoformat(start.replace('Z', '+00:00'))
    end = dt.datetime.fromisoformat(end.replace('Z', '+00:00'))
    seconds = (end - start).total_seconds()
    return round(seconds, 6) if seconds >= 0 else None


def summarize(report, milestones=None):
    stages = {row['name']: row for row in report['stages']}
    agent = stages.get('agent', {})
    sessions = (report.get('usage') or {}).get('sessions', [])
    roles = [
        {'role': row['role'], 'completed': row['completed'], **row['timing']}
        for row in sessions if row.get('timing')
    ]
    audit_ends = [row['ended_at'] for row in roles if row['role'] == '/root/audit'
                  and row['completed'] and row.get('ended_at')]
    closeout = None
    if audit_ends and agent.get('status') == 'passed' and report.get('result') == 'passed':
        closeout = difference(max(audit_ends), agent.get('ended_at'))
    return {
        'setup_seconds': report.get('setup_seconds'),
        'measured_seconds': report.get('elapsed_seconds'),
        'agent_workflow_seconds': agent.get('elapsed_seconds'),
        'telemetry_collection_seconds': stages.get('telemetry_collection', {}).get('elapsed_seconds'),
        'external_verification_seconds': stages.get('candidate_browser', {}).get('elapsed_seconds'),
        'scoring_seconds': stages.get('scoring', {}).get('elapsed_seconds'),
        'post_audit_closeout_seconds': closeout,
        'roles': roles,
        'delivery_milestones': milestones or {},
    }
