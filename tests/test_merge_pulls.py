"""Merging ready pull requests. See docs/specs/merge-ready-pull-requests.md."""

import tempfile
import unittest
from unittest.mock import patch

import connectors
import mergeflow
from engine import Engine, digest

HEAD = "a" * 40


class FakeGitHub:
    def __init__(self):
        self.repo = {"permissions": {"push": True}, "allow_merge_commit": False, "allow_squash_merge": True}
        self.pulls = {}
        self.reviews = {}
        self.merges = []

    def pull(self, number, **change):
        pr = dict(number=number, state="open", merged=False, draft=False, title=f"Fix {number}",
                  user={"login": "demo"}, head={"sha": HEAD}, base={"ref": "main"},
                  mergeable=True, mergeable_state="clean")
        pr.update(change)
        self.pulls[number] = pr

    def __call__(self, conn, method, suffix, data=None):
        if method == "GET" and suffix == "":
            return self.repo
        number = int(suffix.split("/")[1])
        if method == "GET" and suffix.endswith("/reviews"):
            return self.reviews.get(number, [])
        if method == "GET":
            return self.pulls[number]
        if method == "PUT" and suffix.endswith("/merge"):
            self.merges.append((conn["config"]["repository"], number, data))
            return {"merged": True, "sha": "b" * 40}
        raise AssertionError((method, suffix))


class MergeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.engine = Engine(folder.name, lambda: 10000)
        self.addCleanup(self.engine.close)
        self.engine.connect_github_account("demo", None)
        (self.account,) = self.engine.state()["connections"]
        self.gh = FakeGitHub()
        self.hits = []
        for target, value in (("connectors.github_request", self.gh),
                              ("connectors.github_identity", lambda conn: "demo")):
            p = patch(target, value)
            p.start()
            self.addCleanup(p.stop)

    def sync(self, *hits):
        self.hits = [dict(repo=repo, number=number) for repo, number in hits]
        with (
            patch("connectors.github_repositories", return_value=["demo/api"]),
            patch("connectors.github_own_open_issues", return_value=[]),
            patch("connectors.github_merge_candidates", return_value=self.hits),
        ):
            self.engine.sync(self.engine.db.get("connections", self.account["id"]))

    def merges(self):
        return [t for t in self.engine.db.rows("tasks") if t.get("special") == "merge"]

    def key(self, number):
        source = next(c for c in self.engine.db.rows("connections") if c.get("github_parent"))
        return digest("merge", source["id"], number)

    def test_own_clean_pull_request_becomes_one_reviewed_merge(self):
        self.gh.pull(7)
        self.sync(("demo/api", 7))
        self.sync(("demo/api", 7))
        (t,) = self.merges()
        self.assertEqual(t["status"], "review")
        self.assertEqual((t["account"], t["destination"]), ("demo", "https://github.com/demo/api/pull/7"))
        self.assertEqual(t["payload"]["sha"], HEAD)
        self.assertEqual(t["payload"]["merge_method"], "squash")
        self.assertIn("at commit aaaaaaa squashed", t["draft"])
        self.assertTrue(self.engine.settings()["dry"])
        self.assertFalse(self.engine.auto(t))
        with self.assertRaises(ValueError):
            self.engine.deliver(t["id"], t["version"], automatic=True)
        self.assertEqual(self.gh.merges, [])
        self.engine.approve(t["id"], t["version"])
        self.assertEqual(self.gh.merges, [("demo/api", 7, {"sha": HEAD, "merge_method": "squash"})])
        done = self.engine.db.get("tasks", t["id"])
        self.assertEqual(done["status"], "done")
        self.assertIn("merged as bbbbbbb", done["result"])
        self.sync(("demo/api", 7))
        self.assertEqual(len(self.gh.merges), 1)

    def test_outside_dry_mode_merges_unless_a_rule_asks_for_review(self):
        self.gh.pull(7)
        self.engine.action(dict(op="settings", dry=False))
        self.sync(("demo/api", 7))
        (t,) = self.merges()
        self.assertTrue(self.engine.auto(t))
        self.engine.action(dict(op="rule", project=t["project"], kind="merge", mode="review"))
        self.assertFalse(self.engine.auto(t))
        self.engine.action(dict(op="rule", project=t["project"], kind="merge", mode="auto"))
        self.engine.deliver(t["id"], t["version"], automatic=True)
        self.assertEqual(len(self.gh.merges), 1)

    def test_other_peoples_pull_requests_need_my_approval_at_the_head(self):
        self.gh.pull(8, user={"login": "alice"})
        self.gh.reviews[8] = [dict(user={"login": "demo"}, state="APPROVED", commit_id="old")]
        self.sync(("demo/api", 8))
        self.assertEqual(self.merges(), [])
        self.gh.reviews[8].append(dict(user={"login": "demo"}, state="APPROVED", commit_id=HEAD))
        self.sync(("demo/api", 8))
        self.assertEqual([t["status"] for t in self.merges()], ["review"])

    def test_unready_pull_requests_create_no_task(self):
        self.gh.pull(1, mergeable=False, mergeable_state="dirty")
        self.gh.pull(2, mergeable_state="blocked")
        self.gh.pull(3, draft=True)
        self.gh.pull(4, mergeable=None, mergeable_state="unknown")
        self.gh.pull(5)
        self.sync(("demo/api", 1), ("demo/api", 2), ("demo/api", 3), ("demo/api", 4), ("other/repo", 5))
        self.assertEqual(self.merges(), [])
        self.gh.repo["permissions"] = {"pull": True}
        self.sync(("demo/api", 5))
        self.assertEqual(self.merges(), [])

    def test_delivery_refuses_a_moved_head(self):
        self.gh.pull(7)
        self.sync(("demo/api", 7))
        (t,) = self.merges()
        self.gh.pulls[7]["head"] = {"sha": "c" * 40}
        with self.assertRaises(ValueError):
            self.engine.approve(t["id"], t["version"])
        self.assertEqual(self.gh.merges, [])
        self.assertEqual(self.engine.db.get("tasks", t["id"])["status"], "failed")
        # The next sync proposes the new head as a fresh version.
        self.sync(("demo/api", 7))
        fresh = self.engine.db.get("tasks", t["id"])
        self.assertEqual((fresh["status"], fresh["payload"]["sha"]), ("review", "c" * 40))
        self.assertGreater(fresh["version"], t["version"])

    def test_account_change_and_409_mean_nothing_merged(self):
        self.gh.pull(7)
        self.sync(("demo/api", 7))
        (t,) = self.merges()
        conn = self.engine.db.get("connections", t["github"])
        with patch("connectors.github_identity", lambda conn: "mallory"):
            with self.assertRaises(connectors.Rejected):
                mergeflow.merge(t, conn, self.gh, connectors.github_identity)

        def conflict(conn, method, suffix, data=None):
            if method == "PUT":
                raise RuntimeError("Provider returned HTTP 409.")
            return self.gh(conn, method, suffix, data)
        with self.assertRaises(connectors.Rejected):
            mergeflow.merge(t, conn, conflict, lambda conn: "demo")

    def test_merged_elsewhere_closes_and_new_commit_reopens(self):
        self.gh.pull(7)
        self.sync(("demo/api", 7))
        self.gh.pulls[7]["mergeable_state"] = "behind"
        self.sync(("demo/api", 7))
        (t,) = self.merges()
        self.assertEqual(t["status"], "closed")
        self.assertIn("behind", t["reason"])
        self.gh.pull(7, head={"sha": "d" * 40})
        self.sync(("demo/api", 7))
        (t,) = self.merges()
        self.assertEqual((t["status"], t["payload"]["sha"]), ("review", "d" * 40))
        self.gh.pulls[7].update(state="closed", merged=True)
        self.sync()  # no longer an open search hit
        (t,) = self.merges()
        self.assertEqual((t["status"], t["reason"]), ("closed", "Merged on GitHub"))

    def test_dismissed_stays_dismissed_and_retry_rechecks_without_an_agent(self):
        self.gh.pull(7)
        self.sync(("demo/api", 7))
        (t,) = self.merges()
        self.engine.action(dict(op="dismiss", id=t["id"]))
        self.sync(("demo/api", 7))
        self.assertEqual(self.merges()[0]["status"], "dismissed")
        self.gh.pull(9)
        self.sync(("demo/api", 9))
        key = self.key(9)
        self.gh.pulls[9]["head"] = {"sha": "e" * 40}
        t = self.engine.db.get("tasks", key)
        with self.assertRaises(ValueError):
            self.engine.approve(key, t["version"])
        self.engine.action(dict(op="retry", id=key))
        with patch.object(self.engine, "infer", side_effect=AssertionError("no agent")):
            self.engine.process(key)
        t = self.engine.db.get("tasks", key)
        self.assertEqual((t["status"], t["payload"]["sha"]), ("review", "e" * 40))


class CandidateSearchTests(unittest.TestCase):
    def test_search_keeps_pull_requests_once(self):
        pr = dict(number=3, pull_request={}, repository_url="https://api.github.com/repos/demo/api")
        issue = dict(number=4, repository_url="https://api.github.com/repos/demo/api")
        queries = []

        def api(path, token, params=None, body=None):
            queries.append(params["q"])
            return dict(total_count=2, items=[pr, issue]), {}
        with patch("connectors.github_credential", return_value="fixture"), patch("connectors._gh", api):
            found = connectors.github_merge_candidates(dict(identity="demo"))
        self.assertEqual(found, [dict(repo="demo/api", number=3)])
        self.assertEqual(queries, ["is:open is:pr draft:false author:demo", "is:open is:pr draft:false reviewed-by:demo"])


if __name__ == "__main__":
    unittest.main()
