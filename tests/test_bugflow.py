"""Exercise the GitHub milestone workflow with a fixture repository and transport."""

import copy
import hashlib
import unittest
from unittest.mock import Mock, patch

import bugflow as b
import connectors as c


class Github:
    def __init__(self):
        self.calls = []
        self.base = "a" * 40
        self.rev = "b" * 40
        self.repo = "sample/project"
        self.issue = dict(number=4, state="open", assignees=[])
        self.pr = {}
        self.refs = []

    def __call__(self, conn, method, path, data=None):
        self.calls.append((method, path, data))
        responses = {
            ("GET", ""): dict(default_branch="master", full_name=self.repo),
            ("GET", "issues/4"): self.issue,
            ("GET", "git/ref/heads/master"): {"object": {"sha": self.base}},
            ("GET", "git/commits/" + self.base): {"tree": {"sha": "basetree"}},
            ("POST", "git/trees"): {"sha": "newtree"},
            ("POST", "git/commits"): {"sha": self.rev},
            ("POST", "git/refs"): {"ref": "refs/heads/memyselfai/fix-task1"},
            ("GET", "git/ref/heads/memyselfai/fix-task1"): {"object": {"sha": self.rev}},
            ("GET", "pulls/9"): self.pr,
            ("GET", "git/matching-refs/heads/memyselfai/fix-task1"): self.refs,
        }
        if (method, path) == ("POST", "git/refs"):
            self.refs = [{"ref": data["ref"]}]
        if (method, path) == ("POST", "pulls"):
            self.pr = dict(
                number=9,
                html_url="https://github.com/sample/project/pull/9",
                state="open",
                mergeable=True,
                body=data["body"],
                head=dict(ref=data["head"], sha=self.rev, repo={"full_name": self.repo}),
                base=dict(ref=data["base"], repo={"full_name": self.repo}),
            )
            return self.pr
        return responses[(method, path)]


