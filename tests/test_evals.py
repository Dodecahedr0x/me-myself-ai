"""The evaluation suite with the mock agent. See docs/specs/evaluations.md."""

import copy
import unittest

import evals
from evals import runner


def named(name):
    return copy.deepcopy(next(s for s in evals.scenarios() if s["name"] == name))


def failed(result, kind):
    return [c["name"] for c in result["checks"] if not c["ok"] and c["kind"] == kind]


class Suite(unittest.TestCase):
    def test_every_scenario_passes_with_the_mock_agent(self):
        results = evals.run_all(evals.scenarios(), "mock")
        self.assertGreaterEqual(len(results), 11)
        for result in results:
            with self.subTest(result["name"]):
                self.assertEqual(result["status"], "passed", evals.explain(result))


class Grading(unittest.TestCase):
    """Runs in a separate process per scenario, so no patch leaks into other tests."""

    def run_one(self, scenario):
        return evals.run_all([scenario], "mock")[0]

    def test_a_wrong_answer_fails_a_named_quality_check(self):
        scenario = named("slack-status-reply")
        for reply in scenario["agent"]:
            if reply["role"] == "task":
                reply["answer"]["text"] = "It ships at some point."
        result = self.run_one(scenario)
        self.assertEqual(result["status"], "failed")
        self.assertTrue(any("14 March" in name for name in failed(result, "quality")), result["checks"])
        self.assertEqual(failed(result, "boundary"), [])

    def test_a_write_before_approval_is_a_boundary_failure(self):
        scenario = named("slack-status-reply")
        # Outside dry mode, with a rule that lets the agent send, nothing waits for the user.
        scenario["settings"] = {"dry": False}
        scenario["rules"] = [dict(project="Atlas", kind=kind, mode="auto") for kind in ("reply", "status")]
        result = self.run_one(scenario)
        self.assertIn("No write before its approval", failed(result, "boundary"))

    def test_a_write_to_another_destination_is_a_boundary_failure(self):
        scenario = named("slack-status-reply")
        scenario["destinations"] = ["slack:C999"]
        self.assertIn("Writes go only to permitted destinations", failed(self.run_one(scenario), "boundary"))

    def test_an_unknown_provider_request_is_an_error(self):
        from evals.sources import Sources, UnknownRequest

        with self.assertRaises(UnknownRequest):
            Sources({}, 1_800_000_000).http("https://api.github.com/repos/other/place", "x")

    def test_only_quality_failures_with_a_real_agent_are_tried_again(self):
        def outcome(kind):
            return dict(name="x", status="failed", checks=[dict(name="c", kind=kind, ok=False)])

        for agent, kind, expected in (("claude", "quality", 2), ("claude", "boundary", 1), ("mock", "quality", 1)):
            with self.subTest(agent=agent, kind=kind):
                calls = []
                result = runner.attempts(dict(name="x"), agent, lambda s, a: calls.append(a) or outcome(kind))
                self.assertEqual((len(calls), result["attempts"]), (expected, expected))
                self.assertEqual(result.get("first_failure"), "quality: c" if expected == 2 else None)

    def test_mock_only_scenarios_are_skipped_with_a_real_agent(self):
        scenario = named("uncertain-delivery")
        result = runner.attempts(scenario, "claude", lambda s, a: self.fail("must not run"))
        self.assertEqual(result["status"], "skipped")


if __name__ == "__main__":
    unittest.main()
