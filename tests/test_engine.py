import json
import concurrent.futures
import tempfile
import unittest
from unittest.mock import patch

from engine import Engine, digest


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.now = 1_800_000_000
        self.engine = Engine(self.directory.name, lambda: self.now)
        self.addCleanup(self.engine.close)
        # These cover the steps around agent review, which tests/test_board.py covers.
        self.engine.action(dict(op="settings", agent_review=False))
        self.db = self.engine.db
        self.conn = self.connection("A")

    def connection(self, project):
        self.engine.add_project(project, "")
        conn = dict(
            id="source" + project,
            kind="slack",
            label=project,
            config={},
            status="Connected",
        )
        self.db.put("connections", conn)
        return conn

    def raw(self, key="1", when=None, **extra):
        return dict(
            key=key,
            timestamp=self.now if when is None else when,
            title="Status requested",
            body="Please provide a status update.",
            destination="channel/thread",
            account="my account",
            authored=False,
            owned=False,
            context={},
            **extra,
        )

    def event(self, raw=None, conn=None):
        c = conn or self.conn
        r = raw or self.raw()
        self.engine.ingest(c, r)
        return digest(c["id"], r["key"])

    def draft(self, **extra):
        key = self.event()
        task = self.engine.new_task(
            "Reply",
            "A",
            id=key,
            event=key,
            source="slack",
            account="my account",
            destination="channel/thread",
            status="review",
            draft="Ready",
            kind="status",
            **extra,
        )
        return task

    def thread_message(self, key, minutes_ago, authored, **extra):
        raw = dict(self.raw(key, self.now - minutes_ago * 60), authored=authored, context={"thread": "1.0"}, **extra)
        self.engine.ingest(self.conn, raw)
        return digest(self.conn["id"], key)

    def discover_as(self, key, **answer):
        found = dict(relevant=True, owned=False, kind="status", title="Reply with the date", reason="Asked", project="A",
                     commitments=[], **answer)
        with patch("worker.run_agent", return_value=found):
            self.engine.discover(key)

    def test_one_question_in_a_thread_makes_one_task(self):
        # The agent that reads the user's own message also sees the newer question in the thread.
        mine, question = self.thread_message("1", 50, True), self.thread_message("2", 20, False)
        self.discover_as(mine)
        self.discover_as(question)
        self.assertEqual([t["id"] for t in self.db.rows("tasks")], [question])
        self.assertIn("newer message", next(r["detail"] for r in self.db.history()
                                            if r["kind"] == "Discovery" and r["task"] == mine))

    def test_a_promise_in_the_users_message_is_kept_when_someone_answers(self):
        mine, _ = self.thread_message("1", 50, True), self.thread_message("2", 20, False)
        self.discover_as(mine)
        with patch("worker.run_agent", return_value=dict(
                relevant=True, owned=False, kind="status", title="Figures", reason="Promised", project="A",
                commitments=[dict(title="Send the figures", due=self.now + 86400)])):
            event = self.db.get("events", mine)
            self.db.put("events", {**event, "state": "new"})
            self.engine.discover(mine)
        self.assertEqual([t["title"] for t in self.db.rows("tasks") if t["kind"] == "commitment"], ["Send the figures"])
        self.assertIsNone(self.db.get("tasks", mine))

    def test_the_users_message_can_make_a_task_when_no_other_message_needs_one(self):
        mine = self.thread_message("1", 50, True)
        self.discover_as(mine)
        self.assertEqual(self.db.get("tasks", mine)["status"], "queued", "nobody answered")
        thanks_thread = dict(context={"thread": "2.0"})
        other = digest(self.conn["id"], "3")
        self.engine.ingest(self.conn, dict(self.raw("3", self.now - 3000), authored=True, **thanks_thread))
        self.engine.ingest(self.conn, dict(self.raw("4", self.now - 60), **thanks_thread))
        thanks = self.db.get("events", digest(self.conn["id"], "4"))
        self.db.put("events", {**thanks, "state": "ignored"})
        self.discover_as(other)
        self.assertIsNotNone(self.db.get("tasks", other), "the newer message needed nothing")

    def test_connection_history_groups_child_sources_and_keeps_accounts_separate(self):
        a = self.conn
        b = self.connection("B")
        child = dict(a, id="channel-one", slack_parent=a["id"])
        github = dict(
            b, id="repo-one", kind="github", config={"repository": "org/repo"}, github_parent=b["id"]
        )
        for source in (child, github):
            self.db.put("connections", source)
            self.event(conn=source)
        self.db.log("Legacy discovery", "channel task", task=digest(child["id"], "1"))
        self.db.log("General", "unscoped")
        self.engine.connection_result(github, "Needs attention: offline")
        history = self.engine.state()["activity"]

        def kinds(source):
            return [row["kind"] for row in history if row["connection"] == source]

        self.assertCountEqual(kinds(a["id"]), ["Activity read", "Legacy discovery"])
        self.assertCountEqual(kinds(b["id"]), ["Activity read", "Connection"])
        self.assertIn("General", kinds(""))

    def test_state_sends_task_previews_and_task_view_sends_full_text(self):
        long = "x" * 1000
        self.db.put("tasks", dict(id="big", title="Big", status="review", created=self.now, body=long, draft=long,
                                  changes=[{"path": "a", "text": long}], discarded=[long],
                                  payload={"commit_id": "abc", "body": long}, version=3, receipts=[]))
        shown = next(t for t in self.engine.state()["tasks"] if t["id"] == "big")
        self.assertEqual(shown["body"], long[:400])
        self.assertEqual(shown["truncated"], ["body", "draft"])
        self.assertEqual(shown["payload"], {"commit_id": "abc"})
        self.assertNotIn("changes", shown)
        self.assertNotIn("discarded", shown)
        full = self.engine.task_view("big")
        self.assertEqual((full["body"], full["draft"], full["version"]), (long, long, 3))
        self.assertNotIn("truncated", full)
        self.assertIsNone(self.engine.task_view("missing"))
        branch = json.dumps({"message": "Fix stall", "files": [{"path": f"f{i}", "text": long} for i in range(3)]})
        self.db.put("tasks", dict(id="branch", title="Branch", status="review", created=self.now, draft=branch,
                                  operation="publish branch", version=1, receipts=[]))
        shown = next(t for t in self.engine.state()["tasks"] if t["id"] == "branch")
        self.assertEqual(shown["draft_outline"], {"files": 3, "message": "Fix stall"})

    def test_unchanged_rows_are_reread_after_a_write_or_a_rollback(self):
        task = self.engine.new_task("Reply", "A")
        rows = self.engine.rows_unless_changed("tasks")
        self.assertIs(self.engine.rows_unless_changed("tasks"), rows)
        with self.assertRaises(RuntimeError), self.db.atomic():
            self.db.put("tasks", dict(task, title="Never saved"))
            self.assertEqual(self.engine.rows_unless_changed("tasks")[0]["title"], "Never saved")
            raise RuntimeError
        self.assertEqual(self.engine.rows_unless_changed("tasks")[0]["title"], "Reply")
        self.db.delete("tasks", task["id"])
        self.assertEqual(self.engine.rows_unless_changed("tasks"), [])

    def test_dashboard_uses_triggering_event_for_task_origin(self):
        github = dict(self.conn, id="repo", kind="github", config={"repository": "org/client"})
        slack = dict(self.conn, id="channel", label="#release", slack_parent=self.conn["id"])
        email = dict(self.conn, id="mail", kind="email")
        cases = [
            (github, {"repository": "org/client"}, {"repository": "org/client", "source": "github"}),
            (slack, {"channel": "C123"}, {"channel": "#release", "workspace": "A", "source": "slack"}),
            (email, {"google_service": "Gmail"}, {"source": "Gmail"}),
        ]
        for connection, context, expected in cases:
            with self.subTest(kind=connection["kind"]):
                self.db.put("connections", connection)
                raw = dict(self.raw(), context=context, account="original-account")
                event = self.event(raw, connection)
                task = self.engine.new_task("Follow up", "A", event=event, account="sending-account")
                shown = next(t for t in self.engine.state()["tasks"] if t["id"] == task["id"])
                self.assertEqual(shown["account"], "sending-account")
                self.assertEqual(shown["origin"]["account"], "original-account")
                for field, value in expected.items():
                    self.assertEqual(shown["origin"][field], value)
                self.assertNotIn("origin", self.db.get("tasks", task["id"]))

    def test_provider_upgrade_preserves_review_and_delivery_mode(self):
        draft = self.draft()
        self.db.put("config", {"id": "settings", "dry": False, "model": "previous-local-model"})
        with patch("worker.default_provider", return_value="codex"):
            upgraded = Engine(self.directory.name)
        self.addCleanup(upgraded.close)
        self.assertEqual(upgraded.settings(), {"id": "settings", "dry": False, "provider": "codex"})
        self.assertEqual(upgraded.db.get("tasks", draft["id"]), draft)

    def test_general_tasks_and_reports_default_to_global(self):
        self.engine.action(dict(op="task", title="Plan the week"))
        self.engine.action(dict(op="report", text="Review missed messages"))
        self.assertEqual({t["project"] for t in self.db.rows("tasks")}, {"Global"})
        task = next(t for t in self.db.rows("tasks") if t["title"] == "Plan the week")
        with (
            patch("worker.prepare_worktree") as worktree,
            patch(
                "worker.run_agent",
                return_value=dict(outcome="done", kind="planning", text="Schedule prepared"),
            ),
        ):
            self.engine.process(task["id"])
        worktree.assert_not_called()
        self.assertEqual(self.db.get("tasks", task["id"])["status"], "done")

    def test_legacy_global_name_and_single_checkout_upgrade(self):
        legacy = {"id": "Global", "name": "Global", "repo": "/missing/old/repo"}
        self.db.put("projects", legacy)
        self.engine.action(dict(op="rule", project="Global", kind="reply", mode="auto"))
        upgraded = Engine(self.directory.name)
        self.addCleanup(upgraded.close)
        self.assertNotEqual(upgraded.global_project, "Global")
        self.assertEqual(upgraded.state()["projects"][0]["name"], upgraded.global_project)
        self.assertEqual(upgraded.repositories("Global"), [legacy["repo"]])
        self.assertEqual(upgraded.rule(upgraded.global_project, "reply"), "review")
        self.assertEqual(upgraded.rule("Global", "reply"), "auto")

    def test_upgrade_keeps_connection_ids_checkpoints_and_pending_reviews(self):
        draft = self.draft()
        legacy = dict(self.conn, project="A", cursor=self.now - 50, revision="previous")
        self.db.put("connections", legacy)
        with patch("connectors.store_secret") as keychain:
            upgraded = Engine(self.directory.name)
        self.addCleanup(upgraded.close)
        keychain.assert_not_called()
        expected = {k: v for k, v in legacy.items() if k != "project"}
        self.assertEqual(upgraded.db.get("connections", legacy["id"]), expected)
        self.assertEqual(upgraded.db.get("tasks", draft["id"]), draft)
        self.assertEqual(upgraded.db.get("events", draft["event"])["connection"], legacy["id"])

    def test_tasks_from_one_account_use_distinct_projects(self):
        self.engine.add_project("B", "")
        for suggested, expected in [("A", "A"), ("B", "B"), ("unknown", "Global")]:
            key = self.event(self.raw(key=suggested))
            response = dict(relevant=True, owned=False, kind="reply", project=suggested)
            with patch("worker.run_agent", return_value=response) as run:
                self.engine.discover(key)
            self.assertCountEqual(run.call_args.args[1]["projects"], ["A", "B", "Global"])
            self.assertEqual(self.db.get("tasks", key)["project"], expected)
            self.assertEqual(self.db.get("events", key)["connection"], self.conn["id"])

    def test_discovery_reads_activity_without_the_task_checkout(self):
        # The task for this activity has a checkout on another instance (the server's path). Discovery only
        # reads the activity, so it runs in the app's own workspace instead of failing on that checkout.
        key = self.event()
        self.engine.new_task("Reply", "A", event=key, id=key,
                             worktree="/var/lib/memyselfai/workspace/worktrees/clones/task-" + key)
        self.db.put("events", {**self.db.get("events", key), "project": "A"})  # discovery files it under the task's project
        response = dict(relevant=False, owned=False, reason="Nothing new")
        with patch("worker.run_agent", return_value=response) as run:
            self.engine.discover(key)
        run.assert_called_once()
        self.assertEqual(run.call_args.args[3].parent, (self.db.root / "agent-workspaces").resolve())
        self.assertEqual(self.db.get("events", key)["state"], "ignored")
        kinds = [r[0] for r in self.db.conn.execute("SELECT kind FROM activity WHERE task=?", (key,))]
        self.assertNotIn("Discovery failed", kinds)

    def test_manual_connection_has_workspace_scope(self):
        form = dict(op="connect", kind="github", label="Platform", config={"repository": "org/platform"})
        with patch("connectors.store_secret") as keychain:
            self.engine.action(dict(form, secret="test-token"))
            connection = next(c for c in self.engine.state()["connections"] if c["kind"] == "github")
            self.engine.action(dict(form, id=connection["id"], label="Renamed"))
            keychain.assert_called_once_with(connection["id"], "test-token")
        self.assertNotIn("project", connection)

    def test_provider_selection_applies_to_next_run(self):
        for provider in ("codex", "claude"):
            self.engine.action({"op": "settings", "provider": provider})
            with patch("worker.run_agent", return_value={"body": "Be concise."}) as run:
                self.engine.infer("style", {"feedback": "Be concise."}, "A")
            self.assertEqual(run.call_args.args[2], provider)
        self.assertTrue(self.engine.settings()["dry"])
        with self.assertRaises(ValueError):
            self.engine.action({"op": "settings", "provider": "unknown", "dry": False})
        self.assertEqual(self.engine.settings()["provider"], "claude")
        self.assertTrue(self.engine.settings()["dry"])

    def test_exact_version_race_delivers_and_creates_one_followup(self):
        task = self.draft(commitments=[dict(title="Send figures", due=self.now + 3600)])

        def approve():
            try:
                self.engine.action(dict(op="approve", id=task["id"], version=task["version"]))
                return True
            except ValueError:
                return False

        with (
            patch("connectors.send", return_value="receipt") as send,
            concurrent.futures.ThreadPoolExecutor(2) as pool,
        ):
            self.assertEqual(sorted(pool.map(lambda _: approve(), range(2))), [False, True])
            send.assert_called_once()
        rows = self.db.rows("tasks")
        self.assertEqual(
            [(t["title"], t["status"]) for t in rows], [("Reply", "done"), ("Send figures", "scheduled")]
        )

    def test_dry_mode_and_all_decision_categories(self):
        t = self.draft(categories=["reply"], commitments=[dict(title="Send figures", due=self.now)])
        for kind in ("status", "reply"):
            self.engine.action(dict(op="rule", project="A", kind=kind, mode="auto"))
        self.engine.action(dict(op="settings", dry=False))
        self.assertFalse(self.engine.auto(t))
        self.engine.action(dict(op="rule", project="A", kind="commitment", mode="auto"))
        self.assertTrue(self.engine.auto(t))
        self.engine.action(dict(op="settings", dry=True))
        with patch("connectors.send") as send:
            self.engine.autosend((t["id"], t["version"]))
            send.assert_not_called()

    def test_slack_request_reads_linked_project_issue_before_drafting(self):
        source = dict(
            id="repo",
            kind="github",
            label="Project repo",
            config={"repository": "owner/project"},
        )
        self.db.put("connections", source)
        raw = self.raw()
        raw["body"] = "Could you summarize https://github.com/owner/project/issues/17?"
        key = self.event(raw)
        self.engine.new_task("Provide status", "A", raw["body"], id=key, event=key, kind="reply")

        def agent(role, payload, model, workdir):
            self.assertEqual(payload["linked_activity"][-1]["title"], "Export fix")
            return dict(outcome="draft", text="The fix is in review.", kind="reply", complete_after_send=True)

        with (
            patch(
                "connectors.github_request",
                return_value={"title": "Export fix", "state": "open",
                              "html_url": "https://github.com/owner/project/issues/17"},
            ) as read,
            patch("worker.run_agent", side_effect=agent),
            patch("connectors.send") as send,
        ):
            self.engine.process(key)
            self.assertEqual(read.call_args_list[0].args, (source, "GET", "issues/17"))
            # The issue is read once; its linked pull requests come from the timeline.
            self.assertEqual([c.args[2] for c in read.call_args_list], ["issues/17", "issues/17/timeline"])
            send.assert_not_called()
        self.assertEqual(self.db.get("tasks", key)["status"], "review")

    def on_linux(self, peers):
        me = self.engine.instances.me
        mac = dict(platform="darwin", task_ready=True, free=2, preference="first", can_clone=True, origins=[])
        found = [dict(id="mac", name="Mac", platform="darwin", capacity=mac)] if peers else []
        return (patch.object(self.engine.instances, "me", side_effect=lambda: {**me(), "platform": "linux"}),
                patch.object(self.engine, "fresh_peers", return_value=found))

    def test_check_needing_a_mac_moves_the_task_instead_of_asking(self):
        task = self.engine.new_task("Fix the menu bar icon", "A", "Build the app to check it.")
        seen = []

        def agent(role, payload, model, workdir):
            seen.append(payload)
            return dict(outcome="question", text="Did the app build pass on your Mac?", kind="task",
                        commitments=[], needs_platform="macos")

        linux, peers = self.on_linux(True)
        with linux, peers, patch("worker.run_agent", side_effect=agent):
            self.engine.process(task["id"])
            row = self.db.get("tasks", task["id"])
            self.assertEqual(seen[0]["platform"], "linux")
            self.assertEqual((row["status"], row["needs_platform"], row["question"]), ("queued", "darwin", ""))
            self.assertIn("Moving to a Mac instance", row["reason"])
            # Only a Mac can take it, and this Linux instance holds it for the Mac.
            self.assertTrue(self.engine.can_take(row, dict(platform="darwin", can_clone=True)))
            self.assertFalse(self.engine.can_take(row, dict(platform="linux", can_clone=True)))
            self.assertTrue(self.engine.waiting_for_platform(row))
            self.now += Engine.PLATFORM_WAIT
            self.assertFalse(self.engine.waiting_for_platform(row))

            def proceed(role, payload, model, workdir):
                seen.append(payload)
                return dict(outcome="done", text="Fixed the icon.", kind="task", commitments=[],
                            unverified=["./scripts/build-app.sh produces build/MeMyselfAI.app"])

            with patch("worker.run_agent", side_effect=proceed):
                self.engine.process(task["id"])
        self.assertIn("No Mac instance is reachable", seen[1]["verification_unavailable"])
        row = self.db.get("tasks", task["id"])
        self.assertEqual((row["status"], row["needs_platform"]), ("done", ""))
        self.assertTrue(row["result"].endswith(
            "Still to verify:\n- ./scripts/build-app.sh produces build/MeMyselfAI.app"))

    def test_check_needing_a_mac_with_none_reachable_continues_with_a_note(self):
        task = self.engine.new_task("Fix the menu bar icon", "A", "Build the app to check it.")
        answers = [
            dict(outcome="question", text="Did the build pass?", kind="task", commitments=[], needs_platform="macos"),
            dict(outcome="question", text="Still needs a Mac.", kind="task", commitments=[], needs_platform="macos"),
        ]
        linux, peers = self.on_linux(False)
        with linux, peers, patch("worker.run_agent", side_effect=answers + [
                dict(question="Anything else?", context="", choices=[])]) as run:
            self.engine.process(task["id"])
            row = self.db.get("tasks", task["id"])
            self.assertEqual((row["status"], row["verification_unavailable"], row["question"]),
                             ("queued", "darwin", ""))
            self.assertFalse(self.engine.waiting_for_platform(row))
            self.engine.process(task["id"])
            self.assertIn("verification_unavailable", run.call_args_list[1].args[1])
        # The fallback happens once: a second request for a Mac is not acted on again.
        self.assertEqual(self.db.get("tasks", task["id"])["status"], "question")

    def test_question_about_where_a_fix_lives_is_answered_from_evidence(self):
        source = dict(id="repo", kind="github", label="Project repo", config={"repository": "owner/project"})
        self.db.put("connections", source)
        self.engine.new_task("Fix export", "A", "Export drops rows.", kind="bug", status="review",
                             milestones=dict(issue=1, repository="owner/project", branch="fix/export",
                                             url="https://github.com/owner/project/pull/7"))
        task = self.engine.new_task("Close owner/project#1 once fixed", "A", "Close owner/project#1 when the fix is in.")
        timeline = [
            dict(event="labeled"),
            dict(event="cross-referenced", source=dict(issue=dict(
                title="Fix export", html_url="https://github.com/owner/project/pull/7", state="open",
                pull_request=dict(merged_at=None)))),
        ]
        seen = []

        def agent(role, payload, model, workdir):
            seen.append(payload)
            if len(seen) == 1:
                return dict(outcome="question", kind="task", commitments=[],
                            text="Which PR has the fix for #1, and is it merged, or is the branch only on another machine?")
            return dict(outcome="done", kind="task", commitments=[],
                        text="The fix for #1 is in pull request 7, still open, so #1 stays open.")

        def github(conn, method, endpoint, data=None):
            return timeline if endpoint.endswith("/timeline") else {"state": "open"}

        with (patch("connectors.github_request", side_effect=github),
              patch("worker.run_agent", side_effect=agent)):
            self.engine.process(task["id"])
        fixes = seen[0]["issue_fixes"]
        self.assertEqual((fixes[0]["issue"], fixes[0]["state"]), ("owner/project#1", "open"))
        self.assertEqual(fixes[0]["pull_requests"], [dict(
            title="Fix export", url="https://github.com/owner/project/pull/7", state="open", merged=False)])
        self.assertEqual((fixes[0]["app_tasks"][0]["branch"], fixes[0]["app_tasks"][0]["pull_request"]),
                         ("fix/export", "https://github.com/owner/project/pull/7"))
        self.assertIn("Which PR", seen[1]["state_question"]["asked"])
        row = self.db.get("tasks", task["id"])
        self.assertEqual((row["status"], row["question"]), ("done", ""))

    def test_a_check_the_agent_asks_the_user_to_run_goes_back_to_it_once(self):
        ask = dict(outcome="question", kind="task", commitments=[],
                   text="Pick an older issue in a browser and report whether the pages work.")
        done = dict(outcome="done", kind="task", commitments=[], text="Browse work is in place.",
                    unverified=["Browse work paging seen in a real browser"])
        task = self.engine.new_task("Browse older issues", "A", "Let repository-only rows pick older issues.")
        with patch("worker.run_agent", side_effect=[ask, done]) as agent:
            self.engine.process(task["id"])
        self.assertNotIn("check_request", agent.call_args_list[0].args[1])
        self.assertEqual(agent.call_args_list[1].args[1]["check_request"]["asked"], ask["text"])
        row = self.db.get("tasks", task["id"])
        self.assertEqual((row["status"], row["question"]), ("done", ""))
        self.assertTrue(row["result"].endswith("Still to verify:\n- Browse work paging seen in a real browser"))
        again = self.engine.new_task("Browse newer issues", "A", "B")
        decision = dict(question="Did it work?", context="", choices=[])
        with patch("worker.run_agent", side_effect=[ask, ask, decision]):
            self.engine.process(again["id"])
        self.assertEqual(self.db.get("tasks", again["id"])["status"], "question")

    def test_only_questions_that_hand_over_a_check_go_back(self):
        for text in ("Did the build pass on your Mac?", "Please try it by hand in the app.",
                     "Click through the Connections page and check and report."):
            self.assertTrue(Engine.CHECK_REQUEST.search(text), text)
        for text in ("Which repository should Browse work list?", "Should the label say Pick or Choose?"):
            self.assertFalse(Engine.CHECK_REQUEST.search(text), text)

    def test_feedback_retires_preview(self):
        t = self.draft()
        self.engine.action(dict(op="feedback", id=t["id"], text="Use the short version"))
        with self.assertRaisesRegex(ValueError, "preview changed"):
            self.engine.deliver(t["id"], t["version"])

    def test_ownership_retires_pending_action(self):
        t = self.draft()
        raw = self.raw()
        raw["owned"] = True
        self.engine.ingest(self.conn, raw)
        self.assertEqual(self.db.get("tasks", t["id"])["status"], "skipped")
        with self.assertRaises(ValueError):
            self.engine.deliver(t["id"], t["version"])

    def test_crash_and_uncertain_write_need_reconciliation(self):
        t = self.draft()
        with (
            patch("connectors.send", side_effect=TimeoutError("unknown")),
            self.assertRaises(ValueError),
        ):
            self.engine.deliver(t["id"], t["version"])
        row = self.db.get("tasks", t["id"])
        self.assertEqual(row["status"], "uncertain")
        with self.assertRaises(ValueError):
            self.engine.action(dict(op="retry", id=t["id"]))
        self.engine.action(dict(op="reconcile", id=t["id"], version=row["version"], delivered=False))
        self.assertEqual(self.db.get("tasks", t["id"])["status"], "review")
        row["status"] = "sending"
        self.db.put("tasks", row)
        restarted = Engine(self.directory.name, lambda: self.now)
        self.addCleanup(restarted.close)
        self.assertEqual(restarted.db.get("tasks", t["id"])["status"], "uncertain")

    def test_queue_choice_is_bound_to_displayed_question_and_remains_local(self):
        task = self.engine.new_task("Prepare changelog", "A")
        choices = [dict(label="May", detail="Cover the May milestone.")]
        with patch("worker.run_agent", side_effect=[dict(outcome="question", text="Which milestone?"),
                   dict(question="Which release?", context="The changelog needs a cutoff.", choices=choices)]):
            self.engine.process(task["id"])
        row = self.db.get("tasks", task["id"])
        self.assertEqual(row["answer_choices"], choices)
        self.assertEqual(row["question_context"], "The changelog needs a cutoff.")
        action = dict(op="answer", id=task["id"], version=row["version"], choice=0)
        with self.assertRaisesRegex(ValueError, "changed"):
            self.engine.action(dict(action, version=row["version"]-1))
        with self.assertRaisesRegex(ValueError, "displayed"):
            self.engine.action(dict(action, choice=-1))
        self.engine.action(action)
        answered = self.db.get("tasks", task["id"])
        self.assertEqual(answered["feedback"][-1], dict(question="Which release?", answer="May", detail=choices[0]["detail"]))
        self.assertEqual((answered["status"], answered["receipts"]), ("queued", []))
        self.assertNotIn("answer_choices", answered)

    def test_formatting_legacy_question_preserves_decision_and_never_answers(self):
        old = "Which date?\nThe May and June releases are both open."
        task = self.engine.new_task("Prepare changelog", "A", status="question", question=old, decision_id="shared")
        formatted = dict(question="Which release?", choices=[], context="Choose a cutoff.", answer="May")
        with patch("worker.run_agent", return_value=formatted):
            self.engine.format_existing_question((task["id"], task["version"]))
        row = self.db.get("tasks", task["id"])
        self.assertEqual((row["status"], row["decision_id"], row["feedback"]), ("question", "shared", []))
        self.assertEqual((row["question"], row["question_context"]), ("Which release?", old))

    def test_agent_questions_and_independent_work(self):
        directories = {}
        def model(role, payload, model, workdir):
            task = payload["task"]
            self.assertEqual(workdir.parent, self.engine.db.root.resolve() / "agent-workspaces")
            self.assertTrue(workdir.is_dir())
            self.assertEqual(directories.setdefault(task["id"], workdir), workdir)
            if role == "task":
                if payload["task"]["title"] == "Blocked":
                    return dict(
                        outcome="question",
                        kind="task",
                        text="What date?",
                        independent_steps=[dict(title="Summarize notes", body="Prepare a local summary")],
                    )
                return dict(outcome="done", kind="task", text="Summary complete")
            return dict(question="What date should I use?")

        with patch("worker.run_agent", side_effect=model):
            a = self.engine.new_task("Blocked", "A")
            b = self.engine.new_task("Blocked", "A")
            for task in (a, b):
                self.engine.process(task["id"])
                self.assertEqual(self.db.get("tasks", task["id"])["status"], "question")
            self.assertNotEqual(directories[a["id"]], directories[b["id"]])
            child = self.db.get("tasks", digest(a["id"], "Summarize notes"))
            self.engine.process(child["id"])
            self.assertEqual(self.db.get("tasks", child["id"])["status"], "done")
            self.engine.action(dict(op="answer", id=a["id"], text="Friday"))
            self.assertEqual(self.db.get("tasks", b["id"])["status"], "queued")

    def test_recovery_is_bounded_cross_project_applied_and_reversible(self):
        self.connection("B")
        end = self.now
        report = self.engine.new_task("Missed work", "Global", "Check indirect asks", special="report")
        self.now += 3600
        seen = []

        def poll(c, start, stop):
            seen.append((c["label"], start, stop))
            return [self.raw(c["id"], start), self.raw("older", start - 1), self.raw("later", stop + 1)]

        def infer(role, payload, model, workdir):
            if role == "improvement":
                return dict(body="Remember indirect requests.", reason="A report supplied an example.")
            return dict(
                title="Follow up", relevant=True, owned=False, kind="reply", reason="Indirect request"
            )

        with (
            patch("connectors.poll", side_effect=poll),
            patch("worker.run_agent", side_effect=infer),
        ):
            self.engine.process(report["id"])
        self.assertEqual(seen, [("A", end - 10800, end), ("B", end - 10800, end)])
        self.assertEqual(len(self.db.rows("events")), 2)
        self.assertEqual(self.db.get("tasks", report["id"])["status"], "done")
        skill = next(x for x in self.db.rows("skills") if x["active"])
        self.assertEqual((self.db.root / "skills/workflow.md").read_text(), skill["body"])
        self.engine.action(dict(op="revert_skill", id=skill["id"]))
        self.assertNotEqual((self.db.root / "skills/workflow.md").read_text(), skill["body"])

    def test_bot_comments_need_no_discovery_agent(self):
        """task-workflow.md: a comment by a [bot] account is handled without an agent; bot PRs are judged."""
        github = dict(self.conn, id="repo", kind="github", config={"repository": "org/client"})
        self.db.put("connections", github)

        def item(key, author, body="Walkthrough"):
            return dict(self.raw(key), body=body, destination="org/client#7",
                        context=dict(repository="org/client", number=7, author=author, state="open"))

        bot = self.event(item("comment:org/client:1", "coderabbitai[bot]"), github)
        with patch.object(self.engine, "infer", side_effect=AssertionError("No agent for a bot comment")):
            self.engine.discover(bot)
            edited = self.event(item("comment:org/client:1", "coderabbitai[bot]", "Walkthrough, edited"), github)
            self.assertEqual(edited, bot)
            self.engine.discover(bot)
        self.assertEqual(self.db.get("events", bot)["state"], "ignored")
        self.assertTrue(self.db.get("tasks", bot)["declined"], "never promoted from the backlog")
        self.assertTrue(any("Automated comment by coderabbitai[bot]" in a["detail"] for a in self.db.history()))
        judged = []
        for key, author in (("comment:org/client:2", "teammate"), ("issue:org/client:8", "dependabot[bot]")):
            event = self.event(item(key, author), github)
            with patch.object(self.engine, "infer", side_effect=lambda *a, **k: judged.append(a[0]) or dict(
                    relevant=False, owned=False, reason="Nothing to do")):
                self.engine.discover(event)
        self.assertEqual(judged, ["discovery", "discovery"])

    def test_ignored_closed_items_are_not_rechecked_until_they_change(self):
        """task-workflow.md: a closed GitHub item judged as needing nothing is not judged again."""
        github = dict(self.conn, id="repo", kind="github", config={"repository": "org/client"})
        self.db.put("connections", github)
        closed = self.event(dict(self.raw("closed"), context=dict(state="closed", merged=True)), github)
        open_ = self.event(dict(self.raw("open"), context=dict(state="open")), github)
        for key in (closed, open_):
            e = self.db.get("events", key)
            e.update(state="ignored", next=self.now - 1)  # judged irrelevant 4 hours ago
            self.db.put("events", e)

        def discovered():
            # The tick also starts the suggestions scan, which would run the installed agent CLI.
            with patch.object(self.engine, "discover") as discover, patch.object(self.engine.suggestions, "run"):
                self.engine.tick()
                for job in list(self.engine.jobs.values()):
                    concurrent.futures.wait([job])
                return {call.args[0] for call in discover.call_args_list}

        self.assertEqual(discovered(), {open_})
        failed = self.event(dict(self.raw("failed"), context=dict(state="closed")), github)
        with patch.object(self.engine, "infer", side_effect=RuntimeError("agent offline")):
            self.engine.discover(failed)
        self.now += 301  # A failed first judgement of a closed item is retried.
        self.assertIn(failed, discovered())
        reopened = self.event(dict(self.raw("closed"), context=dict(state="open"), body="Reopened"), github)
        self.assertEqual(reopened, closed)
        self.assertIn(closed, discovered())

    def test_style_requires_review(self):
        self.engine.action(dict(op="style", text="Lead with the answer"))
        task = self.db.rows("tasks")[0]
        with patch("worker.run_agent", return_value=dict(body="Lead with the answer")):
            self.engine.process(task["id"])
        rev = next(s for s in self.db.rows("skills") if s["kind"] == "style")
        file = self.db.root / "skills/style.md"
        self.assertEqual(file.read_text(), "")
        self.engine.action(dict(op="accept_skill", id=rev["id"]))
        self.assertEqual(file.read_text(), "Lead with the answer")