class BugFlow(unittest.TestCase):
    def setUp(self):
        self.api = Github()
        self.conn = {"kind": "github", "config": {"repository": self.api.repo}}
        self.event = {
            "raw": {
                "context": {
                    "repository": self.api.repo,
                    "number": 4,
                    "is_pull_request": False,
                    "author": "reporter",
                },
                "url": "https://github.com/sample/project/issues/4#issuecomment-11",
                "body": "Broken.",
            }
        }
        self.t = dict(
            id="task1",
            worktree="/fixture",
            title="Fix script",
            body="Broken",
            changes=[{"path": "script", "content": "fixed", "mode": "120000"}],
            result="Fixed.",
            milestones={},
        )
        self.who = Mock(return_value="coder")

    def prepared_branch(self):
        with patch.object(
            b,
            "_git",
            side_effect=[
                b"git@github.com:sample/project.git\n",
                self.api.base.encode(),
                b"100755 blob old\tscript\0",
            ],
        ):
            return b.prepare(self.t, self.event, self.conn, self.api, self.who)

    def test_successful_lifecycle_and_reporter_notification(self):
        prepared = self.prepared_branch()
        # One approval pushes the branch and opens its pull request.
        self.assertEqual(prepared["operation"], "open pull request")
        self.assertEqual(prepared["destination"], self.api.repo)
        self.assertEqual(prepared["payload"]["files"][0]["mode"], "100755")
        self.assertEqual(prepared["payload"]["pr"]["head"], "memyselfai/fix-task1")
        self.assertTrue(prepared["payload"]["pr"]["body"].startswith("Fixes #4\n\nFixed."))
        self.assertIn("100755", prepared["draft"])
        self.assertTrue(all(row[0] == "GET" for row in self.api.calls))
        self.t.update(prepared)
        receipt, m = b.send(self.t, self.conn, self.api, self.who)
        self.t["milestones"].update(m)
        self.assertEqual(receipt, "https://github.com/sample/project/pull/9")
        self.assertEqual((m["revision"], m["pr"], m["branch"]), (self.api.rev, 9, "memyselfai/fix-task1"))
        self.assertEqual([row[1] for row in self.api.calls if row[0] == "POST"], ["git/trees", "git/commits", "git/refs", "pulls"])
        tree = next(row[2] for row in self.api.calls if row[1] == "git/trees")
        self.assertEqual(tree["tree"], [dict(path="script", type="blob", mode="100755", content="fixed")])
        self.assertIsNone(b.prepare(self.t, self.event, self.conn, self.api, self.who))
        url = b.verify_fix(self.t, self.conn, self.api)
        self.assertIn(url, b.reporter_message(self.event, url))
        self.assertTrue(b.reporter_message(self.event, url).startswith("@reporter "))
        slack = {"raw": {"context": {"channel": "C123", "author": "U123"}}}
        self.assertTrue(b.reporter_message(slack, url).startswith("<@U123> "))
        email = {"raw": {"context": {"recipient": "reporter@example.test"}}}
        self.assertIn(url, b.reporter_message(email, url))
        for key, value in [("body", "Fixes #49"), ("state", "closed"), ("mergeable", False)]:
            with (
                self.subTest(field=key),
                patch.dict(self.api.pr, {key: value}),
                self.assertRaises(c.Rejected),
            ):
                b.verify_fix(self.t, self.conn, self.api)
        for key, value in [
            ("sha", "unknown"),
            ("repo", {"full_name": "other/fork"}),
            ("ref", "unreviewed"),
        ]:
            with (
                self.subTest(field=key),
                patch.dict(self.api.pr["head"], {key: value}),
                self.assertRaises(c.Rejected),
            ):
                b.verify_fix(self.t, self.conn, self.api)
        with patch.dict(self.api.pr, mergeable=None):
            self.assertIsNone(b.verify_fix(self.t, self.conn, self.api))
        with patch.dict(self.api.issue, assignees=[{"login": "other"}]), self.assertRaises(c.Rejected):
            b.verify_fix(self.t, self.conn, self.api)

    def test_pull_request_lists_the_commands_the_app_ran(self):
        self.t["milestones"] = dict(branch="memyselfai/fix-task1", base="master", revision=self.api.rev)
        self.t["verification"] = [
            dict(command="python3 -m unittest\n  tests.test_x", exit_code=0, timed_out=False, platform="Linux x86_64"),
            dict(command="./scripts/build-app.sh", exit_code=None, timed_out=True, platform="Linux x86_64"),
        ]
        body = b.prepare(self.t, self.event, self.conn, self.api, self.who)["payload"]["body"]
        self.assertTrue(body.startswith("Fixes #4\n\nFixed.\n\n## Verification\n"))
        self.assertIn("- `python3 -m unittest tests.test_x` on Linux x86_64: exit 0", body)
        self.assertIn("- `./scripts/build-app.sh` on Linux x86_64: timed out", body)
        self.assertNotIn("Not verified yet", body)
        self.t["unverified"] = ["./scripts/build-app.sh on a Mac"]
        body = b.prepare(self.t, self.event, self.conn, self.api, self.who)["payload"]["body"]
        self.assertIn("Not verified yet:\n\n- ./scripts/build-app.sh on a Mac", body)
        del self.t["verification"]
        body = b.prepare(self.t, self.event, self.conn, self.api, self.who)["payload"]["body"]
        self.assertIn("The agent ran no commands while preparing this fix.", body)

    def test_mismatched_git_identity_ownership_or_base_rejects_writes(self):
        for origin, sha in [
            (b"https://github.com/other/project.git", self.api.base.encode()),
            (b"https://github.com/sample/project.git", b"unpublishedcommit"),
        ]:
            with patch.object(b, "_git", side_effect=[origin, sha]), self.assertRaises(c.Rejected):
                b.prepare(self.t, self.event, self.conn, self.api, self.who)
        self.t.update(self.prepared_branch())
        self.api.issue["assignees"] = [{"login": "other"}]
        with self.assertRaises(c.Rejected):
            b.send(self.t, self.conn, self.api, self.who)
        self.api.issue["assignees"] = []
        self.api.base = "advanced"
        with self.assertRaises(c.Rejected):
            b.send(self.t, self.conn, self.api, self.who)
        with self.assertRaises(c.Rejected):
            b.send(self.t, self.conn, self.api, lambda _: "other")
        self.assertTrue(all(row[0] == "GET" for row in self.api.calls))

    def test_retry_after_failed_pull_request_reuses_the_pushed_branch(self):
        self.t.update(self.prepared_branch())
        sha = hashlib.sha1(b"blob 5\x00fixed").hexdigest()
        self.api.refs = [{"ref": "refs/heads/memyselfai/fix-task1-other"}]
        api = self.api
        trees = {"git/commits/" + self.api.rev: dict(parents=[{"sha": self.api.base}], message=self.t["title"], tree={"sha": "after"}),
                 "git/trees/basetree": {"tree": []},
                 "git/trees/after": {"tree": [dict(path="script", mode="100755", type="blob", sha=sha)]}}

        def github(conn, method, path, data=None):
            return trees[path] if method == "GET" and path in trees else api(conn, method, path, data)

        def failing(conn, method, path, data=None):
            if path == "pulls":
                raise c.Rejected("Provider returned HTTP 422.")
            return github(conn, method, path, data)

        # A prefix match is a different branch, so the first attempt pushes; its pull request then fails.
        with self.assertRaises(c.Rejected):
            b.send(self.t, self.conn, failing, self.who)
        self.assertEqual([row[1] for row in api.calls if row[0] == "POST"], ["git/trees", "git/commits", "git/refs"])
        api.calls.clear()
        _, m = b.send(self.t, self.conn, github, self.who)
        self.assertEqual([row[1] for row in api.calls if row[0] == "POST"], ["pulls"])
        self.assertEqual((m["revision"], m["pr"]), (self.api.rev, 9))
        # A pushed branch whose tree differs from the reviewed one is never reused.
        trees["git/trees/after"] = {"tree": []}
        api.calls.clear()
        with self.assertRaises(c.Rejected):
            b.send(self.t, self.conn, github, self.who)
        self.assertTrue(all(row[0] == "GET" for row in api.calls))

    def test_pull_request_must_match_the_reviewed_branch_and_issue(self):
        self.t.update(self.prepared_branch())
        for key, value in [("head", "other"), ("base", "release"), ("body", "No issue link")]:
            with self.subTest(field=key), patch.dict(self.t["payload"]["pr"], {key: value}), self.assertRaises(c.Rejected):
                b.send(self.t, self.conn, self.api, self.who)
        self.assertTrue(all(row[0] == "GET" for row in self.api.calls))

    def test_reconcile_confirms_only_the_approved_tree(self):
        self.t.update(self.prepared_branch())
        sha = hashlib.sha1(b"blob 5\x00fixed").hexdigest()
        entries = [dict(path="script", mode="100755", type="blob", sha=sha)]

        def api(conn, method, path, data=None):
            self.assertEqual(method, "GET")
            return {
                "git/ref/heads/memyselfai/fix-task1": {"object": {"sha": "revision"}},
                "git/commits/revision": dict(
                    parents=[{"sha": self.api.base}], message=self.t["title"], tree={"sha": "after"}
                ),
                "git/commits/" + self.api.base: {"tree": {"sha": "before"}},
                "git/trees/before": {"tree": []},
                "git/trees/after": {"tree": entries},
            }[path]

        self.assertEqual(b.reconcile_branch(self.t, self.conn, api)["revision"], "revision")
        entries.append(dict(path="extra", mode="100644", type="blob", sha=sha))
        with self.assertRaises(c.Rejected):
            b.reconcile_branch(self.t, self.conn, api)

    def test_issue_from_comment_context_and_email_link(self):
        self.assertEqual(b.issue_number(self.event, self.conn), 4)
        raw = {"url": "", "body": "See https://github.com/sample/project/issues/17."}
        self.assertEqual(b.issue_number({"raw": raw}, self.conn), 17)
        pr = copy.deepcopy(self.event)
        pr["raw"]["context"]["is_pull_request"] = True
        pr["raw"]["url"] = "https://github.com/sample/project/pull/4#issuecomment-22"
        self.assertIsNone(b.issue_number(pr, self.conn))
