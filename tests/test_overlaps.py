"""Overlapping and dependent tasks. See docs/specs/task-workflow.md#overlapping-and-dependent-tasks."""

import tempfile
import unittest
from unittest.mock import patch

from engine import Engine


class OverlapTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.now = 1_800_000_000
        self.engine = Engine(directory.name, lambda: self.now)
        self.addCleanup(self.engine.close)
        self.db = self.engine.db
        self.engine.add_project("A", "")
        self.engine.suggestions.next_scan = self.now + 3600

    def event(self, key, age, thread="1.0", state="handled", **raw):
        context = dict(thread=thread, channel="C1")
        self.db.put("events", dict(id=key, connection="chat", project="A", state=state, raw={**dict(
            key=key, timestamp=self.now - age, title="Message", body="", destination="C1 / thread " + thread,
            account="me", authored=False, owned=False, context=context), **raw}))
        return key

    def github(self, key, age, number=7):
        return self.event(key, age, destination=f"org/repo#{number}", context=dict(
            repository="org/repo", number=number, state="open", is_pull_request=False))

    def task(self, event, title, kind="reply", **fields):
        return self.engine.new_task(title, "A", id=event, event=event, kind=kind, **fields)

    def change(self, t, **fields):
        row = self.db.get("tasks", t["id"])
        row.update(fields)
        self.engine.save(row, "")

    def row(self, t):
        return self.db.get("tasks", t["id"])

    def settle(self):
        return self.engine.settle_overlaps(self.db.rows("tasks"), self.db.rows("events"), self.now)

    def started(self):
        """The tasks that one scheduler pass starts."""
        self.engine.jobs.clear()
        with patch.object(self.engine, "process"), patch.object(self.engine, "discover"):
            self.engine.tick()
        jobs = {key.removeprefix("task:") for key in self.engine.jobs if key.startswith("task:")}
        self.engine.jobs.clear()
        return jobs

    def context(self, t):
        found = {}
        self.engine.add_related_tasks(self.row(t), found)
        return found

    def test_newer_reply_replaces_an_idle_older_one_and_gets_its_work(self):
        old = self.task(self.event("e1", 60), "Reply to the first question", status="review", draft="Friday.",
                        account="me", destination="C1", feedback=[dict(question="Tone?", answer="Short")])
        new = self.task(self.event("e2", 0), "Reply to the second question")
        self.assertEqual(self.started(), {new["id"]})
        row = self.row(old)
        self.assertEqual((row["status"], row["draft"], row["superseded_by"]), ("closed", "", new["id"]))
        self.assertEqual(row["reason"], "Replaced by a newer task: Reply to the second question")
        with self.assertRaises(ValueError):
            self.engine.approve(old["id"], old["version"])
        replaced, = self.context(new)["replaced_tasks"]
        self.assertEqual((replaced["title"], replaced["draft"], replaced["answers"]),
                         ("Reply to the first question", "Friday.", [dict(question="Tone?", answer="Short")]))
        reviewed = self.engine.review_context(dict(self.row(new), review_outcome="review"))
        self.assertEqual(reviewed["replaced_tasks"], [replaced])  # or the reviewer calls the first answer unrequested

    def test_a_chain_of_replacements_reaches_the_newest_task(self):
        first = self.task(self.event("e1", 60), "First", status="review", draft="One")
        self.task(self.event("e2", 30), "Second", status="review", draft="Two")
        self.settle()
        third = self.task(self.event("e3", 0), "Third")
        self.settle()
        self.assertEqual({x["draft"] for x in self.context(third)["replaced_tasks"]}, {"One", "Two"})
        self.assertEqual(self.row(first)["status"], "closed")

    def test_the_older_message_loses_even_when_its_task_is_made_later(self):
        new = self.task(self.event("e2", 0), "Newest")
        old = self.task(self.event("e1", 60), "Older")
        self.settle()
        self.assertEqual((self.row(old)["status"], self.row(new)["status"]), ("closed", "queued"))

    def test_newer_task_waits_while_the_older_one_is_in_progress(self):
        old = self.task(self.event("e1", 60), "First", status="working")
        new = self.task(self.event("e2", 0), "Second")
        self.assertEqual(self.started(), set())
        self.assertEqual((self.row(new)["status"], self.row(new)["reason"]),
                         ("queued", "Waiting for First to finish first"))
        version = self.row(new)["version"]
        self.started()
        self.assertEqual(self.row(new)["version"], version, "An unchanged wait is saved only once")
        self.change(old, status="review", draft="Draft")
        self.assertEqual(self.started(), {new["id"]})
        self.assertEqual(self.row(old)["status"], "closed")

    def test_an_approved_version_is_left_to_go_out(self):
        old = self.task(self.event("e1", 60), "First", status="review", draft="x")
        self.db.put("tasks", {**self.row(old), "approved_version": old["version"]})
        new = self.task(self.event("e2", 0), "Second")
        self.assertIn(new["id"], self.settle())
        self.assertEqual(self.row(old)["status"], "review")

    def test_code_work_and_the_task_of_a_github_item_are_never_replaced(self):
        item = self.task(self.github("i1", 60), "Fix #7", kind="reply")
        event = self.db.get("events", "i1")
        event["raw"]["key"] = "issue:org/repo:7"
        self.db.put("events", event)
        fix = self.task(self.github("c1", 40), "Fix the crash in #7", kind="bug")
        comment = self.task(self.github("c2", 0), "Say when #7 ships")
        # They take turns instead: one agent at a time on the item.
        self.assertEqual(self.started(), {item["id"]})
        self.assertEqual([self.row(t)["status"] for t in (item, fix, comment)], ["queued"] * 3)

    def test_published_or_prepared_edits_are_finished_first(self):
        fix = self.task(self.github("c1", 60), "Fix #7", kind="bug", status="scheduled", due=self.now + 45)
        self.change(fix, milestones=dict(pr=9))
        comment = self.task(self.github("c2", 0), "Answer on #7")
        self.assertEqual(self.started(), set())
        self.assertEqual(self.row(comment)["reason"], "Waiting for Fix #7 to finish first")
        # Two tasks with started work never wait for each other.
        self.change(comment, milestones=dict(pr=10))
        self.change(fix, status="queued", due=0)
        self.assertEqual(len(self.started()), 1)

    def test_other_threads_promises_and_steps_never_overlap(self):
        self.task(self.event("e1", 60), "One thread")
        self.task(self.event("e2", 0, thread="2.0"), "Other thread")
        promise = self.task(self.event("e3", 90), "Send the figures", kind="commitment")
        parent = self.task(self.event("e4", 0, thread="3.0"), "Parent")
        for title in ("Step one", "Step two"):
            self.engine.new_task(title, "A", parent=parent["id"], depth=1, event="e4")
        self.engine.new_task("Local", "A")
        self.engine.new_task("Local", "A")
        self.assertEqual(self.settle(), {})
        self.assertEqual(self.row(promise)["status"], "queued")

    def test_email_replies_belong_to_the_first_message(self):
        first = self.task(self.event("m1", 60, context=dict(subject="Invoice", thread="", message_id="<root@x>")), "Old")
        self.task(self.event("m2", 0, context=dict(subject="Re: Invoice", thread="<root@x>", message_id="<b@x>")), "New")
        self.settle()
        self.assertEqual(self.row(first)["status"], "closed")

    def test_a_ticket_in_the_backlog_replaces_nothing(self):
        old = self.task(self.event("e1", 60), "First")
        self.task(self.event("e2", 0), "Not inspected", status="backlog")
        self.assertEqual(self.settle(), {})
        self.assertEqual(self.row(old)["status"], "queued")

    def test_a_task_waits_a_short_time_for_an_unread_message(self):
        old = self.task(self.event("e1", 60), "First", reason="A question for you")
        self.event("e2", 0, state="new")
        self.assertEqual(self.started(), set())
        self.assertEqual(self.row(old)["reason"], "Waiting for new activity on this thread to be read")
        self.now += 600
        self.assertEqual(self.started(), {old["id"]})
        self.assertEqual(self.engine.claim_task(old["id"])["reason"], "A question for you")

    def test_after_waits_for_the_result_of_another_task(self):
        fix = self.engine.new_task("Fix the bug", "A", status="working")
        reply = self.engine.new_task("Tell the reporter", "A", after=[fix["id"]])
        self.assertEqual(self.started(), set())
        self.assertEqual(self.row(reply)["reason"], "Waiting for Fix the bug to finish first")
        self.change(fix, status="failed")
        self.assertEqual(self.started(), set())
        self.change(fix, status="done", result="Fixed in #12")
        self.assertEqual(self.started(), {reply["id"]})
        self.assertEqual(self.context(reply)["prerequisites"],
                         [dict(title="Fix the bug", status="done", result="Fixed in #12")])

    def test_replaces_closes_the_named_task_and_its_open_steps(self):
        old = self.engine.new_task("Build the Contest tab", "A", status="question", question="Which layout?")
        step = self.engine.new_task("Contest API", "A", parent=old["id"], depth=1)
        new = self.engine.new_task("Build the leaderboard", "A", replaces=[old["id"]])
        self.settle()
        self.assertEqual((self.row(old)["status"], self.row(old)["question"]), ("closed", ""))
        self.assertEqual(self.row(step)["status"], "closed")
        self.assertEqual(self.row(new)["status"], "queued")


if __name__ == "__main__":
    unittest.main()
