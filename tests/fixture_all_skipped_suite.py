"""Fixture suite for selfcheck where every check is skipped with its own reason."""

import unittest


class AllSkippedFixture(unittest.TestCase):
    @unittest.skip("requires network")
    def test_skip_decorator(self):
        self.fail("A skipped fixture must not run.")

    @unittest.skipIf(True, "requires macOS Keychain")
    def test_skip_if(self):
        self.fail("A skipped fixture must not run.")

    def test_skip_at_runtime(self):
        self.skipTest("GitHub CLI is not signed in")
        self.fail("A skipped fixture must not run.")
