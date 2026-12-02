import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from polydev.qa.regression import compare_checks

class RegressionTests(unittest.TestCase):
    def test_same_new_test_on_base_and_candidate(self):
        self._assert_exact_comparison()

    def test_comparison_in_a_worktree_parent_with_a_path_alias(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "target"
            target.mkdir()
            alias = Path(folder) / "alias"
            try:
                alias.symlink_to(target, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("Directory symlinks unavailable")
            with patch("polydev.qa.regression.TemporaryDirectory",
                       side_effect=lambda **options: tempfile.TemporaryDirectory(dir=alias, **options)):
                self._assert_exact_comparison()

    def _assert_exact_comparison(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            def git(*args): return subprocess.check_output(['git',*args],cwd=root,stderr=subprocess.DEVNULL).decode().strip()
            git('init','-b','main');git('config','user.name','Test');git('config','user.email','test@example.invalid');git('config','commit.gpgsign','false')
            git('config','core.autocrlf','true')
            (root/'app.py').write_text('value=1\n')
            (root/'tests').mkdir()
            (root/'tests/.gitkeep').touch()
            git('add','.');git('commit','-m','base');base=git('rev-parse','HEAD')
            (root/'app.py').write_text('value=2\n')
            (root/'tests/test_bug.py').write_text('import unittest\nfrom app import value\nclass Regression(unittest.TestCase):\n    def test_value(self): self.assertEqual(value,2)\n')
            git('add','.');git('commit','-m','candidate');sha=git('rev-parse','HEAD')
            with self.assertRaises(ValueError): compare_checks(root,base,sha,['python-unittest'])
            without_overlay = compare_checks(root, base, sha, ['python-unittest'], allow_exec=True)
            self.assertEqual(without_overlay['verdict'], 'inconclusive', without_overlay)
            self.assertEqual(without_overlay['evidence_issues'], [
                {'revision': 'base', 'check': 'python-unittest', 'reason': 'No unittest tests ran'},
            ])
            r=compare_checks(root,base,sha,['python-unittest'],allow_exec=True,regression_test='tests/test_bug.py')
            self.assertEqual(r['verdict'],'base_failed_candidate_passed',r);self.assertEqual(git('rev-parse','HEAD'),sha);self.assertEqual(git('status','--porcelain'),'')
            self.assertEqual(len(git('worktree','list','--porcelain').split('worktree ')),2)
