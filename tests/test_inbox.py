"""The inbox contract: rows say what they need, offer numbered options, follow one order, snooze and undo.

See docs/specs/inbox-experience.md.
"""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import inbox
import worker
from engine import Engine, digest


class InboxTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.now = 1_800_000_000
        self.engine = Engine(self.directory.name, lambda: self.now)
        self.addCleanup(self.engine.close)
        self.db = self.engine.db
        self.engine.add_project("A", "")
        self.engine.add_project("B", "")
        self.conn = dict(id="sourceA", kind="slack", label="A", config={}, status="Connected")
        self.db.put("connections", self.conn)

    def draft(self, **extra):
        raw = dict(key="1", timestamp=self.now, title="Status requested", body="Status?", destination="channel/thread",
                   account="my account", authored=False, owned=False, context={})
        self.engine.ingest(self.conn, raw)
        key = digest(self.conn["id"], "1")
        return self.engine.new_task("Reply", "A", id=key, event=key, source="slack", account="my account",
                                    destination="channel/thread", status="review", draft="Ready", kind="status", **extra)

    def row(self, key):
        return next(t for t in self.engine.state()["tasks"] if t["id"] == key)

    def run_task(self, task, answer):
        with patch("engine.worker.run_agent", return_value=answer):
            self.engine.process(task["id"])
        return self.db.get("tasks", task["id"])

    # Line one and options

    def test_agent_ask_summary_and_options_reach_the_row(self):
        task = self.engine.new_task("Plan the week", "A")
        self.run_task(task, dict(outcome="done", kind="planning", text="Plan written", ask="Is Tuesday's focus block right?",
                                 summary="I blocked Tuesday morning.", options=[dict(label="Move it to Wednesday", detail="", recommended=True)]))
        row = self.row(task["id"])
        self.assertEqual(row["ask_line"], "Is Tuesday's focus block right?")
        self.assertEqual(row["summary"], "I blocked Tuesday morning.")
        self.assertEqual([o["id"] for o in row["options"]], ["seen", "local:0"])
        self.assertEqual([o["recommended"] for o in row["options"]], [True, False])
        self.assertTrue(row["needs_you"])

    def test_rows_without_an_agent_ask_get_a_line_one_under_110_characters(self):
        review = self.draft()
        self.assertEqual(inbox.ask(review), "Approve this reply to channel/thread?")
        failed = dict(status="failed", title="T", result="Claude Code failed to complete this request. Check sign-in.")
        self.assertEqual(inbox.ask(failed), "Failed: Claude Code failed to complete this request.")
        long = dict(status="question", title="T", question="Which " + "very " * 40 + "long thing?")
        self.assertLessEqual(len(inbox.ask(long)), 110)
        self.assertEqual(inbox.ask(dict(status="done", title="Write notes", unread=True)), "Done: Write notes")

    def test_review_row_offers_approve_as_recommended_only_with_a_full_proposal(self):
        review = self.draft()
        self.assertEqual([(o["id"], o["recommended"]) for o in inbox.options(review)], [("approve", True), ("close", False)])
        self.assertNotIn("approve", [o["id"] for o in inbox.options({**review, "destination": ""})])

    def test_picking_approve_sends_exactly_the_version_on_screen(self):
        task = self.draft()
        with patch("engine.connectors.send", return_value="receipt") as send:
            with self.assertRaisesRegex(ValueError, "changed"):
                self.engine.action(dict(op="pick", id=task["id"], version=task["version"] - 1, option="approve"))
            send.assert_not_called()
            self.engine.action(dict(op="pick", id=task["id"], version=task["version"], option="approve"))
            send.assert_called_once()
        self.assertEqual(self.db.get("tasks", task["id"])["status"], "done")

    def test_an_agent_cannot_offer_an_approval_or_an_unknown_option(self):
        task = self.engine.new_task("Plan", "A")
        task = self.run_task(task, dict(outcome="done", kind="planning", text="Done", options=[
            dict(label="Approve and send", detail="", recommended=True)]))
        options = inbox.options(task)
        self.assertEqual([o["kind"] for o in options], ["seen", "local"])
        with self.assertRaisesRegex(ValueError, "displayed options"):
            self.engine.action(dict(op="pick", id=task["id"], version=task["version"], option="approve"))

    def test_picking_an_agent_option_sends_the_task_back_with_that_instruction(self):
        task = self.engine.new_task("Plan", "A")
        task = self.run_task(task, dict(outcome="done", kind="planning", text="Done",
                                        options=[dict(label="Make it shorter", detail="Cut to one page.", recommended=True)]))
        self.engine.action(dict(op="pick", id=task["id"], version=task["version"], option="local:0"))
        task = self.db.get("tasks", task["id"])
        self.assertEqual((task["status"], task["unread"]), ("queued", False))
        self.assertEqual(task["feedback"][-1], {"text": "Make it shorter. Cut to one page."})

    def test_question_options_use_the_recommended_choice(self):
        task = self.engine.new_task("Release notes", "A", status="question", question="Which release?",
                                    answer_choices=[dict(label="May", detail="m"), dict(label="June", detail="j", recommended=True)])
        options = inbox.options(task)
        self.assertEqual([o["id"] for o in options], ["answer:0", "answer:1", "reply", "close"])
        self.assertEqual([o["recommended"] for o in options], [False, True, False, False])
        self.engine.action(dict(op="pick", id=task["id"], version=task["version"], option="answer:1"))
        self.assertEqual(self.db.get("tasks", task["id"])["feedback"][-1]["answer"], "June")

    def test_decision_agent_may_mark_one_recommended_choice(self):
        result = worker._validate("decision", dict(question="Which?", context="", choices=[
            dict(label="A", detail="a", recommended=True), dict(label="B", detail="b", recommended=True)]))
        self.assertEqual([c.get("recommended") for c in result["choices"]], [True, None])

    def test_agent_presentation_is_bounded(self):
        result = worker._validate("task", dict(outcome="done", text="x", kind="k", commitments=[], ask="word " * 60,
                                               options=[dict(label=f"Option {i}", detail="", recommended=True) for i in range(6)]))
        self.assertLessEqual(len(result["ask"]), 110)
        self.assertEqual(len(result["options"]), 4)
        self.assertEqual([o["recommended"] for o in result["options"]], [True, False, False, False])

    # Unread results

    def test_finished_work_waits_in_needs_you_until_marked_done(self):
        task = self.engine.new_task("Summarize", "A")
        task = self.run_task(task, dict(outcome="done", kind="summary", text="Summary"))
        self.assertTrue(inbox.needs_you(task))
        self.engine.action(dict(op="seen", id=task["id"]))
        self.assertFalse(inbox.needs_you(self.db.get("tasks", task["id"])))

    def test_older_finished_tasks_do_not_flood_the_inbox(self):
        old = self.engine.new_task("Old", "A", status="done")
        self.assertFalse(inbox.needs_you(old))

    def test_a_reply_to_a_finished_task_resumes_it(self):
        task = self.engine.new_task("Summarize", "A")
        self.run_task(task, dict(outcome="done", kind="summary", text="Summary"))
        self.engine.action(dict(op="feedback", id=task["id"], text="Add the dates"))
        self.assertEqual(self.db.get("tasks", task["id"])["status"], "queued")
        self.engine.action(dict(op="close_task", id=task["id"]))
        with self.assertRaisesRegex(ValueError, "closed"):
            self.engine.action(dict(op="feedback", id=task["id"], text="More"))

    # One order

    def test_project_order_beats_task_tags_and_urgent_beats_both(self):
        low_a = self.engine.new_task("A low", "A", priority="low")
        high_b = self.engine.new_task("B high", "B", priority="high")
        self.engine.action(dict(op="rank_projects", names=["A", "B"]))
        ranks = inbox.project_ranks(self.db.rows("projects"))
        tasks = [self.db.get("tasks", t["id"]) for t in (high_b, low_a)]
        order = [t["title"] for t in sorted(tasks, key=lambda t: inbox.importance(t, ranks, self.now))]
        self.assertEqual(order, ["A low", "B high"])
        self.engine.action(dict(op="set_priority", id=high_b["id"], priority="urgent"))
        tasks = [self.db.get("tasks", t["id"]) for t in (high_b, low_a)]
        order = [t["title"] for t in sorted(tasks, key=lambda t: inbox.importance(t, ranks, self.now))]
        self.assertEqual(order, ["B high", "A low"])

    def test_an_answered_task_wins_a_tie_against_new_work(self):
        new = self.engine.new_task("New", "A", created=self.now - 100)
        answered = self.engine.new_task("Answered", "A", feedback=[{"text": "go"}], created=self.now)
        ranks = inbox.project_ranks(self.db.rows("projects"))
        self.assertLess(inbox.importance(answered, ranks, self.now), inbox.importance(new, ranks, self.now))

    def test_queue_starts_the_most_important_task_when_slots_are_short(self):
        self.engine.action(dict(op="settings", slots=1))
        self.engine.action(dict(op="rank_projects", names=["B", "A"]))
        self.engine.new_task("First filed", "A")
        second = self.engine.new_task("Filed later in the top project", "B")
        started = []
        with patch.object(self.engine.pool, "submit", side_effect=lambda fn, *arg: (fn == self.engine.process and started.append(arg[0])) or _Done()):
            self.engine.tick()
        self.assertEqual(started[:1], [second["id"]])

    def test_agents_cannot_set_priority(self):
        self.assertNotIn("priority", worker._SCHEMAS["task"]["properties"])
        with self.assertRaisesRegex(ValueError, "Urgent"):
            self.engine.action(dict(op="set_priority", id=self.engine.new_task("T", "A")["id"], priority="critical"))

    def test_child_project_takes_its_parent_place(self):
        self.engine.add_project("A child", "", "A")
        self.engine.action(dict(op="rank_projects", names=["B", "A"]))
        ranks = inbox.project_ranks(self.db.rows("projects"))
        self.assertEqual(ranks["A child"], 1)
        with self.assertRaisesRegex(ValueError, "existing"):
            self.engine.action(dict(op="rank_projects", names=["Missing"]))

    def test_deadline_within_a_day_or_uncertain_delivery_is_urgent(self):
        self.assertTrue(inbox.urgent(dict(status="review", commitments=[dict(due=self.now + 3600)]), self.now))
        self.assertFalse(inbox.urgent(dict(status="review", commitments=[dict(due=self.now + 3 * 86400)]), self.now))
        self.assertTrue(inbox.urgent(dict(status="uncertain"), self.now))

    # Later and undo

    def test_snooze_hides_until_the_agent_needs_the_user_again(self):
        task = self.engine.new_task("Plan", "A")
        self.engine.action(dict(op="snooze", id=task["id"], until=self.now + 3600))
        self.assertEqual(self.db.get("tasks", task["id"])["snoozed_until"], self.now + 3600)
        with self.assertRaisesRegex(ValueError, "within the next year"):
            self.engine.action(dict(op="snooze", id=task["id"], until=self.now - 1))
        task = self.run_task(self.db.get("tasks", task["id"]), dict(outcome="done", kind="k", text="x"))
        self.assertNotIn("snoozed_until", task)

    def test_undo_restores_a_closed_question_with_its_choices(self):
        task = self.engine.new_task("Release notes", "A", status="question", question="Which release?",
                                    answer_choices=[dict(label="May", detail="m")])
        self.engine.action(dict(op="close_task", id=task["id"]))
        self.assertEqual(self.db.get("tasks", task["id"])["status"], "closed")
        self.engine.action(dict(op="undo", id=task["id"]))
        task = self.db.get("tasks", task["id"])
        self.assertEqual((task["status"], task["question"], task["answer_choices"][0]["label"]),
                         ("question", "Which release?", "May"))
        with self.assertRaisesRegex(ValueError, "Nothing to undo"):
            self.engine.action(dict(op="undo", id=task["id"]))

    def test_undo_is_refused_once_the_task_changed(self):
        task = self.engine.new_task("Plan", "A")
        self.engine.action(dict(op="set_priority", id=task["id"], priority="high"))
        self.engine.action(dict(op="feedback", id=task["id"], text="More detail"))
        with self.assertRaisesRegex(ValueError, "Nothing to undo"):
            self.engine.action(dict(op="undo", id=task["id"]))

    def test_undo_never_reverses_a_send(self):
        task = self.draft()
        with patch("engine.connectors.send", return_value="receipt"):
            self.engine.action(dict(op="approve", id=task["id"], version=task["version"]))
        with self.assertRaisesRegex(ValueError, "Nothing to undo"):
            self.engine.action(dict(op="undo", id=task["id"]))

    # Compose

    def test_pasted_list_becomes_one_task_per_item(self):
        result = self.engine.action(dict(op="compose", text="- Book flights\n- Renew passport\n3. Email Sam", project="B"))
        self.assertEqual(result, {"created": 3})
        self.assertEqual(sorted(t["title"] for t in self.db.rows("tasks")), ["Book flights", "Email Sam", "Renew passport"])
        self.assertEqual({t["project"] for t in self.db.rows("tasks")}, {"B"})

    def test_plain_text_is_one_task_with_its_first_line_as_title(self):
        self.assertEqual(inbox.split_compose("Write the plan\nInclude dates."), [("Write the plan", "Include dates.")])
        with self.assertRaises(ValueError):
            inbox.split_compose("  \n ")

    # Failures

    def test_a_failed_run_retries_on_its_own_three_times_then_needs_you(self):
        task = self.engine.new_task("Plan", "A")
        for delay in inbox.RETRY_DELAYS:
            with patch("engine.worker.run_agent", side_effect=worker.WorkerError("broken")):
                self.engine.process(task["id"])
            row = self.db.get("tasks", task["id"])
            self.assertEqual((row["status"], row["due"]), ("scheduled", self.now + delay))
            self.assertFalse(inbox.needs_you(row))
            self.now += delay
        with patch("engine.worker.run_agent", side_effect=worker.WorkerError("broken")):
            self.engine.process(task["id"])
        row = self.db.get("tasks", task["id"])
        self.assertEqual(row["status"], "failed")
        self.assertIn("three automatic retries", row["reason"])

    # Notifications

    def test_a_row_entering_needs_you_notifies_once_with_line_one_only(self):
        self.engine.new_task("Existing", "A", status="failed", result="Old failure.")
        posted = []
        with patch.object(self.engine, "post_notification", side_effect=posted.append):
            self.engine.notify_new_rows(self.db.rows("tasks"), self.now)
            self.assertEqual(posted, [])  # what needed the user before is not announced again
            self.engine.new_task("Send notes", "A", status="question", question="Which notes?")
            self.engine.notify_new_rows(self.db.rows("tasks"), self.now)
            self.engine.notify_new_rows(self.db.rows("tasks"), self.now)
            self.assertEqual(posted, ["Which notes?"])
            self.engine.ui_focused = True
            self.engine.new_task("Another", "A", status="question", question="Which day?")
            self.engine.notify_new_rows(self.db.rows("tasks"), self.now)
            self.assertEqual(posted, ["Which notes?"])

    def test_notifications_can_be_turned_off(self):
        self.engine.action(dict(op="settings", notifications=False))
        posted = []
        with patch.object(self.engine, "post_notification", side_effect=posted.append):
            self.engine.notify_new_rows([], self.now)
            self.engine.new_task("Send notes", "A", status="question", question="Which notes?")
            self.engine.notify_new_rows(self.db.rows("tasks"), self.now)
        self.assertEqual(posted, [])

    # Code changes beside the card

    def test_task_diff_shows_worktree_changes_and_new_files(self):
        repo = Path(self.directory.name) / "repo"
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        (repo / "a.txt").write_text("one\n")
        git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
        subprocess.run([*git, "add", "a.txt"], check=True)
        subprocess.run([*git, "commit", "-qm", "base"], check=True)
        (repo / "a.txt").write_text("two\n")
        (repo / "b.txt").write_text("new\n")
        task = self.engine.new_task("Fix", "A", worktree=str(repo))
        diff = self.engine.action(dict(op="task_diff", id=task["id"]))["diff"]
        self.assertIn("-one", diff)
        self.assertIn("+two", diff)
        self.assertIn("New file b.txt\n+new", diff)
        with self.assertRaisesRegex(ValueError, "no worktree"):
            self.engine.action(dict(op="task_diff", id=self.engine.new_task("Plain", "A")["id"]))


class _Done:
    def done(self):
        return False


if __name__ == "__main__":
    unittest.main()
