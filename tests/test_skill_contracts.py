"""What the delivery skills promise, which the launcher and the readiness check rely on."""
from pathlib import Path
import re
import unittest

SKILLS = Path(__file__).resolve().parents[1] / 'skills'
REMOVED = ('ADL_POLICY', 'QUALITY-POLICY', 'quality policy', 'scheduler', 'evidence_reuse', 'EVIDENCE-REUSE',
           'PROTECTED-RUNTIME', 'protected runtime', 'REMEDIATION-PREFLIGHT', '--confirm-verdict', 'ADL_RELEASE',
           'Handoff ID', 'audit_outcome')


def text(name):
    return re.sub(r'\s+', ' ', (SKILLS / name / 'SKILL.md').read_text())


class LoopContract(unittest.TestCase):
    def test_finished_work_stays_on_its_branch(self):
        loop = text('delivery-loop')
        self.assertIn('A finished task stays on its feature branch. The loop never integrates or promotes', loop)
        self.assertNotIn('git merge', loop)
        self.assertIn('The delivery loop never calls it by itself.', text('delivery-promote'))
        self.assertIn('It applies only where the project opts in', text('delivery-promote'))
        self.assertIn('the project lists no checks. Do not promote', text('delivery-promote'))

    def test_models_judge_and_code_records(self):
        audit = text('delivery-audit')
        self.assertIn('You judge; ADL records.', audit)
        for field in ('"verdict"', '"summary"', '"findings"', '"follow_ups"'):
            self.assertIn(field, audit)
        self.assertIn('do not write the audit record', audit)
        self.assertIn('A minor gap is a follow-up with its reason, not a rejection.', audit)
        self.assertIn('There are two fix rounds', text('delivery-loop'))

    def test_chat_and_native_reviews_save_the_same_result(self):
        for name in ('delivery-loop', 'delivery-audit'):
            self.assertIn('begin-review', text(name))
            self.assertIn('record', text(name))

    def test_agents_are_told_to_leave_branches_and_settings_alone(self):
        self.assertIn('Do not create, move or delete any other branch', text('delivery-implement'))
        self.assertIn('touch another branch', text('delivery-audit'))

    def test_removed_features_are_not_mentioned(self):
        for path in SKILLS.rglob('*.md'):
            for gone in REMOVED:
                self.assertNotIn(gone.lower(), path.read_text().lower(), f'{path}: {gone}')


class PlatformContract(unittest.TestCase):
    def test_provider_launcher_platforms_are_stated_where_users_and_coordinators_read(self):
        loop = text('delivery-loop')
        self.assertIn('The launcher runs on macOS, Linux and WSL.', loop)
        self.assertIn('On native Windows it launches nothing and replies `blocked`', loop)
        readme = re.sub(r'\s+', ' ', (SKILLS.parent / 'README.md').read_text())
        self.assertIn('### Supported platforms', readme)
        self.assertIn('ADL_CHROME', readme)


class CleanupContract(unittest.TestCase):
    def test_cleanup_archives_unexpected_files_and_never_forces_removal(self):
        loop = text('delivery-loop')
        self.assertIn('Never discard files nobody reviewed', loop)
        self.assertIn('`unexpected_files`', loop)
        self.assertIn('`<slug>.unexpected/`', loop)
        self.assertIn('Never use `git worktree remove --force`', loop)
        self.assertIn('`<slug>.delegation/`', loop)
        self.assertIn('compare checksums', loop)


if __name__ == '__main__':
    unittest.main()
