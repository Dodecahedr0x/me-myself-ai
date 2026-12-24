"""Backlog inspection, priorities and agent review. See docs/specs/ticket-board.md."""

import concurrent.futures
import tempfile
import unittest
from unittest.mock import patch

import app_mcp
import worker
from engine import Engine, digest

PASS = dict(verdict="pass", summary="Answers the question.", changes=[])
CHANGES = dict(verdict="changes", summary="The date is missing.", changes=["State the release date."])


class Board(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.now = 1_800_000_000
        self.engine = Engine(directory.name, lambda: self.now)
        self.addCleanup(self.engine.close)
        self.db = self.engine.db
        self.engine.add_project("A", "")
        self.chat = dict(id="chat", kind="slack", label="team", config={}, status="Connected", next=self.now * 2)
        self.db.put("connections", self.chat)
        self.calls = []

    def agents(self, **answers):
        """Stand in for the CLI: one answer per role, or a list used in order."""
        def run(role, payload, *_, **__):
            self.calls.append((role, payload))
            answer = answers[role]
            answer = answer.pop(0) if isinstance(answer, list) else answer
            if isinstance(answer, Exception):
                raise answer
            return dict(answer)
        return patch("engine.worker.run_agent", side_effect=run)

    def ingest(self, key="1", body="When is the release?", **extra):
        raw = dict(key=key, timestamp=self.now, title="Release?", body=body, destination="C1/1." + key,
                   account="me", authored=False, owned=False, context={}, url="https://chat.example/1")
        self.engine.ingest(self.chat, {**raw, **extra})
        return digest("chat", key)

    def found(self, **extra):
        return dict(relevant=True, owned=False, title="Give the release date", reason="Direct question",
                    kind="reply", commitments=[], **extra)

    def task(self, key):
        return self.db.get("tasks", key)

    def draft(self, text="It ships Friday."):
        return dict(outcome="draft", text=text, kind="reply", commitments=[], complete_after_send=True)

    def todo(self, key="1"):
        """A promoted ticket, ready for a task agent."""
        ident = self.ingest(key)
        with self.agents(discovery=self.found()):
            self.engine.discover(ident)
        return ident

    def step(self, key):
        """Run whichever agent the ticket waits for."""
        (self.engine.process if self.task(key)["status"] == "queued" else self.engine.check_work)(key)
        return self.task(key)


class BacklogTests(Board):
    def test_an_item_becomes_a_backlog_ticket_before_any_agent_runs(self):
        with self.agents():
            key = self.ingest()
            self.ingest()
            mine = self.ingest("2", authored=True)
        self.assertEqual([t["id"] for t in self.db.rows("tasks")], [key])
        t = self.task(key)
        self.assertEqual((t["status"], t["title"], t["account"], t["event"]), ("backlog", "Release?", "me", key))
        self.assertIsNone(self.task(mine))
        self.assertEqual(self.calls, [])

    def test_inspector_promotes_the_same_ticket_with_a_priority(self):
        key = self.ingest()
        with self.agents(discovery=self.found(priority="urgent", project="A")):
            self.engine.discover(key)
        (t,) = self.db.rows("tasks")
        self.assertEqual((t["id"], t["status"], t["priority"], t["title"], t["project"], t["surfaced_reason"]),
                         (key, "queued", "urgent", "Give the release date", "A", "Direct question"))

    def test_declined_ticket_keeps_its_reason_and_returns_on_new_activity(self):
        key = self.ingest()
        no = dict(self.found(), relevant=False, reason="A newsletter")
        with self.agents(discovery=[no, no, self.found()]):
            self.engine.discover(key)
            t = self.task(key)
            self.assertEqual((t["status"], t["declined"], t["reason"]), ("skipped", True, "A newsletter"))
            self.now += 5 * 3600  # the regular second look finds nothing new
            self.engine.discover(key)
            self.assertEqual(self.task(key)["version"], t["version"])
            self.ingest(body="Really, when is the release?")
            self.assertEqual(self.task(key)["status"], "backlog")
            self.engine.discover(key)
        self.assertEqual((self.task(key)["status"], self.task(key)["declined"]), ("queued", False))

    def test_failed_inspection_leaves_the_ticket_in_the_backlog(self):
        key = self.ingest()
        with self.agents(discovery=worker.WorkerError("Sign in")):
            self.engine.discover(key)
        self.assertEqual(self.task(key)["status"], "backlog")
        self.assertEqual(self.db.get("events", key)["next"], self.now + 300)

    def test_you_can_promote_or_dismiss_without_the_inspector(self):
        first, second = self.ingest("1"), self.ingest("2")
        self.engine.action(dict(op="promote", id=first))
        self.engine.action(dict(op="dismiss", id=second))
        with self.agents(discovery=self.found()):
            self.engine.discover(first)
            self.engine.discover(second)
        self.assertEqual([self.task(k)["status"] for k in (first, second)], ["queued", "dismissed"])
        self.assertEqual(self.task(first)["title"], "Release?")
        with self.assertRaises(ValueError):
            self.engine.action(dict(op="promote", id=first))

    def test_ignored_backlog_ticket_returns_to_the_backlog(self):
        key = self.ingest()
        t = self.task(key)
        t["project"] = "A"
        self.db.put("tasks", t)
        self.engine.action(dict(op="set_exclusion", scope="project", value="A", ignored=True))
        self.assertEqual(self.task(key)["status"], "paused")
        self.engine.action(dict(op="set_exclusion", scope="project", value="A", ignored=False))
        self.assertEqual(self.task(key)["status"], "backlog")

    def test_disconnecting_an_account_clears_its_backlog(self):
        key = self.ingest()
        with patch("engine.connectors.delete_secret"):
            self.engine.action(dict(op="disconnect", id="chat"))
        self.assertEqual(self.task(key)["status"], "closed")

    def test_orchestrator_promotes_backlog_and_declined_tickets_once(self):
        backlog, declined = self.ingest("1"), self.ingest("2")
        with self.agents(discovery=dict(self.found(), relevant=False)):
            self.engine.discover(declined)
        session = self.engine.mcp_sessions.get(self.engine.mcp_sessions.issue(app_mcp.ORCHESTRATOR))
        tools = self.engine.mcp_tools
        for key in (backlog, declined):
            args = dict(type="chat_reply", title="Reply", evidence=key, priority="high")
            self.assertEqual(tools.call(session, "dispatch_task", args)["status"], "queued")
            self.assertEqual(tools.call(session, "dispatch_task", args)["status"], "exists")
            t = self.task(key)
            self.assertEqual((t["status"], t["task_type"], t["priority"]), ("queued", "chat_reply", "high"))
        self.assertEqual(self.engine.orchestrator.used_today(), 2)


class PriorityTests(Board):
    def order(self, slots=1):
        """The jobs one scheduler pass starts, in order."""
        self.engine.settings()
        self.engine.action(dict(op="settings", slots=slots))
        started = []

        def submit(fn, arg=None, *_):
            started.append((getattr(fn, "__name__", ""), arg))
            return concurrent.futures.Future()

        with patch.object(self.engine.pool, "submit", side_effect=submit), \
                patch.object(self.engine.sync_pool, "submit", side_effect=submit):
            self.engine.tick()
        self.engine.jobs.clear()
        return [arg for name, arg in started if name in {"process", "check_work"}]

    def test_reviews_then_priority_then_age(self):
        ids = {}
        for name, fields in dict(old={}, low=dict(priority="low"), newer={}, urgent=dict(priority="urgent")).items():
            self.now += 1
            ids[name] = self.engine.new_task(name, "A", **fields)["id"]
        self.assertEqual(self.order(), [ids["urgent"]])
        self.assertEqual(self.order(9), [ids[n] for n in ("urgent", "old", "newer", "low")])
        self.now += 1
        waiting = self.engine.new_task("checked", "A", status="reviewing", review_outcome="done", priority="low")["id"]
        self.assertEqual(self.order(), [waiting])

    def test_your_priority_wins_and_keeps_the_version(self):
        key = self.ingest()
        version = self.task(key)["version"]
        self.engine.action(dict(op="set_priority", id=key, priority="urgent"))
        self.assertEqual((self.task(key)["priority"], self.task(key)["version"]), ("urgent", version))
        with self.agents(discovery=self.found(priority="low")):
            self.engine.discover(key)
        session = self.engine.mcp_sessions.get(self.engine.mcp_sessions.issue(app_mcp.ORCHESTRATOR))
        out = self.engine.mcp_tools.call(session, "prioritize_task", dict(id=key, priority="low", reason="Can wait"))
        self.assertEqual((out["status"], self.task(key)["priority"]), ("kept", "urgent"))
        for bad in (0, 5, True, "1", None):
            with self.assertRaises(ValueError):
                self.engine.action(dict(op="set_priority", id=key, priority=bad))

    def test_orchestrator_ranks_todo_only(self):
        key = self.todo()
        session = self.engine.mcp_sessions.get(self.engine.mcp_sessions.issue(app_mcp.ORCHESTRATOR))
        call = lambda: self.engine.mcp_tools.call(session, "prioritize_task", dict(id=key, priority="high", reason="Due"))
        self.assertEqual((call()["status"], self.task(key)["priority_by"]), ("set", "orchestrator"))
        t = self.task(key)
        t["status"] = "review"
        self.db.put("tasks", t)
        with self.assertRaises(app_mcp.Refused):
            call()


class ReviewTests(Board):
    def live(self):
        self.engine.action(dict(op="settings", dry=False))
        self.engine.action(dict(op="rule", project="Global", kind="reply", mode="auto"))

    def test_pass_moves_a_proposal_to_human_review_and_sends_nothing(self):
        key = self.todo()
        with self.agents(task=self.draft(), review=PASS), patch("engine.connectors.send") as send:
            self.assertEqual(self.step(key)["status"], "reviewing")
            self.engine.autosend((key, self.task(key)["version"]))
            t = self.step(key)
        self.assertEqual((t["status"], t["draft"], t["reviews"][-1]["verdict"]), ("review", "It ships Friday.", "pass"))
        role, payload = self.calls[-1]
        self.assertEqual((role, payload["proposal"], payload["event"]["body"]),
                         ("review", "It ships Friday.", "When is the release?"))
        send.assert_not_called()

    def test_live_mode_sends_only_after_the_pass(self):
        self.live()
        key = self.todo()
        with self.agents(task=self.draft(), review=PASS), \
                patch("engine.connectors.send", return_value="receipt") as send:
            self.step(key)
            self.engine.autosend((key, self.task(key)["version"]))
            send.assert_not_called()
            t = self.step(key)
            self.engine.autosend((key, t["version"]))
        send.assert_called_once()
        self.assertEqual(self.task(key)["status"], "done")

    def test_required_changes_reach_the_next_agent(self):
        key = self.todo()
        with self.agents(task=[self.draft("Soon."), self.draft()], review=[CHANGES, PASS]):
            self.step(key)
            t = self.step(key)
            self.assertEqual((t["status"], t["draft"], t["required_changes"], t["previous_attempt"]),
                             ("queued", "", CHANGES["changes"], "Soon."))
            self.step(key)
            sent = [p for r, p in self.calls if r == "task"][-1]["task"]
            self.assertEqual((sent["required_changes"], sent["previous_attempt"]), (CHANGES["changes"], "Soon."))
            t = self.step(key)
            self.assertEqual([p for r, p in self.calls if r == "review"][-1]["required_changes"], CHANGES["changes"])
        self.assertEqual((t["status"], t["required_changes"], t["previous_attempt"]), ("review", [], ""))
        self.assertEqual([r["verdict"] for r in t["reviews"]], ["changes", "pass"])

    def test_after_three_rounds_the_user_decides_even_in_live_mode(self):
        self.live()
        key = self.todo()
        with self.agents(task=self.draft("Soon."), review=CHANGES), patch("engine.connectors.send") as send:
            for _ in range(6):
                t = self.step(key)
            self.assertEqual((t["status"], t["draft"], t["required_changes"]), ("review", "Soon.", CHANGES["changes"]))
            self.assertFalse(self.engine.auto(t))
            self.engine.autosend((key, t["version"]))
            send.assert_not_called()
            send.return_value = "receipt"
            self.engine.action(dict(op="approve", id=key, version=t["version"]))
            send.assert_called_once()

    def test_a_local_result_that_never_passes_fails_with_the_open_points(self):
        key = self.engine.new_task("Summarize", "A")["id"]
        with self.agents(task=dict(outcome="done", text="A summary", kind="task", commitments=[]),
                         review=[CHANGES, CHANGES, CHANGES, PASS]):
            for _ in range(6):
                t = self.step(key)
            self.assertEqual((t["status"], t["previous_attempt"]), ("failed", "A summary"))
            self.assertIn("State the release date.", t["result"])
            self.engine.action(dict(op="retry", id=key))
            self.step(key)
            self.assertEqual(self.step(key)["status"], "done")

    def test_unavailable_reviewer_hands_over_unreviewed(self):
        self.live()
        key = self.todo()
        with self.agents(task=self.draft(), review=worker.WorkerError("Sign in")):
            self.step(key)
            for _ in range(2):
                self.assertEqual(self.step(key)["status"], "reviewing")
                version = self.task(key)["version"]
                self.assertEqual(self.step(key)["version"], version)  # not before the delay is over
                self.now += 60
            t = self.step(key)
        self.assertEqual((t["status"], t["reviews"][-1]["verdict"]), ("review", "unavailable"))
        self.assertFalse(self.engine.auto(t))

    def test_a_verdict_on_an_older_version_is_dropped(self):
        key = self.todo()
        with self.agents(task=self.draft()):
            self.step(key)

        def meanwhile(*_, **__):
            self.engine.action(dict(op="feedback", id=key, text="Mention the time too."))
            return PASS
        with patch("engine.worker.run_agent", side_effect=meanwhile):
            self.engine.check_work(key)
        self.assertEqual((self.task(key)["status"], self.task(key).get("reviews")), ("queued", None))

    def test_a_reply_submitted_through_the_mcp_server_is_reviewed(self):
        self.live()
        key = self.todo()
        sessions = self.engine.mcp_sessions
        session = sessions.get(sessions.issue(app_mcp.TASK, key, ("send_message",)))
        with patch("engine.connectors.send") as send:
            out = self.engine.mcp_tools.call(session, "send_message", dict(text="It ships Friday."))
        self.assertEqual((out["status"], self.task(key)["status"]), ("pending_review", "reviewing"))
        send.assert_not_called()

    def test_reviewing_survives_a_restart(self):
        key = self.todo()
        with self.agents(task=self.draft()):
            self.step(key)
        restarted = Engine(self.db.root, lambda: self.now)
        self.addCleanup(restarted.close)
        with self.agents(review=PASS):
            restarted.check_work(key)
        self.assertEqual(restarted.db.get("tasks", key)["status"], "review")

    def test_turned_off_skips_review_and_releases_waiting_tickets(self):
        waiting, fresh = self.todo("1"), self.todo("2")
        with self.agents(task=self.draft()):
            self.step(waiting)
            self.engine.action(dict(op="settings", agent_review=False))
            self.assertEqual(self.step(waiting)["status"], "review")
            self.assertEqual(self.step(fresh)["status"], "review")
        self.assertNotIn("review", [role for role, _ in self.calls])

    def test_large_changes_fit_the_reviewer(self):
        t = self.engine.new_task("Edit", "A", status="reviewing", review_outcome="done", changes=[
            dict(path=f"f{i}.txt", content="x" * 200_000) for i in range(3)])
        context = self.engine.review_context(t)
        self.assertTrue(all(c["truncated"] for c in context["changes"]))
        self.assertLess(len(str(context)), worker.MAX_INPUT)

    def test_agent_answers_are_validated(self):
        self.assertEqual(worker._validate("review", dict(PASS)), PASS)
        for bad in (dict(PASS, verdict="maybe"), dict(CHANGES, changes=[]), dict(CHANGES, changes=[""])):
            with self.assertRaises(worker.WorkerError):
                worker._validate("review", bad)
        with self.assertRaises(worker.WorkerError):
            worker._validate("discovery", self.found(priority="soon"))


    # The ticket log

    def log(self, key):
        return [(a["kind"], a["detail"]) for a in reversed(self.db.history()) if a["task"] == key]

    def test_log_keeps_the_output_of_a_failed_agent(self):
        key = self.todo()
        error = worker.WorkerError("The claude CLI exited with status 1.")
        error.output = "Usage limit reached"
        with self.agents(task=error):
            self.engine.process(key)
        entry = next(d for k, d in self.log(key) if k == "Agent failed")
        self.assertTrue(entry.startswith("task · The claude CLI exited"))
        self.assertIn("Usage limit reached", entry)
        self.assertNotIn("Usage limit", self.task(key)["result"], "the ticket's own message stays short")

    def test_log_says_when_a_change_stopped_a_run(self):
        key = self.todo()

        def edited(*_, **__):
            self.engine.save(self.task(key), "Edited by the user")
            return self.draft()
        with patch("engine.worker.run_agent", side_effect=edited):
            self.engine.process(key)
        kinds = [k for k, _ in self.log(key)]
        self.assertIn("Agent stopped", kinds)
        self.assertNotIn("Agent failed", kinds)

    def test_log_lists_requested_changes_and_tool_calls(self):
        key = self.todo()
        with self.agents(task=self.draft(), review=CHANGES):
            self.engine.process(key)
            self.engine.check_work(key)
        self.assertTrue(any("- State the release date." in d for _, d in self.log(key)))
        token = self.engine.mcp_sessions.issue(app_mcp.TASK, key, ("send_message",))
        session = self.engine.mcp_sessions.get(token)
        for name in ("read_task", "dispatch_task"):
            app_mcp.handle(self.engine.mcp_tools, session, dict(
                jsonrpc="2.0", id=1, method="tools/call", params=dict(name=name, arguments={"id": key})))
        log = self.log(key)
        self.assertTrue(any(k == "Agent tool" and d.startswith("read_task") for k, d in log))
        self.assertTrue(any(k == "Agent tool refused" and d.startswith("dispatch_task") for k, d in log))

    def test_full_instructions_are_kept_for_each_run(self):
        key = self.todo()
        seen = []

        def run(role, payload, provider, workdir, **options):
            seen.append(worker.build_prompt(role, payload, workdir, options.get("mcp")).decode())
            return self.draft()
        with patch("engine.worker.run_agent", side_effect=run):
            self.engine.process(key)
        started = [d for k, d in self.log(key) if k == "Agent started"]
        self.assertEqual(self.db.prompt(started[-1].rsplit(" ", 1)[1]), seen[-1], "exactly what the agent received")
        self.assertIn("When is the release?", seen[-1])
        self.assertIsNone(self.db.prompt("unknown"))

    def test_old_instructions_are_removed(self):
        with patch("store.time.time", return_value=1000):
            self.db.save_prompt("old", "other", b"x")
        for i in range(25):
            self.db.save_prompt(str(i), "t", b"y")
        self.assertIsNone(self.db.prompt("old"))
        self.assertIsNone(self.db.prompt("0"))
        self.assertEqual(self.db.prompt("24"), "y")

    def test_backlog_ticket_is_not_open_work_on_a_pull_request(self):
        self.ingest()
        self.assertFalse(self.engine.open_task_for("C1/1.1"))
        self.todo("2")
        self.assertTrue(self.engine.open_task_for("C1/1.2"))

    def test_undoing_a_priority_keeps_a_running_agent(self):
        key = self.todo()
        t = self.task(key)
        self.db.put("tasks", dict(t, status="working"))
        self.engine.action(dict(op="set_priority", id=key, priority="urgent"))
        self.engine.action(dict(op="undo", id=key))
        self.assertEqual((self.task(key)["version"], self.task(key).get("priority")), (t["version"], None))

    def test_what_the_row_says_survives_review(self):
        key = self.engine.new_task("Summarize", "A")["id"]
        done = dict(outcome="done", text="Three points.", kind="task", commitments=[], ask="Read the summary.",
                    summary="I read it.", options=[dict(label="Make it shorter", detail="", recommended=True)])
        with self.agents(task=done, review=PASS):
            self.engine.process(key)
            self.assertEqual(self.task(key)["status"], "reviewing")
            self.assertFalse(self.task(key)["unread"])
            self.engine.check_work(key)
        t = self.task(key)
        self.assertEqual((t["status"], t["unread"], t["ask"], len(t["agent_options"])), ("done", True, "Read the summary.", 1))

    def test_an_agents_urgent_does_not_head_your_inbox(self):
        import inbox
        t = dict(status="review", priority="urgent", priority_by="inspector")
        self.assertFalse(inbox.urgent(t, self.now))
        self.assertTrue(inbox.urgent(dict(t, priority_by="user"), self.now))


if __name__ == "__main__":
    unittest.main()
