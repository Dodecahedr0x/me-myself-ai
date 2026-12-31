"""Fixture suite for selfcheck that never finishes within a short timeout."""

import time
import unittest


class SlowFixture(unittest.TestCase):
    def test_hangs(self):
        time.sleep(60)
