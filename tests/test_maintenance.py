"""Repository maintenance: the orchestrator dispatches it, agents propose it, the executor checks and writes.

See docs/specs/repository-maintenance.md. GitHub is a fixture; nothing reaches a provider.
"""

import copy
import json
import tempfile
import unittest
from unittest.mock import patch

import app_mcp
import connectors
import orchestrator
from engine import Engine, digest

REPO = "me/app"
HEAD = "a" * 40
NEW_HEAD = "b" * 40


class FakeGitHub:
    """Answers the repository API paths maintenance uses and records every write."""

    def __init__(self):
        self.issues = {
            12: dict(number=12, state="open", title="Export drops empty rows", body="Rows vanish.",
                     html_url=f"https://github.com/{REPO}/issues/12"),
            20: dict(number=20, state="open", title="Keep empty rows", body="Covers #12.",
                     html_url=f"https://github.com/{REPO}/pull/20", pull_request={}),
        }
        self.pulls = {
            20: dict(number=20, state="open", merged=False, draft=False, mergeable=True, mergeable_state="clean",
                     title="Keep empty rows", body="Covers #12.", head=dict(sha=HEAD),
                     base=dict(ref="main", repo=dict(full_name=REPO))),
        }
        self.reviews = {20: [dict(user=dict(login="ana"), state="APPROVED", commit_id=HEAD)]}
        self.timeline = {12: []}
        self.writes = []

    def __call__(self, conn, method, suffix, data=None):
        assert conn["config"]["repository"] == REPO
        parts = suffix.split("/")
        if method == "GET":
            if parts[0] == "issues" and len(parts) == 2:
                return copy.deepcopy(self.issues[int(parts[1])])
            if parts[0] == "issues" and parts[2] == "timeline":
                return copy.deepcopy(self.timeline.get(int(parts[1]), []))
            if parts[0] == "pulls" and len(parts) == 2:
                if int(parts[1]) not in self.pulls:
                    raise connectors.Rejected("Provider returned HTTP 404.")
                return copy.deepcopy(self.pulls[int(parts[1])])
            if parts[0] == "pulls" and parts[2] == "reviews":
                return copy.deepcopy(self.reviews.get(int(parts[1]), []))
            raise AssertionError(suffix)
        self.writes.append((method, suffix, data))
        if method == "PUT" and parts[2] == "merge":
            if data["sha"] != self.pulls[int(parts[1])]["head"]["sha"]:
                raise connectors.Rejected("Provider returned HTTP 409.")
            return dict(merged=True, sha="c" * 40)
        if method == "POST" and parts[2] == "comments":
            return dict(id=1)
        if method == "PATCH":
            self.issues[int(parts[1])].update(state="closed")
            return dict(state="closed", html_url=self.issues[int(parts[1])]["html_url"])
        raise AssertionError(suffix)


