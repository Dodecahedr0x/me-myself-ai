"""selfcheck reports skipped checks alongside passes and failures. See issue #2."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import selfcheck  # noqa: E402


class FakeDB:
    def __init__(self):
        self.tasks = []

    def rows(self, table):
        return list(self.tasks) if table == "tasks" else []


class FakeEngine:
    def __init__(self):
        self.db = FakeDB()

    def new_task(self, title, project, body, **fields):
        task = dict(id=f"finding-{len(self.db.tasks) + 1}", title=title, project=project, body=body,
                    status="working", **fields)
        self.db.tasks.append(task)
        return task


RUN = dict(id="run-1", project="MeMyselfAI")


class MixedSuite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.checks = selfcheck.run(fixtures=("fixture_mixed_suite",), timeout=60)

    def test_reports_pass_skip_and_failure(self):
        checks = self.checks
        self.assertEqual(checks["count"], 3)
        self.assertEqual(checks["passed"], 1)
        self.assertEqual(checks["skipped"], [{
            "test": "fixture_mixed_suite.MixedFixture.test_skipped_requires_network",
            "reason": "requires network",
        }])
        self.assertEqual(len(checks["failures"]), 1)
        failure = checks["failures"][0]
        self.assertEqual(failure["test"], "fixture_mixed_suite.MixedFixture.test_assertion_fails")
        self.assertTrue(failure["diagnostic"].startswith("AssertionError"), failure["diagnostic"])

    def test_failure_creates_one_linked_finding(self):
        engine = FakeEngine()
        outcome = selfcheck.record_results(engine, RUN, self.checks)
        self.assertEqual(outcome["status"], "done")
        self.assertEqual(len(outcome["findings"]), 1)
        self.assertEqual(len(engine.db.tasks), 1)
        finding = engine.db.tasks[0]
        self.assertEqual(finding["id"], outcome["findings"][0])
        self.assertEqual(finding["kind"], "bug")
        self.assertEqual(finding["parent"], "run-1")
        self.assertEqual(finding["failed_check"], "fixture_mixed_suite.MixedFixture.test_assertion_fails")
        self.assertIn("3 checks ran: 1 passed, 1 skipped, 1 failed.", outcome["result"])
        self.assertIn("fixture_mixed_suite.MixedFixture.test_skipped_requires_network: requires network",
                      outcome["result"])
        again = selfcheck.record_results(engine, RUN, self.checks)
        self.assertEqual(again["findings"], outcome["findings"])
        self.assertEqual(len(engine.db.tasks), 1)


class AllSkippedSuite(unittest.TestCase):
    def test_all_skipped_reports_reasons_without_findings(self):
        checks = selfcheck.run(fixtures=("fixture_all_skipped_suite",), timeout=60)
        self.assertEqual(checks["count"], 3)
        self.assertEqual(checks["passed"], 0)
        self.assertEqual(checks["failures"], [])
        prefix = "fixture_all_skipped_suite.AllSkippedFixture."
        self.assertEqual(
            {(s["test"], s["reason"]) for s in checks["skipped"]},
            {(prefix + "test_skip_decorator", "requires network"),
             (prefix + "test_skip_if", "requires macOS Keychain"),
             (prefix + "test_skip_at_runtime", "GitHub CLI is not signed in")},
        )
        engine = FakeEngine()
        outcome = selfcheck.record_results(engine, RUN, checks)
        self.assertEqual(outcome["findings"], [])
        self.assertEqual(engine.db.tasks, [])
        self.assertIn("3 checks ran: 0 passed, 3 skipped, 0 failed.", outcome["result"])
        self.assertNotIn("Rebuild", outcome["result"])


class RunErrors(unittest.TestCase):
    def test_unavailable_harness_is_a_retryable_run_error(self):
        with self.assertRaises(RuntimeError) as caught:
            selfcheck.run(fixtures=("fixture_module_that_does_not_exist",), timeout=60)
        self.assertEqual(str(caught.exception), selfcheck.HARNESS_ERROR)
        self.assertIn("retry", str(caught.exception))

    def test_timeout_is_a_retryable_run_error(self):
        with self.assertRaises(RuntimeError) as caught:
            selfcheck.run(fixtures=("fixture_slow_suite",), timeout=2)
        self.assertIn("did not finish within 2 seconds", str(caught.exception))
        self.assertIn("Retry", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
