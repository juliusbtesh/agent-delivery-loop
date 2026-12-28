"""Offline value checks only. Do not import or start the launcher."""
import ast
import json
from pathlib import Path
import re
import unittest


def pure_helpers():
    path = Path(__file__).resolve().parents[1] / 'skills/delivery-loop/scripts/delegate.py'
    tree = ast.parse(path.read_text(encoding='utf-8'))
    constants = {'FENCE_LINE', 'HEADING_LINE', 'SETEXT_UNDERLINE'}
    functions = {'markdown_lines', 'metadata_lines', 'field', 'worktree_v1', 'summary_worktree_matches'}
    nodes = [n for n in tree.body if
             (isinstance(n, ast.FunctionDef) and n.name in functions) or
             (isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)
              and n.targets[0].id in constants)]
    scope = {'re': re, 'json': json}
    exec(compile(ast.Module(nodes, type_ignores=[]), str(path), 'exec'), scope)
    return scope['worktree_v1'], scope['summary_worktree_matches'], scope['field']


encode, matches, legacy = pure_helpers()
ROOT = '/private/var/folders/zz/fixture/T/garden'


class SummaryWorktree(unittest.TestCase):
    def test_plain_and_decorated_legacy(self):
        for line in ('Worktree: {}', '- **Worktree:** `{}`', '__Worktree__: {}',
                     '* worktree : **{}**', '**Worktree: {}**', 'Worktree: **`{}`**'):
            with self.subTest(line=line):
                self.assertTrue(matches(line.format(ROOT), ROOT))

    def test_omitted_or_example_is_still_optional(self):
        for text in ('Base: abcdef0', '    Worktree: /example', '<!--\nWorktree: /example\n-->',
                     '~~~\nWorktree: /example\n~~~'):
            self.assertTrue(matches(text, ROOT))

    def test_realistic_invented_mac_path(self):
        path = ROOT.replace('fixture', 'a__b') + ' draft'
        self.assertNotEqual(legacy(f'Worktree: `{path}`', 'Worktree'), [path])
        self.assertFalse(matches(f'Worktree: `{path}`', path))
        self.assertEqual(encode(path), 'Worktree: {"v":1,"path":"' + path + '"}')
        self.assertTrue(matches(encode(path), path))

    def test_exact_literals(self):
        for suffix in ('', '__', '_', '**', '*', '`', ' "snow" \\ café', '<!--note', 'one:two'):
            path = ROOT + suffix
            with self.subTest(path=path):
                self.assertNotIn('<', encode(path))
                self.assertTrue(matches(encode(path), path))
                self.assertFalse(matches(encode(path), path + 'x'))

    def test_no_normalization_or_lookup(self):
        for other in ('../garden', ROOT.upper(), ROOT + '/.', ROOT + '/../garden', ROOT + '/',
                      ROOT + '__', ROOT.replace('garden', 'gar**den')):
            self.assertFalse(matches(encode(other), ROOT))
        self.assertFalse(matches(encode(ROOT + 'é'), ROOT + 'e\u0301'))

    def test_no_lossy_legacy_alias(self):
        for path in (ROOT + '_', ROOT + '*', ROOT + '`', ROOT.replace('garden', 'gar__den')):
            self.assertFalse(matches('Worktree: ' + path, ROOT))

    def test_one_visible_value_only(self):
        for extra in (encode(ROOT), encode(ROOT + '_'), f'- **Worktree:** {ROOT}',
                      'Worktree: {', 'WORKTREE: /other', 'Worktree:'):
            self.assertFalse(matches(encode(ROOT) + '\n' + extra, ROOT))
            self.assertFalse(matches(extra + '\nWorktree: ' + ROOT, ROOT))

    def test_malformed_unknown_and_conflicting(self):
        line = encode(ROOT)
        for bad in (line[:-1], line + ' extra', line.replace('"v":1', '"v":2'),
                    line.replace('"v":1', '"v":true'), line.replace('"v":1', '"v":1,"v":1'),
                    line.replace('"path":', '"path":"/other","path":'), line.replace('{', '{"verified":true,'),
                    line.replace('1,', '1, '), 'Worktree: null', 'Worktree:', 'Worktree: {"v":1}'):
            with self.subTest(bad=bad):
                self.assertFalse(matches(bad, ROOT))

    def test_malformed_object_cannot_hide_its_own_declaration(self):
        bad = 'Worktree: {"v":1,"path":"<!--"}'
        self.assertFalse(matches(bad, ROOT))
        self.assertFalse(matches(encode(ROOT) + '\n' + bad, ROOT))
        self.assertTrue(matches('~~~\n' + bad + '\n~~~\n' + encode(ROOT), ROOT))

    def test_controls_and_trailing_space_are_not_v1(self):
        for path in (ROOT + ' ', ROOT + '\n', ROOT + '\x00'):
            self.assertFalse(matches(encode(path), path))


if __name__ == '__main__':
    unittest.main()
