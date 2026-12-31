"""The engine: its shared state, the scheduler loop and the settings every part reads."""

import concurrent.futures
import threading
import time

import agents
import app_mcp
import connectors
import inbox
import notifications
import orchestrator
import sync as instances
import vps_setup
import worker
import workscope
from context import Context
from prompts import guidance
from signin import SignIns
from store import Store
from suggestions import Suggestions

from .common import SOURCE_ROOT, MISSING_APP_FILE, SyncedSecrets, digest
from .actions import Actions
from .capacity import Capacity
from .checkouts import Checkouts
from .connection_actions import ConnectionActions
from .dashboard import Dashboard
from .delivery import Delivery
from .discovery import Discovery
from .evidence import Evidence
from .inference import Inference
from .overlaps import Overlaps
from .preparation import Preparation
from .project_actions import ProjectActions
from .projects import Projects
from .pull_requests import PullRequests
from .review import Review
from .setup import Setup
from .skills import Skills
from .sources import Sources
from .task_actions import TaskActions
from .tasks import Tasks
from .trust import Trust


class Engine(Projects, Skills, Dashboard, Tasks, Trust, Inference, Capacity, Checkouts, Sources, Discovery, Overlaps,
             Evidence, Preparation, Review, Delivery, Actions, TaskActions, ProjectActions, ConnectionActions, Setup,
             PullRequests):
    def __init__(self, root, clock=time.time):
        self.db = Store(root)
        # Pairing, the synced log and item ownership. See docs/specs/instances-and-sync.md.
        self.instances = instances.Sync(self.db, clock, secrets_api=SyncedSecrets())
        self.instances.package_hook = self.package
        self.instances.accept_hook = self.accept
        connectors.secret_listener = self.instances.record_secret
        self.signins = SignIns(self)
        self.suggestions = Suggestions(self)
        self.context = Context(self)
        self.now = clock
        self.wake = threading.Event()
        self.repository_recheck = threading.Event()
        self.repository_recheck.set()
        self.next_repository_probe = 0
        self.stop = threading.Event()
        self.jobs = {}
        self.event_locks = [threading.RLock() for _ in range(32)]
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=6, thread_name_prefix="task")
        self.sync_pool = concurrent.futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix="source")
        self.dispatch_lock = threading.RLock()
        self.absence = None
        self.recent_offers = {}
        self.unchanged = {}
        self.next_cleanup = clock() + 120
        self.origin_cache = {}
        self.next_github_share = 0
        self.clone_lock = threading.Lock()  # One clone at a time; a waiting caller then reuses the finished one.
        self.clone_failures = {}  # origin -> time before which a failed clone is not retried
        self.toolchain_lock = threading.Lock()  # One toolchain install at a time on this instance.
        self.next_balance = 0
        self.presentation = {}
        # The app MCP server. The HTTP service sets mcp_url once it listens.
        self.mcp_sessions = app_mcp.Sessions()
        self.mcp_tools = app_mcp.Tools(self)
        self.mcp_url = None
        self.agents = agents.Agents(root, self.settings)
        self.orchestrator = orchestrator.Orchestrator(self)
        # Posted by the desktop host. The service sets the sink only when one is attached. See dashboard.md#notifications.
        self.notifier = notifications.Notifier(self.db.root / "notifications.json",
                                               enabled=lambda: self.settings().get("notifications", True) is not False,
                                               clock=clock)
        # Guided setup and VPS setup over SSH. See docs/specs/guided-setup.md.
        self.vps = vps_setup.VpsSetup(self.instances, self.settings, self.db.log,
                                      SOURCE_ROOT, open_terminal=agents.open_in_terminal,
                                      on_done=self.remember_server)
        self.gh_login_cache = (float("-inf"), None)  # monotonic() can be under 120 s just after boot
        with self.db.atomic():
            self.upgrade_settings()
            self.global_project = self.initialize_projects()
            self.scope = workscope.WorkScope(self.db)
            self.upgrade_connections()
            for t in self.db.rows("tasks"):
                self.restore_task(t)
            for e in self.db.rows("events"):
                if e["state"] == "working":
                    e["state"] = "new"
                    self.db.put("events", e)
            self.apply_scope_to_tasks()
        self.write_markdown()
        self.legacy_questions = [
            (t["id"], t["version"]) for t in self.db.rows("tasks")
            if t["status"] == "question" and t.get("decision_id") and "answer_choices" not in t
            and not t.get("checkout_inaccessible")
        ]

    def upgrade_settings(self):
        settings = self.db.get("config", "settings")
        if not settings:
            self.db.put("config", {"id": "settings", "dry": True, "provider": worker.default_provider()})
            self.skill("workflow", guidance.BASE_SKILL, True, record=False)
        elif "provider" not in settings:
            settings.pop("model", None)
            settings["provider"] = worker.default_provider()
            self.db.put("config", settings)
            self.db.log("Settings upgraded", f"AI CLI: {settings['provider']}")

    def upgrade_connections(self):
        for connection in self.db.rows("connections"):
            if (
                connection.get("auth_method") == "slack"
                and connection.get("identity")
                and not self.db.get("connections", "slack-workspace:" + connection["identity"])
            ):
                self.signins.workspace(
                    connection["identity"],
                    connection.get("credential_key", connection["id"]),
                    connection["identity"],
                )
            if "project" in connection:
                del connection["project"]
                self.db.put("connections", connection)

    def restore_task(self, t):
        """Queue again what a restart interrupted, and what an earlier build of the app left undone."""
        if t["status"] in {"working", "sending"}:
            t["status"] = "uncertain" if t["status"] == "sending" else "queued"
            self.save(t, "Restored after restart")
        elif t["status"] == "failed" and MISSING_APP_FILE.search(t.get("result") or ""):
            t.update(status="queued", due=0, result="")
            self.save(t, "Retried after the app's files moved")
        elif self.unpublished_issue_work(t):
            # Earlier builds closed these as done without proposing a branch. The old
            # clone's base is stale, so redo the work from the current default branch.
            try:
                worker.set_aside_worktree(self.db.root / "worktrees", t["id"])
            except (OSError, worker.WorkerError) as exc:
                self.db.log("Worktree kept", str(exc), t["project"], t["id"])
                return
            t.update(status="queued", due=0, result="", worktree="", changes=[], partial_changes=False,
                     changes_base=None, base_moved=None)
            self.save(t, "Reopened: edits for this open issue were never proposed")

    def settings(self):
        return self.db.get("config", "settings")

    def start(self):
        self.thread = threading.Thread(target=self.loop, daemon=True, name="scheduler")
        self.thread.start()
        self.instances.on_change = self.instances.wake.set
        self.instances.start(capacity=self.capacity, idle=self.idle, changed=self.wake.set)

    def close(self):
        if connectors.secret_listener == self.instances.record_secret:
            connectors.secret_listener = None
        self.instances.close()
        self.orchestrator.close()
        self.signins.close()
        self.stop.set()
        self.wake.set()
        if hasattr(self, "thread"):
            self.thread.join(2)
        self.pool.shutdown(wait=True, cancel_futures=True)
        self.sync_pool.shutdown(wait=True, cancel_futures=True)
        self.db.conn.close()

    def loop(self):
        while not self.stop.is_set():
            try:
                self.tick()
            except Exception as exc:
                self.db.log("Scheduler error", str(exc))
            self.wake.wait(1)
            self.wake.clear()

    def tick(self):
        self.collect_finished_jobs()
        now = self.now()
        # Only the owner of an item works on it: see the ownership protocol in instances-and-sync.md.
        purpose = self.orchestrator.due(now) if self.owns(instances.ORCHESTRATOR) else None
        if purpose:
            self.submit_job("orchestrator", self.orchestrator.run, purpose, self.sync_pool)
        events = self.rows_unless_changed("events")
        self.close_finished_sources(events)
        tasks = self.rows_unless_changed("tasks")
        self.start_repository_checks(tasks, now)
        self.context.due()
        if now >= self.next_cleanup:
            self.next_cleanup = now + 86400
            self.submit_job("storage-cleanup", self.clean_storage, None, self.sync_pool)
        if self.suggestions.next_scan <= now:
            self.submit_job("activity-suggestions", self.suggestions.run, None, self.pool)
        owned = self.start_source_reads(now)
        self.start_requested_dispatches(owned)
        if now >= self.next_balance:
            self.next_balance = now + 5
            self.balance()
            if self.instances.peers() or any(p.get("removed") for p in self.db.rows("peers")):
                self.submit_job("takeover", lambda _: self.auto_takeover(), None, self.sync_pool)
        waits = self.settle_overlaps(tasks, events, now)
        self.start_task_work(self.rows_unless_changed("tasks"), waits, now)
        self.start_discovery(events, owned, now)
        if self.legacy_questions and "format-question" not in self.jobs:
            self.submit_job("format-question", self.format_existing_question, self.legacy_questions.pop(), self.pool)
        try:
            self.notifier.check(tasks)
        except Exception as exc:
            self.db.log("Notifications", f"Could not post a notification: {exc}")

    def submit_job(self, key, fn, arg, pool):
        """Run fn(arg) in a pool unless the job with this key still runs."""
        if key not in self.jobs:
            self.jobs[key] = pool.submit(fn, arg)

    def collect_finished_jobs(self):
        for key, job in list(self.jobs.items()):
            if job.done():
                del self.jobs[key]
                try:
                    job.result()
                except Exception as exc:
                    kind, _, item = key.partition(":")
                    self.db.log("Job failed", str(exc), task=item if kind in {"task", "send", "discover"} else "")

    def start_repository_checks(self, tasks, now):
        probe_due = now >= self.next_repository_probe and any(
            t["status"] == "question" and (t.get("checkout_inaccessible") or t.get("repository_question")) for t in tasks)
        if (self.repository_recheck.is_set() or probe_due) and "repository-checks" not in self.jobs:
            self.repository_recheck.clear()
            self.next_repository_probe = now + 60
            self.jobs["repository-checks"] = self.pool.submit(self.resume_repository_questions)

    def start_source_reads(self, now):
        """Read each connection that is due. Returns the ids of the connections this instance owns."""
        owned = set()
        for c in self.db.rows("connections"):
            if not self.owns("connection:" + c["id"]):
                continue
            owned.add(c["id"])
            if not c.get("unavailable") and c.get("next", 0) <= now and not self.scope.connection(c):
                self.submit_job("sync:" + c["id"], self.sync, c, self.sync_pool)
        return owned

    def start_requested_dispatches(self, owned):
        for request in self.db.rows("dispatch_requests"):
            if not request.get("done") and request.get("connection") in owned:
                self.submit_job("dispatch:" + request["id"], self.mcp_tools.fulfil, request["id"], self.pool)

    def start_task_work(self, tasks, waits, now):
        """Start agents while slots are free, and send what is approved or may go out alone."""
        running, slots, absent = self.running_tasks(), self.slots(), self.absent()
        # At most the slot count at once; nothing new while preparing for sleep or stop.
        free = 0 if absent else slots - running
        by_id = {t["id"]: t for t in tasks}
        steps = {}
        for row in tasks:
            if row.get("depth"):
                steps.setdefault((row["project"], row["parent"]), []).append(row)
        ranks = inbox.project_ranks(self.db.rows("projects"))
        # Agent reviews first, since they finish started work. Then the user's order decides who starts when there
        # are more tasks than slots. See ticket-board.md#priority and inbox-experience.md.
        for t in sorted(tasks, key=lambda t: (t["status"] != "reviewing", *inbox.importance(t, ranks, now))):
            if t["status"] not in {"question", "queued", "scheduled", "reviewing", "review"}:
                continue
            # Only the owner of an item works on it: see the ownership protocol in instances-and-sync.md.
            if not self.owns("task:" + t["id"]):
                continue
            self.requeue_on_new_evidence(t, by_id, steps)
            if free > 0 and t["id"] not in waits and self.start_agent(t, now):
                free -= 1
            self.start_send(t)

    def requeue_on_new_evidence(self, t, by_id, steps):
        """Only a question related results could settle is prepared again for them; one for the user waits.
        See "Resuming preparation when local evidence is available" in task-execution.md."""
        if t["status"] != "question" or not t.get("related_snapshot") or not t.get("awaits_evidence"):
            return
        parent = by_id.get(t.get("parent")) if t.get("depth") else None
        siblings = steps.get((t["project"], t.get("parent")), []) if parent else []
        evidence = self.related_evidence(t, parent, steps.get((t["project"], t["id"]), []), siblings)
        if digest(evidence) == t["related_snapshot"]:
            return
        with self.db.atomic():
            if self.db.get("tasks", t["id"])["version"] != t["version"]:
                return
            t.update(status="queued", due=0, decision_id="", related_snapshot="")
            self.save(t, "New evidence from a related task")

    def start_agent(self, t, now):
        """Start preparation or agent review of a task that is due. Returns whether a job started."""
        work = {"queued": self.process, "scheduled": self.process, "reviewing": self.check_work}.get(t["status"])
        if not work or t.get("due", 0) > now or "task:" + t["id"] in self.jobs:
            return False
        if t["status"] != "reviewing" and self.waiting_for_platform(t):
            return False
        self.submit_job("task:" + t["id"], work, t["id"], self.pool)
        return True

    def start_send(self, t):
        if t["status"] != "review":
            return
        if t.get("approved_version") == t["version"]:
            self.submit_job("send:" + t["id"], self.approved_send, (t["id"], t["version"]), self.sync_pool)
        elif self.auto(t):
            self.submit_job("send:" + t["id"], self.autosend, (t["id"], t["version"]), self.sync_pool)

    def start_discovery(self, events, owned, now):
        for e in events:
            if (e.get("connection") and e["connection"] not in owned) or self.scope.matches(e):
                continue
            # An unchanged closed item judged irrelevant stays judged; a failed judgement retries.
            # See task-workflow.md.
            closed = ((e.get("raw") or {}).get("context") or {}).get("state") == "closed"
            recheck = (e["state"] == "ignored" and e.get("next", 0) <= now
                       and (not closed or e.get("discovery_failed")))
            if e["state"] == "new" or recheck:
                self.submit_job("discover:" + e["id"], self.discover, e["id"], self.pool)
