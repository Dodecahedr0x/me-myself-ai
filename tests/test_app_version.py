"""The dashboard shows the running app version under its logo (docs/specs/app-updates.md)."""

import tempfile
import unittest
from unittest.mock import patch

from engine import Engine


class AppVersionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.engine = Engine(folder.name, lambda: 10000)
        self.addCleanup(self.engine.close)

    def test_state_reports_the_version_the_app_passed(self):
        with patch.dict("os.environ", {"MEMYSELFAI_APP_VERSION": "0.3.1"}):
            self.assertEqual(self.engine.state()["app_version"], "0.3.1")

    def test_state_without_the_app_has_no_version(self):
        with patch.dict("os.environ", {}, clear=False) as env:
            env.pop("MEMYSELFAI_APP_VERSION", None)
            self.assertEqual(self.engine.state()["app_version"], "")


if __name__ == "__main__":
    unittest.main()