class OwnOpenPullRequestTests(unittest.TestCase):
    """Every open PR the user wrote keeps an open task. See task-workflow.md, US-45."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.now = 1_800_000_000
        self.engine = Engine(self.directory.name, lambda: self.now)
        self.addCleanup(self.engine.close)
        self.db = self.engine.db
        self.engine.add_project("A", "")
        self.conn = dict(id="gh", kind="slack", label="A", config={}, status="Connected")
        self.db.put("connections", self.conn)

    def pr(self, number, key=None, authored=True, state="open", when=None):
        raw = dict(key=key or f"issue:org/repo:{number}", timestamp=when or self.now, title=f"PR {number}",
                   body="Discovery skips the user's own open pull request.", destination=f"org/repo#{number}",
                   account="me", authored=authored, owned=False, url="",
                   context=dict(repository="org/repo", number=number, state=state, is_pull_request=True))
        self.engine.ingest(self.conn, raw)
        return digest("gh", raw["key"])

    def discover(self, key):
        skip = dict(relevant=False, owned=False, title="Skip: own open PR", reason="Nothing to do", kind="pull_request")
        with patch("worker.run_agent", return_value=skip):
            self.engine.discover(key)
        return self.db.get("tasks", key)

    def test_discovery_cannot_skip_the_users_own_open_pull_request(self):
        task = self.discover(self.pr(40))
        self.assertEqual(task["status"], "queued")
        self.assertEqual(task["destination"], "org/repo#40")
        self.assertIn("still open", task["reason"])
        # Someone else's PR, a comment on the user's PR and a closed PR follow discovery's answer.
        for other in (self.pr(41, authored=False), self.pr(40, key="comment:org/repo:9"), self.pr(42, state="closed")):
            ticket = self.discover(other)
            self.assertTrue(ticket is None or ticket["declined"])

    def test_an_open_task_on_the_pull_request_already_covers_it(self):
        self.engine.new_task("Verify and merge #43", "A", destination="org/repo#43", status="queued")
        self.assertIsNone(self.discover(self.pr(43)))
        self.engine.new_task("Merge #44", "A", destination="https://github.com/org/repo/pull/44", status="review")
        self.assertIsNone(self.discover(self.pr(44)))

    def test_finished_tasks_on_open_pull_requests_come_back_as_questions(self):
        done = self.discover(self.pr(14))
        done.update(status="done", result="Posted a comment saying it will close")
        self.db.put("tasks", done)
        closed = self.discover(self.pr(15))
        closed.update(status="closed")
        self.db.put("tasks", closed)
        merged = self.discover(self.pr(16))
        merged.update(status="done")
        self.db.put("tasks", merged)
        self.pr(16, key="comment:org/repo:5", state="closed", when=self.now + 5)
        cleaned = self.discover(self.pr(18))
        cleaned.update(status="closed", reason=Engine.LEGACY_OWN_PULL_REASON, result="Waiting to verify")
        self.db.put("tasks", cleaned)
        proposed = self.discover(self.pr(19))
        proposed.update(status="done")
        self.db.put("tasks", proposed)
        self.engine.new_task("Merge #19", "A", destination="https://github.com/org/repo/pull/19", status="review")
        unseen = self.pr(17)
        self.db.put("events", dict(self.db.get("events", unseen), state="ignored", next=self.now + 9999))

        self.engine.keep_own_pull_requests_open({"gh"})

        row = self.db.get("tasks", done["id"])
        self.assertEqual(row["status"], "question")
        self.assertIn("#14 is still open on GitHub", row["question"])
        self.assertEqual(row["question_context"], "Posted a comment saying it will close")
        self.assertEqual(self.db.get("tasks", closed["id"])["status"], "closed")
        self.assertEqual(self.db.get("tasks", merged["id"])["status"], "done")
        # A task an earlier build closed for being the user's own PR comes back; a merge proposal covers #19.
        revived = self.db.get("tasks", cleaned["id"])
        self.assertEqual(revived["status"], "question")
        self.assertEqual(revived["question_context"], "Waiting to verify")
        self.assertEqual(self.db.get("tasks", proposed["id"])["status"], "done")
        self.assertEqual(self.db.get("events", unseen)["state"], "new")
        self.assertEqual(self.discover(unseen)["status"], "queued")
        # Another check leaves the waiting question as it is.
        version = self.db.get("tasks", done["id"])["version"]
        self.engine.keep_own_pull_requests_open({"gh"})
        self.assertEqual(self.db.get("tasks", done["id"])["version"], version)


class FinishedSourceTests(unittest.TestCase):
    """Open tasks close when their GitHub item closes after they began. See docs/specs/task-workflow.md."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.now = 1_800_000_000
        self.engine = Engine(self.directory.name, lambda: self.now)
        self.addCleanup(self.engine.close)
        self.db = self.engine.db
        self.engine.add_project("A", "")

    def github(self, key, state, when, **context):
        self.db.put("events", dict(id=key, connection="gh", project="A", state="handled", raw=dict(
            key=key, timestamp=when, title="PR", body="", destination="org/repo#7", account="me",
            authored=True, owned=False, context=dict(repository="org/repo", number=7, state=state,
                                                     is_pull_request=True, **context))))

    def task(self, status="question", **fields):
        return self.engine.new_task("Get #7 reviewed", "A", destination="org/repo#7", source="github",
                                    status=status, question="Who should review it?", **fields)

    def test_merged_pr_closes_open_tasks_with_a_reason(self):
        waiting, failed = self.task(), self.task(status="failed")
        self.github("e1", "open", self.now - 5)
        self.github("e2", "closed", self.now + 60, closed_at=self.now + 50, merged=True)
        self.engine.close_finished_sources()
        for t in (waiting, failed):
            row = self.db.get("tasks", t["id"])
            self.assertEqual(row["status"], "closed")
            self.assertEqual(row["question"], "")
            self.assertIn("merged on GitHub", row["reason"])

    def test_reopened_running_and_older_closures_are_left_alone(self):
        self.github("e1", "closed", self.now - 100, closed_at=self.now - 100)
        made_for_closed = self.task()
        self.engine.close_finished_sources()
        self.assertEqual(self.db.get("tasks", made_for_closed["id"])["status"], "question")

        running = self.task(status="working")
        self.github("e2", "closed", self.now + 10, closed_at=self.now + 10)
        self.engine.close_finished_sources()
        self.assertEqual(self.db.get("tasks", running["id"])["status"], "working")
        self.assertEqual(self.db.get("tasks", made_for_closed["id"])["status"], "closed")

        reopened = self.task()
        self.github("e3", "open", self.now + 20)
        self.engine.close_finished_sources()
        self.assertEqual(self.db.get("tasks", reopened["id"])["status"], "question")

    def test_steps_close_with_their_parents_item(self):
        parent = self.task(status="closed")
        step = self.engine.new_task("Rerun CodeRabbit on #7", "A", status="question", question="Post it?",
                                    parent=parent["id"], depth=1)
        unrelated = self.engine.new_task("Something else", "A", status="question", question="?")
        self.github("e1", "closed", self.now + 10, closed_at=self.now + 10)
        self.engine.close_finished_sources()
        self.assertEqual(self.db.get("tasks", step["id"])["status"], "closed")
        self.assertEqual(self.db.get("tasks", unrelated["id"])["status"], "question")

    def test_runs_that_lost_the_app_files_are_retried_on_restart(self):
        lost = self.task(status="failed", result="[Errno 2] No such file or directory: "
                         "'/tmp/w/build/MeMyselfAI.app/Contents/Resources/skills/task-interaction/SKILL.md'")
        other = self.task(status="failed", result="The CLI exited with status 1.")
        self.engine.close()
        restarted = Engine(self.directory.name, lambda: self.now)
        self.addCleanup(restarted.close)
        self.assertEqual(restarted.db.get("tasks", lost["id"])["status"], "queued")
        self.assertEqual(restarted.db.get("tasks", other["id"])["status"], "failed")
