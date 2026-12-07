"""Repo copies for `tests/run.py --jobs N`: no machine state copied, nothing left behind when a copy fails.

    python tests/run.py run_repo_copies

Incident 2026-12-06: a dev machine with 2.5 GB of `brains/` plus `server/brain-trash` made each copy ~8 GB,
`--jobs 4` filled both disks, copytree died halfway and ~20 GB of copies stayed behind with nobody to clean them.
"""
from _paths import ROOT  # noqa: E402
import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_spec = importlib.util.spec_from_file_location("javis_tests_run_repo_copies", ROOT / "tests" / "run.py")
R = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(R)


def _git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                   capture_output=True)


def _write(path: Path, text="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class RepoCopies(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp(prefix="repo"))
        self.addCleanup(R.xoa_cay, self.repo)
        _write(self.repo / ".gitignore", "brains/\nserver/brain-trash/\nserver/settings.json\n")
        _write(self.repo / "server" / "main.py", "old")
        _git(self.repo, "init", "-q")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "-m", "base")
        # Uncommitted edits and new unstaged files must be copied: the run tests the code being edited.
        _write(self.repo / "server" / "main.py", "new")
        _write(self.repo / "server" / "new_module.py")
        # Machine state git ignores, plus .venv and __pycache__: must not be copied.
        _write(self.repo / "brains" / "Brain Default" / "note.md")
        _write(self.repo / "server" / "brain-trash" / "b" / "x.md")
        _write(self.repo / "server" / "settings.json", "{}")
        _write(self.repo / ".venv" / "pyvenv.cfg")
        _write(self.repo / "server" / "__pycache__" / "main.pyc")
        self.leftovers_before = list(R._SOT)
        self.addCleanup(self._restore_leftovers)

    def _restore_leftovers(self):
        for path in R._SOT[len(self.leftovers_before):]:
            R.xoa_cay(path)
        R._SOT[:] = self.leftovers_before

    def test_copies_code_but_not_machine_state(self):
        with mock.patch.object(R, "ROOT", self.repo):
            copies = R.ban_sao_repo(2)
        self.assertEqual(len(copies), 2)
        for copy in copies:
            self.assertEqual((copy / "server" / "main.py").read_text(encoding="utf-8"), "new")
            self.assertTrue((copy / "server" / "new_module.py").is_file())
            self.assertTrue((copy / ".gitignore").is_file())
            self.assertTrue((copy / ".git").is_dir(), "tests that check out old versions need git history")
            for skipped in ("brains", "server/brain-trash", "server/settings.json", ".venv", "server/__pycache__"):
                self.assertFalse((copy / skipped).exists(), f"the copy must not contain {skipped}")
        self.assertIn(str(copies[0].parent), R._SOT, "the copy root must be listed so a dying run still cleans it")

    def test_failed_copy_is_removed_at_once(self):
        real_copytree = shutil.copytree
        calls = []

        def fail_on_second(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise OSError(28, "No space left on device")
            return real_copytree(*args, **kwargs)

        with mock.patch.object(R, "ROOT", self.repo), mock.patch.object(R.shutil, "copytree", fail_on_second):
            with self.assertRaises(OSError):
                R.ban_sao_repo(3)
        self.assertFalse(os.path.exists(R._SOT[-1]), "a half-made copy must be removed at once")

    def test_not_a_git_repo_skips_nothing_extra(self):
        plain = Path(tempfile.mkdtemp(prefix="nogit"))
        self.addCleanup(R.xoa_cay, plain)
        self.assertEqual(R.git_ignored_paths(plain), set())


if __name__ == "__main__":
    unittest.main()
