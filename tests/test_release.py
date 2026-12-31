"""The release script with a local origin and stand-in evaluations. See docs/specs/evaluations.md#on-releases."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/release.sh"


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.origin, self.repo = root / "origin.git", root / "repo"
        self.env = dict(os.environ, HOME=str(root), GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        for who in ("AUTHOR", "COMMITTER"):
            self.env.update({f"GIT_{who}_NAME": "Fixture", f"GIT_{who}_EMAIL": "fixture@example.test"})
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True, env=self.env)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.repo)], check=True, env=self.env)
        (self.repo / "scripts").mkdir()
        shutil.copy(SCRIPT, self.repo / "scripts/release.sh")
        self.evaluations(0)
        self.git("remote", "add", "origin", str(self.origin))
        self.git("add", "-A")
        self.git("commit", "-qm", "Fixture")
        self.git("push", "-q", "origin", "main")

    def evaluations(self, code):
        """A stand-in for the evals package: both agents pass, or Codex fails."""
        (self.repo / "evals.py").write_text(
            f"print('Evaluated with claude: 9 passed')\nprint('Evaluated with codex: {0 if code else 9} passed')\nraise SystemExit({code})\n")

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True, env=self.env, text=True,
                              capture_output=True).stdout.strip()

    def release(self, *args):
        return subprocess.run(["sh", str(self.repo / "scripts/release.sh"), *args], env=self.env, text=True,
                              capture_output=True, cwd=self.repo)

    def published(self):
        return self.git("ls-remote", "--tags", "origin")

    def test_a_passing_run_pushes_a_tag_with_both_results(self):
        result = self.release("v1.2.0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("refs/tags/v1.2.0", self.published())
        message = self.git("tag", "-l", "--format=%(contents)", "v1.2.0")
        self.assertIn("Evaluated with claude: 9 passed", message)
        self.assertIn("Evaluated with codex: 9 passed", message)

    def test_a_failed_scenario_makes_no_tag(self):
        self.evaluations(1)
        self.git("commit", "-qam", "Broken")
        self.git("push", "-q", "origin", "main")
        self.assertNotEqual(self.release("v1.2.0").returncode, 0)
        self.assertEqual((self.published(), self.git("tag")), ("", ""))

    def assertRefused(self, reason, *args):
        result = self.release(*args)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(reason, result.stderr)
        self.assertNotIn("Evaluated", result.stdout, "no usage is spent on a release that cannot go out")
        self.assertNotIn("v1.2.0", self.published())

    def test_an_incorrect_version_is_refused(self):
        for version in ((), ("1.2.0",), ("v1",), ("v1.2.0-beta",), ("v1.2.0; ls",)):
            with self.subTest(version):
                self.assertRefused("Usage", *version)

    def test_a_checkout_with_changes_is_refused(self):
        (self.repo / "new.txt").write_text("x")
        self.assertRefused("not clean", "v1.2.0")

    def test_a_commit_that_is_not_main_is_refused(self):
        self.git("commit", "-q", "--allow-empty", "-m", "Local")
        self.assertRefused("origin/main", "v1.2.0")

    def test_an_existing_tag_is_refused(self):
        self.git("tag", "v1.1.0")
        self.assertRefused("exists", "v1.1.0")


if __name__ == "__main__":
    unittest.main()
