"""Run installed workflow fixtures in a separate process with temporary user data."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import traceback
import unittest

import bugflow
import connectors


REPOSITORY = "Dodecahedr0x/me-myself-ai"
PROJECT = "MeMyselfAI"
FIXTURES = ("test_http", "test_bug_integration")
TIMEOUT = 120
HARNESS_ERROR = "The installed workflow checks could not run. Rebuild the app and retry."


def run(fixtures=FIXTURES, timeout=TIMEOUT):
    """Run the fixture modules in a clean child process.

    Returns {count, passed, failures, skipped}. Raises RuntimeError, a retryable run error, when the
    harness is unavailable, exits abnormally, prints unreadable output or does not finish in time.
    """
    with tempfile.TemporaryDirectory(prefix="memyselfai-check-") as home:
        try:
            process = subprocess.run(
                [sys.executable, "-E", "-s", "-B", str(Path(__file__).resolve()), *fixtures],
                cwd=home,
                env={"HOME": home, "TMPDIR": home, "PATH": os.defpath, "GIT_CONFIG_NOSYSTEM": "1"},
                capture_output=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError(
                f"The installed workflow checks did not finish within {timeout} seconds. Retry the run."
            ) from None
        except OSError:
            raise RuntimeError(HARNESS_ERROR) from None
        if process.returncode:
            raise RuntimeError(HARNESS_ERROR)
        try:
            checks = json.loads(process.stdout)
        except ValueError:
            raise RuntimeError(HARNESS_ERROR) from None
        if not isinstance(checks, dict) or not isinstance(checks.get("failures"), list):
            raise RuntimeError(HARNESS_ERROR)
        return checks


def record_results(engine, task, checks):
    findings = []
    for failure in checks["failures"]:
        test = failure["test"]
        case = next((row for row in engine.db.rows("tasks")
                     if row.get("failed_check") == test
                     and row["status"] not in {"done", "dismissed", "skipped"}), None)
        if not case:
            case = engine.new_task(
                "Workflow check failed: " + test.split(".")[-1], task["project"],
                f"Run {test} from the app's workflow checks.\nObserved: {failure['diagnostic']}",
                source="App testing", special="app_finding", kind="bug",
                parent=task["id"], failed_check=test,
            )
        if case["id"] not in findings:
            findings.append(case["id"])
    # Skips are reported with their reasons but never become bug findings.
    skipped = checks.get("skipped", [])
    failed = len(checks["failures"])
    passed = checks.get("passed", max(0, checks["count"] - failed - len(skipped)))
    lines = [f"{checks['count']} checks ran: {passed} passed, {len(skipped)} skipped, {failed} failed."]
    if skipped:
        lines.append("Skipped:")
        lines.extend(f"- {entry['test']}: {entry['reason']}" for entry in skipped)
    return dict(status="done", findings=findings, result="\n".join(lines))


def prepare_finding(engine, task):
    sources = [c for c in engine.db.rows("connections")
               if c["kind"] == "github" and not c.get("unavailable")
               and c["config"].get("repository", "").casefold() == REPOSITORY.casefold()
               and (not task.get("github") or c["id"] == task["github"])]
    if len(sources) != 1:
        raise ValueError(f"Connect one GitHub account for {REPOSITORY}, then retry this finding.")
    github = sources[0]
    milestones = task.get("milestones", {})
    if engine.rule(task["project"], "bug") == "user" and not task["feedback"]:
        return engine.decision(task, "How should I handle this app finding?")
    if not milestones.get("issue"):
        body = task["body"]
        if task["feedback"]:
            response = engine.infer("task", {
                "instruction": "Revise the proposed issue body using the maintainer's feedback. Return the exact body as a draft.",
                "task": {"title": task["title"], "body": body, "feedback": task["feedback"]},
            }, task["project"], task["id"])
            if response["outcome"] == "question":
                return engine.decision(task, response["text"])
            if response["outcome"] != "draft":
                raise ValueError("The agent did not return a revised issue body. Retry preparation.")
            body = response["text"]
        change = bugflow.prepare(dict(task, body=body), None, github, connectors.github_request, connectors.github_identity)
        return dict(change, github=github["id"], question="", new_feedback="")
    if not milestones.get("pr"):
        paths = engine.repository_candidates(task, github)
        if task.get("repository"):
            paths = [p for p in paths if p == task["repository"]]
        if len(paths) != 1:
            raise ValueError(f"Link one checkout of {REPOSITORY} under Projects → {task['project']}, then retry.")
        return engine.prepare(dict(task, repository=paths[0], github=github["id"]))

    change = bugflow.prepare(task, None, github, connectors.github_request, connectors.github_identity)
    if change:
        return change
    patch, base = bugflow.review_patch(task, github, connectors.github_request)
    response = engine.infer("task", {
        "instruction": "Review the pull request patch against the reported behavior. Return a draft comment with concrete findings and testing gaps, or state that you found none. Cite files. Never claim tests ran without evidence.",
        "task": {"title": task["title"], "body": task["body"], "feedback": task["feedback"]},
        "files_changed": patch,
    }, task["project"], task["id"])
    if response["outcome"] == "question":
        return engine.decision(task, response["text"])
    if response["outcome"] != "draft":
        raise ValueError("The reviewer did not return a review comment. Retry preparation.")
    payload = dict(event="COMMENT", commit_id=milestones["revision"], body=response["text"])
    change = bugflow.action("submit PR review", connectors.github_identity(github),
                            milestones["url"], payload, response["text"])
    return dict(change, review_base=base, complete_after_send=True, question="", new_feedback="")


class _Result(unittest.TestResult):
    """Keeps the exception line of each error and failure.

    The last traceback line is not always the exception: assertEqual on strings ends with a diff.
    """

    def __init__(self):
        super().__init__()
        self.diagnostics = {}

    def _note(self, test, err):
        try:
            text = "".join(traceback.format_exception_only(err[0], err[1])).strip()
        except Exception:
            text = ""
        if text:
            self.diagnostics.setdefault(test.id(), text)

    def addError(self, test, err):
        super().addError(test, err)
        self._note(test, err)

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self._note(test, err)


if __name__ == "__main__":
    from importlib import import_module

    sys.path.insert(0, str(Path(__file__).resolve().parent / "tests"))
    suite = unittest.TestSuite()
    for name in sys.argv[1:] or FIXTURES:
        suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(import_module(name)))
    result = _Result()
    suite.run(result)
    if not result.testsRun:
        # Nothing loaded: the harness is unusable, which the parent reports as a retryable error.
        sys.exit(1)
    home = os.environ["HOME"]

    def scrub(text):
        return text.replace(home, "<temporary folder>")

    failures = []
    for case, detail in result.errors + result.failures:
        diagnostic = result.diagnostics.get(case.id()) or detail.strip().splitlines()[-1]
        failures.append({"test": case.id(), "diagnostic": scrub(diagnostic)[:1200]})
    skipped = [{"test": case.id(), "reason": scrub(str(reason))[:1200]} for case, reason in result.skipped]
    passed = max(0, result.testsRun - len(failures) - len(skipped))
    print(json.dumps({"count": result.testsRun, "passed": passed, "failures": failures, "skipped": skipped}))