class Fixture(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.now = 1_800_000_000
        self.engine = Engine(directory.name, lambda: self.now)
        self.addCleanup(self.engine.close)
        self.db = self.engine.db
        self.engine.add_project("A", "")
        self.gh = dict(id="gh", kind="github", label="app", config={"repository": REPO}, status="Connected")
        self.mail = dict(id="mail", kind="email", label="mail", config={}, status="Connected")
        for c in (self.gh, self.mail):
            self.db.put("connections", c)
        self.issue = self.event(self.gh, "issue:me/app:12", "Export drops empty rows", f"{REPO}#12",
                                dict(repository=REPO, number=12, state="open", is_pull_request=False, merged=False))
        self.pr = self.event(self.gh, "issue:me/app:20", "Keep empty rows", f"{REPO}#20",
                             dict(repository=REPO, number=20, state="open", is_pull_request=True, merged=False))
        self.email = self.event(self.mail, "m1", "Invoice", "client@example.com", {"subject": "Invoice"})
        self.github = FakeGitHub()
        for target in (patch.object(connectors, "github_request", self.github),
                       patch.object(connectors, "github_identity", return_value="me")):
            target.start()
            self.addCleanup(target.stop)

    def event(self, conn, key, title, destination, context):
        raw = dict(key=key, timestamp=self.now, title=title, body="", destination=destination, account="me",
                   authored=False, owned=False, context=context)
        with patch("engine.worker.run_agent", return_value={"relevant": False}):
            self.engine.ingest(conn, raw)
        e = self.db.get("events", digest(conn["id"], key))
        e["project"] = "A"
        self.db.put("events", e)
        return e["id"]

    def call(self, session, name, **args):
        reply = app_mcp.handle(self.engine.mcp_tools, session, {
            "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})
        out = json.loads(reply["result"]["content"][0]["text"])
        return out, reply["result"]["isError"] or "refused" in out

    def orchestrator(self):
        return self.engine.mcp_sessions.get(self.engine.mcp_sessions.issue(app_mcp.ORCHESTRATOR))

    def dispatch(self, evidence, kind="github_maintenance"):
        out, error = self.call(self.orchestrator(), "dispatch_task", type=kind, title="Tidy", evidence=evidence)
        self.assertFalse(error, out)
        task = out["task"]
        return task, self.engine.mcp_sessions.get(
            self.engine.mcp_sessions.issue(app_mcp.TASK, task, self.engine.task_actions(task)))

    def merged(self):
        self.github.pulls[20].update(state="closed", merged=True)
        self.github.issues[20].update(state="closed")


class DispatchAndCapabilities(Fixture):
    def test_sweep_names_maintenance_and_items_carry_github_state(self):
        prompt = orchestrator.PURPOSES["sweep"] + orchestrator.PREAMBLE
        self.assertIn("github_maintenance", prompt)
        self.assertIn("merged pull request already solved", prompt)
        self.assertIn("approving review", prompt)
        item, _ = self.call(self.orchestrator(), "read_item", id=self.pr)
        self.assertEqual((item["number"], item["is_pull_request"], item["state"]), (20, True, "open"))

    def test_only_maintenance_agents_get_maintenance_tools(self):
        task, session = self.dispatch(self.issue)
        self.assertEqual(self.db.get("tasks", task)["kind"], "maintenance")
        names = {t["name"] for t in self.engine.mcp_tools.visible(session)}
        self.assertTrue({"read_github", "close_issue", "merge_pull_request"} <= names)
        self.assertFalse({"comment", "send_email"} & names)
        _, mail = self.dispatch(self.email, "email_reply")
        names = {t["name"] for t in self.engine.mcp_tools.visible(mail)}
        self.assertFalse({"read_github", "close_issue", "merge_pull_request"} & names)
        self.assertTrue(self.call(mail, "close_issue", issue=12, pull=20, text="Done")[1])
        for name, args in (("read_github", {}), ("close_issue", dict(issue=12, pull=20, text="x")),
                           ("merge_pull_request", dict(sha=HEAD, text="x"))):
            self.assertTrue(self.call(self.orchestrator(), name, **args)[1], name)
        self.assertEqual(self.github.writes, [])

    def test_read_github_shows_linked_pulls_reviews_and_mergeability(self):
        self.merged()
        self.github.timeline[12] = [dict(event="cross-referenced", source=dict(issue=dict(
            number=20, title="Keep empty rows", state="closed", pull_request=dict(merged_at="2026-11-28T10:00:00Z"),
            repository=dict(full_name=REPO))))]
        _, session = self.dispatch(self.issue)
        issue, error = self.call(session, "read_github")
        self.assertFalse(error, issue)
        self.assertEqual(issue["pull_requests"], [dict(number=20, title="Keep empty rows", state="closed",
                                                       merged=True, repository=REPO)])
        pr, _ = self.call(session, "read_github", number=20)
        self.assertEqual((pr["merged"], pr["references"], pr["reviews"][0]["state"]), (True, [12], "APPROVED"))


class CloseIssue(Fixture):
    def test_dry_mode_close_waits_for_approval_then_comments_and_closes_once(self):
        self.merged()
        task, session = self.dispatch(self.issue)
        out, error = self.call(session, "close_issue", issue=12, pull=20, text="Fixed by #20.")
        self.assertFalse(error, out)
        self.assertEqual(out["status"], "pending_review")
        self.assertEqual(self.github.writes, [])
        t = self.db.get("tasks", task)
        self.assertEqual((t["operation"], t["destination"], t["account"], t["draft"]),
                         ("close issue", f"{REPO}#12", "me", "Fixed by #20."))
        self.engine.deliver(task, out["action_version"])
        self.assertEqual(self.github.writes, [
            ("POST", "issues/12/comments", {"body": "Fixed by #20."}),
            ("PATCH", "issues/12", {"state": "closed", "state_reason": "completed"}),
        ])
        self.assertEqual(self.db.get("tasks", task)["status"], "done")

    def test_a_merged_pr_task_can_close_the_issue_it_references(self):
        self.merged()
        _, session = self.dispatch(self.pr)
        out, error = self.call(session, "close_issue", issue=12, pull=20, text="Fixed by #20.")
        self.assertFalse(error, out)

    def test_close_is_refused_unless_a_merged_pr_here_references_the_issue(self):
        _, session = self.dispatch(self.issue)
        out, error = self.call(session, "close_issue", issue=12, pull=20, text="Fixed.")
        self.assertTrue(error)
        self.assertIn("not merged", out["refused"])
        self.merged()
        self.github.pulls[20]["base"]["repo"]["full_name"] = "someone/else"
        self.assertIn("not a pull request in", self.call(session, "close_issue", issue=12, pull=20, text="x")[0]["refused"])
        self.github.pulls[20]["base"]["repo"]["full_name"] = REPO
        self.github.pulls[20]["body"] = "Covers #120 and #1."
        self.assertIn("does not reference", self.call(session, "close_issue", issue=12, pull=20, text="x")[0]["refused"])
        self.github.issues[13] = dict(number=13, state="open", title="Other", body="")
        self.github.pulls[20]["body"] = "Covers #13."
        self.assertIn("this task's item", self.call(session, "close_issue", issue=13, pull=20, text="x")[0]["refused"])
        self.assertEqual(self.github.writes, [])
        self.assertEqual(self.db.get("tasks", self.issue)["status"], "queued")


class MergePullRequest(Fixture):
    def test_merge_is_refused_unless_approved_clean_and_at_head(self):
        _, session = self.dispatch(self.pr)
        cases = [
            (dict(draft=True), "draft"),
            (dict(mergeable_state="blocked"), "blocked"),
            (dict(mergeable=None), "still calculating"),
            (dict(head=dict(sha=NEW_HEAD)), "new commits"),
        ]
        for change, message in cases:
            original = copy.deepcopy(self.github.pulls[20])
            self.github.pulls[20].update(change)
            out, error = self.call(session, "merge_pull_request", sha=HEAD, text="Approved.")
            self.assertTrue(error, change)
            self.assertIn(message, out["refused"])
            self.github.pulls[20] = original
        self.github.reviews[20] = [dict(user=dict(login="ana"), state="APPROVED", commit_id=NEW_HEAD)]
        self.assertIn("No approving review", self.call(session, "merge_pull_request", sha=HEAD, text="x")[0]["refused"])
        self.github.reviews[20] = [dict(user=dict(login="ana"), state="APPROVED", commit_id=HEAD),
                                   dict(user=dict(login="bo"), state="CHANGES_REQUESTED", commit_id=HEAD)]
        self.assertIn("requested changes", self.call(session, "merge_pull_request", sha=HEAD, text="x")[0]["refused"])
        self.assertEqual(self.github.writes, [])

    def test_merge_runs_without_review_only_when_both_rules_allow_it(self):
        self.engine.action({"op": "settings", "dry": False})
        self.engine.action({"op": "rule", "project": "A", "kind": "maintenance", "mode": "auto"})
        task, session = self.dispatch(self.pr)
        out, _ = self.call(session, "merge_pull_request", sha=HEAD, text="Approved by ana; checks pass.")
        self.assertEqual(out["status"], "pending_review")
        self.assertEqual(self.github.writes, [])
        self.engine.action({"op": "rule", "project": "A", "kind": "merge pull request", "mode": "auto"})
        out, _ = self.call(session, "merge_pull_request", sha=HEAD, text="Approved by ana; checks pass.")
        self.assertEqual(out["status"], "sent", out)
        self.assertEqual(self.github.writes, [("PUT", "pulls/20/merge", {"sha": HEAD, "merge_method": "squash"})])
        self.assertEqual(self.db.get("tasks", task)["status"], "done")

    def test_a_head_that_moves_after_approval_fails_without_merging(self):
        task, session = self.dispatch(self.pr)
        out, _ = self.call(session, "merge_pull_request", sha=HEAD, method="rebase", text="Approved.")
        self.assertEqual(out["status"], "pending_review")
        self.assertIn("(rebase) at " + HEAD[:12], self.db.get("tasks", task)["draft"])
        self.github.pulls[20]["head"]["sha"] = NEW_HEAD
        with self.assertRaises(ValueError):
            self.engine.deliver(task, out["action_version"])
        self.assertEqual(self.github.writes, [])
        self.assertEqual(self.db.get("tasks", task)["status"], "failed")


if __name__ == "__main__":
    unittest.main()
