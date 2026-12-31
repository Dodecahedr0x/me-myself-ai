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
from prompts import guidance
import connectors


REPOSITORY = "Dodecahedr0x/me-myself-ai"
PROJECT = "MeMyselfAI"
FIXTURES = ("test_http", "test_bug_integration")


TIMEOUT = 120
HARNESS_ERROR = "The installed workflow checks could not run. Rebuild the app and retry."


def run(fixtures=FIXTURES, timeout=TIMEOUT):
    """The count, the passed count, the failures and the skipped checks of the fixture modules.

    They run in a clean child process. A RuntimeError means that the run itself failed, and a retry is safe.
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
            process.check_returncode()
            return json.loads(process.stdout)
        except subprocess.TimeoutExpired:
            raise RuntimeError(
                f"The installed workflow checks did not finish within {timeout} seconds. Retry the run.") from None
        except (OSError, ValueError, subprocess.CalledProcessError):
            raise RuntimeError(HARNESS_ERROR) from None


def _summary(checks):
    """The counts, then each skipped check with its reason. A skip is never a finding."""
    skipped = checks["skipped"]
    lines = [f"{checks['count']} checks ran: {checks['passed']} passed, {len(skipped)} skipped, "
             f"{len(checks['failures'])} failed."]
    if skipped:
        lines.append("Skipped:")
    return "\n".join(lines + [f"- {entry['test']}: {entry['reason']}" for entry in skipped])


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
    return dict(status="done", findings=findings, result=_summary(checks))


def _github_source(engine, task):
    sources = [c for c in engine.db.rows("connections")
               if c["kind"] == "github" and not c.get("unavailable")
               and c["config"].get("repository", "").casefold() == REPOSITORY.casefold()
               and (not task.get("github") or c["id"] == task["github"])]
    if len(sources) != 1:
        raise ValueError(f"Connect one GitHub account for {REPOSITORY}, then retry this finding.")
    return sources[0]


def _ask_agent(engine, task, payload, failure):
    """The agent's draft text and no decision, or no text and the decision for the question it asked."""
    response = engine.infer("task", payload, task["project"], task["id"])
    if response["outcome"] == "question":
        return None, engine.decision(task, response["text"])
    if response["outcome"] != "draft":
        raise ValueError(failure)
    return response["text"], None


def _prepare_issue(engine, task, github):
    body = task["body"]
    if task["feedback"]:
        body, decision = _ask_agent(engine, task, {
            "instruction": guidance.REVISE_ISSUE,
            "task": {"title": task["title"], "body": body, "feedback": task["feedback"]},
        }, "The agent did not return a revised issue body. Retry preparation.")
        if body is None:
            return decision
    change = bugflow.prepare(dict(task, body=body), None, github, connectors.github_request, connectors.github_identity)
    return dict(change, github=github["id"], question="", new_feedback="")


def _prepare_fix(engine, task, github):
    paths = engine.repository_candidates(task, github)
    if task.get("repository"):
        paths = [p for p in paths if p == task["repository"]]
    if len(paths) != 1:
        raise ValueError(f"Link one checkout of {REPOSITORY} under Projects → {task['project']}, then retry.")
    return engine.prepare(dict(task, repository=paths[0], github=github["id"]))


def _prepare_review(engine, task, github):
    """The next publishing step while one remains, else a review comment for the published pull request."""
    change = bugflow.prepare(task, None, github, connectors.github_request, connectors.github_identity)
    if change:
        return change
    patch, base = bugflow.review_patch(task, github, connectors.github_request)
    text, decision = _ask_agent(engine, task, {
        "instruction": guidance.REVIEW_PATCH,
        "task": {"title": task["title"], "body": task["body"], "feedback": task["feedback"]},
        "files_changed": patch,
    }, "The reviewer did not return a review comment. Retry preparation.")
    if text is None:
        return decision
    milestones = task["milestones"]
    payload = dict(event="COMMENT", commit_id=milestones["revision"], body=text)
    change = bugflow.action("submit PR review", connectors.github_identity(github), milestones["url"], payload, text)
    return dict(change, review_base=base, complete_after_send=True, question="", new_feedback="")


def prepare_finding(engine, task):
    github = _github_source(engine, task)
    milestones = task.get("milestones", {})
    if engine.rule(task["project"], "bug") == "user" and not task["feedback"]:
        return engine.decision(task, "How should I handle this app finding?")
    if not milestones.get("issue"):
        return _prepare_issue(engine, task, github)
    if not milestones.get("pr"):
        return _prepare_fix(engine, task, github)
    return _prepare_review(engine, task, github)


class _Result(unittest.TestResult):
    """Keeps the exception line of each failure: the last line of a traceback can be a part of a diff."""

    def __init__(self):
        super().__init__()
        self.diagnostics = {}

    def addError(self, test, err):
        super().addError(test, err)
        self.diagnostics[test.id()] = "".join(traceback.format_exception_only(err[0], err[1])).strip()

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.diagnostics[test.id()] = "".join(traceback.format_exception_only(err[0], err[1])).strip()


def report(result, home):
    """What the child process prints. Texts do not show the temporary folder."""
    def clean(text):
        return text.replace(home, "<temporary folder>")[:1200]

    failures = [{"test": case.id(), "diagnostic": clean(result.diagnostics.get(case.id())
                                                       or detail.strip().splitlines()[-1])}
                for case, detail in result.errors + result.failures]
    skipped = [{"test": case.id(), "reason": clean(str(reason))} for case, reason in result.skipped]
    return {"count": result.testsRun, "passed": max(0, result.testsRun - len(failures) - len(skipped)),
            "failures": failures, "skipped": skipped}


if __name__ == "__main__":
    from importlib import import_module

    sys.path.insert(0, str(Path(__file__).resolve().parent / "tests"))
    suite = unittest.TestSuite()
    for name in sys.argv[1:] or FIXTURES:
        suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(import_module(name)))
    result = _Result()
    suite.run(result)
    if not result.testsRun:
        sys.exit(1)
    print(json.dumps(report(result, os.environ["HOME"])))
