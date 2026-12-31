"""Fixture suite for selfcheck: one pass, one skip with a reason, one assertion failure.

The filename does not start with "test", so regular discovery does not run it.
"""

import unittest


class MixedFixture(unittest.TestCase):
    def test_passes(self):
        self.assertEqual(1 + 1, 2)

    @unittest.skip("requires network")
    def test_skipped_requires_network(self):
        self.fail("A skipped fixture must not run.")

    def test_assertion_fails(self):
        self.assertEqual("observed", "expected")
