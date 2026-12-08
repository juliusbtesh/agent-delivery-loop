"""The delivery skills' written contract for owed verification and cleanup, which the launcher relies on."""
from pathlib import Path
import re
import unittest

SKILLS = Path(__file__).resolve().parents[1] / 'skills'


def text(name):
    return re.sub(r'\s+', ' ', (SKILLS / name / 'SKILL.md').read_text())


class OwedVerificationContract(unittest.TestCase):
    def test_auditor_records_owed_verification_in_its_record_not_the_task_source(self):
        audit = text('delivery-audit')
        self.assertNotIn('add a task to the task source saying what is owed', audit)
        self.assertIn('that status line is the only task-source change the closure makes', audit)
        self.assertIn('do not add it to the task source yourself', audit)
        self.assertIn('`Owed verification: <what is owed> \u2014 waits for <what>`', audit)
        self.assertIn('`Owed verification: None`', audit)

    def test_coordinator_records_it_after_closure_and_stops_before_integration_otherwise(self):
        loop = text('delivery-loop')
        self.assertIn('add a task to the task source that says what is owed and what it waits for', loop)
        self.assertIn('in one bookkeeping commit directly on the accepted commit that adds only those entries', loop)
        self.assertIn('stop that task before integration and report **accepted, owed verification not recorded**',
                      loop)
        self.assertIn('A task whose owed verification was not recorded is not integrated.', loop)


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
