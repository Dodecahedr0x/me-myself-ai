"""Trust granted on an approval card, and what it must never release. See docs/specs/simpler-workspace.md."""

import tempfile
import unittest
from unittest.mock import patch

from engine import Engine, digest


class TrustTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.now = 1_800_000_000
        self.engine = Engine(self.directory.name, lambda: self.now)
        self.addCleanup(self.engine.close)
        self.db = self.engine.db
        self.engine.action(dict(op="settings", agent_review=False))
        for name in "AB":
            self.engine.add_project(name, "")
        self.conn = dict(id="chat", kind="slack", label="Chat", config={}, status="Connected")
        self.db.put("connections", self.conn)
        patcher = patch("engine.connectors.send", return_value="receipt")
        self.send = patcher.start()
        self.addCleanup(patcher.stop)

    def draft(self, name, project="A", **extra):
        raw = dict(key=name, timestamp=self.now, title=name, body="Status?", destination="thread/" + name,
                   account="me", authored=False, owned=False, context={})
        self.engine.ingest(self.conn, raw)
        key = digest(self.conn["id"], name)
        return self.engine.new_task(name, project, **{**dict(
            id=key, event=key, source="slack", account="me", destination="thread/" + name, status="review",
            draft="Answer to " + name, kind="status"), **extra})

    def live(self):
        self.engine.action(dict(op="settings", dry=False))

    def trust(self, t, **extra):
        return self.engine.action(dict(op="trust", id=t["id"], version=t["version"], **extra))

    def current(self, t):
        return self.db.get("tasks", t["id"])

    def offers(self, t):
        return "trust" in [o["id"] for o in next(x for x in self.engine.state()["tasks"] if x["id"] == t["id"])["options"]]

    def test_grant_sends_this_version_and_covers_only_later_ones_like_it(self):
        self.live()
        first, waiting = self.draft("first"), self.draft("waiting")
        self.assertTrue(self.offers(first))
        self.trust(first)
        self.assertEqual(self.current(first)["status"], "done")
        self.send.assert_called_once()
        rule = self.db.get("rules", digest("A", "status"))
        self.assertEqual((rule["mode"], rule["operations"]), ("review", ["reply"]))
        self.assertTrue(self.engine.auto(self.draft("later")))
        self.assertFalse(self.engine.auto(self.draft("elsewhere", project="B")))
        self.assertFalse(self.engine.auto(self.draft("branch", operation="publish branch")))
        self.assertFalse(self.engine.auto(self.draft("promise", commitments=[dict(title="Figures", due=self.now)])))
        self.assertFalse(self.engine.auto(self.draft("other kind", kind="reply")))
        # What was already waiting stays, however its version moves, and can still be approved by hand.
        self.assertFalse(self.engine.auto(self.current(waiting)))
        self.engine.action(dict(op="snooze", id=waiting["id"], until=self.now + 60))
        self.assertFalse(self.engine.auto(self.current(waiting)))
        self.engine.autosend((waiting["id"], self.current(waiting)["version"]))
        self.send.assert_called_once()
        self.engine.action(dict(op="approve", id=waiting["id"], version=self.current(waiting)["version"]))
        self.assertEqual(self.send.call_count, 2)

    def test_a_proposal_in_agent_review_at_the_time_still_asks(self):
        self.live()
        checking = self.draft("checking", status="reviewing", review_outcome="review")
        self.trust(self.draft("first"))
        with self.db.atomic():
            self.engine.apply_review(self.current(checking), dict(verdict="pass", summary="Good", changes=[]))
        self.assertEqual(self.current(checking)["status"], "review")
        self.assertFalse(self.engine.auto(self.current(checking)))

    def test_dry_mode_needs_a_confirmation_and_ending_it_releases_nothing_else(self):
        self.engine.action(dict(op="rule", project="B", kind="status", mode="auto"))
        first, old_rule = self.draft("first"), self.draft("old rule", project="B")
        with self.assertRaisesRegex(ValueError, "Dry mode"):
            self.trust(first)
        self.assertTrue(self.engine.settings()["dry"])
        self.assertIsNone(self.db.get("rules", digest("A", "status")))
        self.send.assert_not_called()
        self.trust(first, end_dry=True)
        self.send.assert_called_once()
        self.assertFalse(self.engine.settings()["dry"])
        self.assertFalse(self.engine.auto(self.current(old_rule)))
        self.assertTrue(self.engine.auto(self.draft("new under the old rule", project="B")))
        self.assertEqual(self.engine.rule("A", "merge"), "review")
        self.assertFalse(self.engine.auto(self.draft("issue", kind="task", operation="create issue", issue_action=True)))
        self.engine.action(dict(op="settings", auto_repository=True))
        self.assertEqual(self.engine.rule("A", "merge"), "auto")
        later = self.draft("later")
        self.assertTrue(self.engine.auto(later))
        self.engine.action(dict(op="settings", dry=True))
        self.assertFalse(self.engine.auto(later))

    def test_refused_grants_change_nothing(self):
        self.live()
        self.engine.action(dict(op="rule", project="A", kind="legal", mode="user"))
        stale = self.draft("stale")
        refused = [
            self.draft("promise", commitments=[dict(title="Figures", due=self.now)]),
            self.draft("sample", sample=True),
            self.draft("mine", kind="legal"),
            self.draft("incomplete", account=""),
        ]
        unreviewed = self.draft("unreviewed")
        unreviewed["unreviewed_version"] = unreviewed["version"]
        self.db.put("tasks", unreviewed)
        for t in [*refused, unreviewed]:
            with self.subTest(t["title"]):
                self.assertFalse(self.offers(t))
                with self.assertRaisesRegex(ValueError, "can't be trusted"):
                    self.trust(t)
        with self.assertRaisesRegex(ValueError, "changed"):
            self.engine.action(dict(op="trust", id=stale["id"], version=stale["version"] - 1))
        self.send.assert_not_called()
        self.assertEqual([r for r in self.db.rows("rules") if r.get("operations")], [])

    def test_an_unreviewed_proposal_put_off_until_later_still_asks(self):
        self.live()
        t = self.draft("unreviewed")
        t["unreviewed_version"] = t["version"]
        self.db.put("tasks", t)
        self.engine.action(dict(op="rule", project="A", kind="status", mode="auto"))
        self.engine.action(dict(op="snooze", id=t["id"], until=self.now + 60))
        self.assertFalse(self.engine.auto(self.current(t)))

    def test_ending_dry_mode_waits_for_an_older_paired_instance(self):
        old = dict(id="p", name="Server", trusted=True, info=dict(capacity={}))
        with patch.object(self.engine.instances, "peers", return_value=[old]):
            with self.assertRaisesRegex(ValueError, "Server"):
                self.trust(self.draft("first"), end_dry=True)
        self.assertTrue(self.engine.settings()["dry"])
        self.send.assert_not_called()

    def test_a_grant_is_not_offered_twice_and_can_be_taken_back(self):
        self.live()
        waiting = self.draft("waiting")
        self.trust(self.draft("first"))
        self.assertFalse(self.offers(self.current(waiting)))
        self.engine.action(dict(op="rule", project="A", kind="status", mode="review"))
        self.assertFalse(self.engine.auto(self.draft("later")))
        self.assertTrue(self.offers(self.current(waiting)))

    def test_a_handoff_candidate_grants_only_the_actions_it_delivered(self):
        self.live()
        for i in range(5):
            self.engine.new_task(f"Sent {i}", "A", kind="status", receipts=[dict(operation="reply")], status="done")
        waiting = self.draft("waiting")
        self.engine.action(dict(op="trust", project="A", kind="status"))
        self.assertEqual(self.db.get("rules", digest("A", "status"))["operations"], ["reply"])
        self.assertEqual(self.engine.context.handoffs(), [])
        self.assertFalse(self.engine.auto(self.current(waiting)))
        self.send.assert_not_called()
        with self.assertRaisesRegex(ValueError, "no longer"):
            self.engine.action(dict(op="trust", project="B", kind="status"))

    def test_first_gmail_read_widens_only_until_it_finds_something(self):
        conn = dict(id="g", kind="email", label="Mail", identity="me", config={}, status="Connected", revision="1",
                    google_services=["Gmail"])
        self.db.put("connections", conn)
        reads = []

        def poll(_, start, end):
            reads.append(round((end - start) / 3600))
            mine = dict(key="mine", timestamp=end - 60, title="Mine", body="x", destination="d", account="me",
                        authored=True, owned=False, context={})
            theirs = {**mine, "key": "theirs", "timestamp": end - 20 * 3600, "authored": False, "title": "Theirs"}
            return [mine] + ([theirs] if end - start >= 86400 else [])

        with patch("engine.connectors.poll", side_effect=poll):
            self.engine.sync_google(conn, None)
            self.assertEqual(reads, [3, 24])
            self.assertEqual([t["title"] for t in self.db.rows("tasks")], ["Theirs"])
            self.now += 600
            self.engine.sync_google(self.db.get("connections", "g"), None)
        self.assertEqual(len(reads), 3)


if __name__ == "__main__":
    unittest.main()
