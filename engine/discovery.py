"""Deciding what an event asks for, and turning it into tasks and follow-ups."""

import json

import bugflow
import connectors
import google_workspace
import inbox
import selfcheck
import worker
import workspace_bridge

from .common import BUSY, TERMINAL, digest, own_open_pull_request, unpromoted


class Discovery:
    @staticmethod
    def related_evidence(task, parent, children, siblings):
        def completed(rows):
            return [dict(id=r["id"], title=r["title"], result=r["result"][:3000])
                    for r in rows if r["id"] != task["id"] and r.get("depth") and r["status"] == "done"]

        return dict(children=completed(children), siblings=completed(siblings),
                    parent_answers=[{k: str(v)[:1500] for k, v in entry.items()}
                                    for entry in parent["feedback"][-3:]] if parent else [],
                    parent_result=parent["result"][:3000] if parent and parent["status"] == "done" else "")

    @staticmethod
    def calendar_account(task, connection, calendars):
        """The user's choice, else the account the event came from, else the only one."""
        if task.get("calendar_choice") in calendars:
            return task["calendar_choice"]
        address = (connection or {}).get("identity")
        if address and address in calendars:
            return address
        return next(iter(calendars)) if len(calendars) == 1 else None

    def calendar_preview(self, task, event, details):
        calendars = self.calendars()
        origin = self.db.get("connections", event["connection"]) if event else {}
        address = self.calendar_account(task, origin, calendars)
        if not address:
            prompt = (
                ("Which Google calendar account should receive this event? " + ", ".join(calendars))
                if calendars
                else "Connect a Google account with Calendar access, then retry this event."
            )
            decision = self.decision(task, prompt)
            return {
                **decision,
                "status": "question",
                "question": decision.get("question") or prompt,
                "calendar_details": details,
                "calendar_question": True,
                "answer_choices": self.calendar_answers(calendars),
            }
        body = google_workspace.calendar_payload(
            task["id"], details["title"], details["start"], details["end"]
        )
        if calendars[address].get("workspace_profile"):
            body = workspace_bridge.calendar_payload(body)
        return dict(
            status="review",
            operation="calendar_event",
            kind="calendar",
            google=calendars[address]["id"],
            account=address,
            destination="Primary calendar",
            draft=json.dumps(body, ensure_ascii=False, indent=2),
            calendar_payload=body,
            calendar_question=False,
            calendar_details=details,
            reason="Review the deadline event.",
            complete_after_send=True,
        )

    def discover(self, key, report=""):
        with self.event_locks[int(key[:4], 16) % len(self.event_locks)]:
            return self.classify(key, report)

    def classify(self, key, report):
        e = self.claim_event(key, report)
        if not e:
            return
        try:
            projects = self.db.rows("projects")
            source = self.db.get("connections", e["connection"])
            if source and source["kind"] == "github" and not e["project"]:
                e["project"] = self.project_of_repository(source["config"]["repository"].casefold(), projects)
            out = self.judge_event(e, source, projects, report)
            checkouts = self.checkouts_for_event(e, source, out)
            with self.db.atomic():
                self.record_judgement(e, out, checkouts, [p["name"] for p in projects])
        except Exception as exc:
            if isinstance(exc, worker.WorkerStopped):
                return  # the event is read again on restart
            self.record_failed_discovery(e, exc)
            if report:
                raise

    def claim_event(self, key, report):
        """Mark an event as being judged. None when it needs no judgement now."""
        with self.db.atomic():
            e = self.db.get("events", key)
            if not e or e["state"] == "working" or (not report and e["state"] not in {"new", "ignored"}):
                return None
            if self.scope.matches(e):
                return None
            closed = (self.db.get("tasks", key) or {}).get("status") == "closed"
            e["state"] = "handled" if closed else "working"
            self.db.put("events", e)
            return None if closed else e

    def project_of_repository(self, repo, projects):
        """The one named project a GitHub repository belongs to, else ""."""
        matches = self.most_specific([
            p["name"]
            for p in projects
            if not p.get("global")
            and (any(bugflow.checkout_repository(path) == repo for path in self.project_paths(p))
                 or "github.com/" + repo in self.project_origins(p))
        ], projects)
        return matches[0] if len(matches) == 1 else ""

    def judge_event(self, e, source, projects, report):
        """What the event asks for: known without an agent, else as the discovery agent answers."""
        r = e["raw"]
        out = self.known_judgement(e) or self.infer(
            "discovery", self.discovery_payload(e, source, projects, report), e["project"], e["id"])
        if (not out.get("relevant") and not out.get("owned") and own_open_pull_request(r)
                and not self.open_task_for(r["destination"])):
            # The user's own open PR stays on the board until merged or closed (US-45).
            out = dict(out, relevant=True, owned=False, reason=(
                "Your own pull request is still open, so it stays here until it is merged or closed. "
                + (out.get("reason") or "")).strip())
        if (out.get("relevant") and not out.get("owned") and not report and not e.get("user_requested")
                and self.answered_in_thread(e)):
            # That message has its own discovery, so a second task would answer it twice. Promises stay.
            out = dict(out, relevant=False, reason="A newer message in this thread is handled on its own. "
                       + (out.get("reason") or ""))
        return out

    def known_judgement(self, e):
        if self.previously_sent(e):
            return dict(owned=False, relevant=False, reason="Already delivered by this app")
        if e["raw"].get("owned"):
            return dict(owned=True, relevant=False, reason="Another person owns this work.")
        if bot := self.bot_comment(e["raw"]):
            return dict(owned=False, relevant=False,
                        reason=f"Automated comment by {bot}. The pull request or issue is judged from its own activity.")
        return None

    def discovery_payload(self, e, source, projects, report):
        return dict(
            event=e["raw"],
            thread=self.thread_context(e),
            miss_report=report,
            user_requested=e.get("user_requested", False),
            now=self.now(),
            projects=[p["name"] for p in projects],
            project_groups={
                p["name"]: p.get("parent") or self.global_project
                for p in projects
                if not p.get("global")
            },
            global_scope=self.global_project,
            source=source["label"] if source else "",
        )

    def checkouts_for_event(self, e, source, out):
        """Local checkouts of the GitHub repository a relevant event without a project comes from."""
        if (not out.get("relevant") or not source or source["kind"] != "github" or source.get("unavailable")
                or e["project"] not in {"", self.global_project} or self.scope.matches(e)):
            return []
        try:
            return self.repository_candidates({"project": self.global_project}, source)
        except bugflow.CheckoutAccessError:
            return []  # Preparation can ask for access if the task needs this folder.

    def record_judgement(self, e, out, checkouts, project_names):
        """Called in the transaction that stores what a judgement means for the event and its task."""
        key = e["id"]
        if self.db.get("events", key)["generation"] != e["generation"]:
            return
        c = self.db.get("connections", e["connection"])
        if not c or c.get("unavailable"):
            return
        t = self.db.get("tasks", key)
        self.assign_event_project(e, t, out.get("project"), project_names)
        closed = bool(t and t["status"] == "closed")
        if closed or self.scope.matches(e):
            e["state"] = "handled" if closed else "new"
            self.db.put("events", e)
            return
        wanted = out.get("relevant") or out.get("owned")
        if wanted and (not t or unpromoted(t)):
            self.promote_event(e, c, t, out, checkouts)
        elif t:
            self.retire_unwanted_task(e, t, out)
        self.record_commitments(e, out)
        e["state"] = "handled" if wanted else "ignored"
        e["next"] = self.now() + 4 * 3600
        e.pop("discovery_failed", None)
        self.db.put("events", e)
        self.db.log("Discovery", out.get("reason", "Reviewed source"), e["project"], key)

    def assign_event_project(self, e, t, suggested, project_names):
        """A started task keeps its project. Otherwise the event keeps its own, or gets the suggested one."""
        if t and not unpromoted(t):
            e["project"] = t["project"]
        elif not e["project"]:
            e["project"] = suggested if suggested in project_names else self.global_project

    def promote_event(self, e, c, t, out, checkouts):
        """Move the event's ticket out of the backlog, or make its task when it has none."""
        r = e["raw"]
        if len(checkouts) == 1 and not self.scope.path(checkouts[0]):
            e["project"] = self.checkout_project(c, checkouts[0])
        fields = dict(
            source=r.get("context", {}).get("google_service") or c["kind"],
            event=e["id"],
            url=r.get("url", ""),
            kind=out.get("kind") or "task",
            reason=out.get("reason", ""),
            account=r["account"],
            destination=r["destination"],
            status="skipped" if out.get("owned") else "queued",
        )
        if out.get("priority") and (t or {}).get("priority_by") != "user":
            fields.update(priority=out["priority"], priority_by="inspector")
        title = out.get("title") or r["title"]
        if t:
            t.update(fields, title=title, project=e["project"], body=r["body"], declined=False,
                     surfaced_reason=fields["reason"])
            self.save(t, "Someone else is handling this" if out.get("owned") else "Promoted to Todo")
        else:
            self.new_task(title, e["project"], r["body"], id=e["id"], **fields)

    def retire_unwanted_task(self, e, t, out):
        """Decline a ticket with nothing to do, or skip a started task that someone else handles now."""
        if t["status"] == "backlog":
            t.update(status="skipped", declined=True, project=e["project"],
                     reason=out.get("reason") or "Nothing to do here.")
            self.save(t, "Not promoted: " + t["reason"])
        elif out.get("owned") and t["status"] not in BUSY | TERMINAL:
            t.update(status="skipped", draft="")
            self.save(t, out.get("reason") or "Someone else is handling this")

    def record_commitments(self, e, out):
        """Schedule the event's deadline. From the user's own message, keep its writing style and its promises."""
        key, r = e["id"], e["raw"]
        if r.get("authored"):
            self.skill("style", out.get("style") or "", False, "Previously authored content")
            self.followups(key, e["project"], out.get("commitments", []), r["destination"])
        elif (out.get("relevant") and not (r.get("owned") or out.get("owned"))
                and r.get("context", {}).get("google_service") != "Calendar"):
            self.schedule_deadline(key, e["project"], key, out.get("title") or r["title"], out.get("deadline"))

    def record_failed_discovery(self, e, exc):
        with self.db.atomic():
            latest = self.db.get("events", e["id"])
            if latest and latest["generation"] == e["generation"]:
                e.update(state="ignored", next=self.now() + 300, discovery_failed=True)
                self.db.put("events", e)
            self.db.log("Discovery failed", str(exc), e["project"], e["id"])

    @staticmethod
    def bot_comment(raw):
        """The bot login of a GitHub comment written by an app account, else "". See task-workflow.md."""
        author = str((raw.get("context") or {}).get("author") or "")
        return author if raw.get("key", "").startswith("comment:") and author.endswith("[bot]") else ""

    def previously_sent(self, e):
        if not e["raw"].get("authored"):
            return False
        receipt = connectors.authored_receipt(e["raw"])
        return bool(
            receipt
            and any(
                r.get("receipt") == receipt and r.get("connection") == e["connection"]
                for t in self.db.rows("tasks")
                for r in t["receipts"]
            )
        )

    @staticmethod
    def same_thread(e, other):
        if e["connection"] != other["connection"]:
            return False
        raw, candidate = e["raw"], other["raw"]
        a, b = raw.get("context", {}), candidate.get("context", {})
        if a.get("thread") and b.get("thread"):
            return a["thread"] == b["thread"]
        if candidate.get("destination") != raw.get("destination"):
            return False
        if "subject" in a:
            return a["subject"].removeprefix("Re: ") == b.get("subject", "").removeprefix("Re: ")
        return True

    def answered_in_thread(self, e):
        """Whether another person wrote a newer message, which may need work, after this message of the user.
        See "One question makes one task" in task-workflow.md."""
        raw = e["raw"]
        if not raw.get("authored") or not raw.get("context", {}).get("thread"):
            return False
        return any(
            x["raw"]["timestamp"] > raw["timestamp"] and not x["raw"].get("authored") and self.same_thread(e, x)
            and (x["state"] != "ignored" or x.get("discovery_failed")) and not self.scope.matches(x)
            for x in self.db.rows("events") if x["id"] != e["id"])

    def thread_context(self, e):
        records = sorted(
            (x["raw"] for x in self.db.rows("events") if x["id"] != e["id"]
             and self.same_thread(e, x) and not self.scope.matches(x)),
            key=lambda x: x["timestamp"],
            reverse=True,
        )
        return [
            dict(title=r["title"], body=r["body"][:1500], author=r.get("context", {}).get("author", ""))
            for r in records[:12]
        ]

    def followups(self, parent, project, promises, destination):
        for promise in promises or []:
            title = str(promise.get("title", "")).strip()
            if not title:
                continue
            key = digest(parent, title.casefold())
            if not self.db.get("tasks", key):
                self.new_commitment(key, parent, project, title, promise.get("due"), destination)

    def new_commitment(self, key, parent, project, title, due, destination):
        """A task to keep a promise, linked to the event its parent came from."""
        origin = self.db.get("tasks", parent) or {}
        event = self.db.get("events", origin.get("event") or parent)
        event_id = event["id"] if event else ""
        c = self.db.get("connections", event["connection"]) if event else None
        self.new_task(
            title,
            project,
            f"Fulfill the commitment to {destination}: {title}",
            id=key,
            parent=parent,
            event=event_id,
            source=c["kind"] if c else "Local",
            account=event["raw"]["account"] if event else "",
            kind="commitment",
            status="scheduled" if due and due > self.now() else "queued",
            due=due or 0,
            destination=destination,
        )
        self.schedule_deadline(key, project, event_id, title, due)

    def schedule_deadline(self, parent, project, event_id, title, due):
        if type(due) not in (float, int) or not self.now() < due < 253402299899 or not self.calendars():
            return
        key = digest(parent, "calendar")
        if not self.db.get("tasks", key):
            self.new_task(
                "Calendar · " + title,
                project,
                "Schedule the deadline on the primary calendar.",
                id=key,
                parent=parent,
                event=event_id,
                kind="calendar",
                calendar_details=dict(title=title, start=due, end=due + 900),
            )

    def process(self, key):
        t = self.claim_task(key)
        if not t:
            return
        version = t["version"]
        try:
            outcome = self.prepare_by_kind(t)
            with self.db.atomic():
                if not self.record_preparation(t, version, outcome):
                    return
        except Exception as exc:
            self.presentation.pop(key, None)
            if isinstance(exc, worker.WorkerStopped):
                return  # the app is quitting; the task stays working and is queued again on restart
            self.record_failed_preparation(key, version, exc)
        self.wake.set()

    def claim_task(self, key):
        """Mark a due task as working. None when it is not to be prepared now."""
        with self.db.atomic():
            t = self.db.get("tasks", key)
            if not t or t["status"] not in {"queued", "scheduled"} or t.get("due", 0) > self.now():
                return None
            if not self.owns("task:" + key):
                return None
            if self.scope.task(t):
                self.save(t, "Paused by the workspace ignore list")
                return None
            here = self.instances.me()["platform"]
            if not self.platform_fits(t, {"platform": here}):
                # No fitting instance took it in time: run here and note what stays unverified.
                t.update(verification_unavailable=t["needs_platform"], needs_platform="")
            t.update(status="working", local_commands_available=True)
            t.pop("related_snapshot", None)
            self.end_wait(t)
            self.save(t, "Agent picked up task")
            return t

    def prepare_by_kind(self, t):
        """The update for the task. For a self check, its raw results, which record_preparation stores."""
        prepare = {
            "self_check": lambda t: selfcheck.run(),
            "app_finding": lambda t: selfcheck.prepare_finding(self, t),
            "report": self.recover,
            "merge": self.prepare_merge,
            "style": self.prepare_style,
        }.get(t.get("special"), self.prepare)
        return prepare(t)

    def prepare_style(self, t):
        response = self.infer(
            "style", {"feedback": t["body"], "clarifications": t["feedback"]}, t["project"], t["id"]
        )
        with self.db.atomic():
            self.require_current_task(t)
            self.skill("style", response["body"], False, t["body"])
        if response.get("question"):
            return self.decision(t, response["question"])
        return dict(
            status="done",
            result="Style suggestion ready for review."
            if response["body"]
            else "No reusable writing preference was identified.",
        )

    def record_preparation(self, t, version, outcome):
        """Called in the transaction that stores a finished preparation. False when its result is out of date."""
        key = t["id"]
        latest = self.db.get("tasks", key)
        if latest["version"] != version:
            return False
        if not self.owns("task:" + key):
            self.db.log("Result discarded", "Another instance owns this task now.", t["project"], key)
            return False
        update = selfcheck.record_results(self, t, outcome) if t.get("special") == "self_check" else outcome
        latest.update(self.staged(latest, update))
        for spent in ("agent_retries", "budget_continuations", "earlier_command_results", "failure_retries"):
            latest.pop(spent, None)
        shown = self.presentation.pop(key, {})
        latest.update(ask=shown.get("ask", ""), summary=shown.get("summary", ""),
                      agent_options=shown.get("options", []))
        # The agent needs the user again, so a snooze ends; a finished result waits to be read.
        latest.pop("snoozed_until", None)
        latest.pop("undo", None)
        latest["unread"] = latest["status"] == "done"
        self.save(latest, latest.get("question") or latest.get("reason") or latest["status"])
        if latest["status"] == "question" and latest.get("repository_question"):
            # A registration may have changed while the decision agent was running.
            self.repository_recheck.set()
        return True

    def record_failed_preparation(self, key, version, exc):
        with self.db.atomic():
            latest = self.db.get("tasks", key)
            if latest["version"] != version or not self.owns("task:" + key):
                return
            update = self.expected_stop(latest, exc) or self.automatic_retry(latest, exc)
            if update:
                latest.update(update)
            else:
                self.fail_preparation(latest, exc)
            self.save(latest, str(exc))

    @staticmethod
    def expected_stop(t, exc):
        """The update for a failure with a known next step, else None."""
        if isinstance(exc, bugflow.IssueClosed):
            return dict(status="closed", reason=str(exc), draft="", question="", decision_id="")
        if isinstance(exc, bugflow.CheckoutAccessError):
            return dict(status="question", question=str(exc), repository_question=True,
                        checkout_inaccessible=True, reason="Waiting for access to the registered checkout")
        if isinstance(exc, bugflow.BaseMoved) and not t.get("base_stale"):
            # One automatic pass to move the edits onto the new head; then it waits for a retry.
            return dict(status="queued", due=0, base_stale=True, result=str(exc),
                        reason="The default branch moved; preparing a replacement fix on its new head")
        return None

    def automatic_retry(self, t, exc):
        """The update that schedules another attempt, else None when none is left or none would help."""
        def retry(delay, reason, **counted):
            return dict(status="scheduled", due=self.now() + delay, **counted, result=str(exc), reason=reason)

        attempts = t.get("checkout_retries", 0)
        if isinstance(exc, worker.CheckoutTimeout) and attempts < 2:
            delay = (30, 120)[attempts]
            return retry(delay, f"Retrying checkout access in {delay} seconds", checkout_retries=attempts + 1)
        attempts = t.get("budget_continuations", 0)
        if isinstance(exc, worker.CommandBudgetSpent) and attempts < 2:
            # The agent wanted more commands than one attempt allows. Continue in a fresh attempt
            # that starts from what it has already observed, instead of waiting on a retry.
            carried = [dict(r, output=str(r.get("output", ""))[-3000:])
                       for r in t.get("earlier_command_results", []) + exc.results][-8:]
            return retry(5, f"Continuing with a fresh set of commands ({attempts + 1} of 2)",
                         budget_continuations=attempts + 1, earlier_command_results=carried)
        attempts = t.get("agent_retries", 0)
        if isinstance(exc, worker.AgentTimeout) and attempts < 2:
            delay = (30, 120)[attempts]
            return retry(delay, f"Retrying agent preparation in {delay} seconds", agent_retries=attempts + 1)
        attempts = t.get("failure_retries", 0)
        if attempts < len(inbox.RETRY_DELAYS) and getattr(exc, "agent_process", False):
            # The agent process itself failed, which can pass on its own: three spaced retries, then
            # Needs you. Failures only the user can resolve, such as an overlap, reach them at once.
            delay = inbox.RETRY_DELAYS[attempts]
            wait = {1800: "30 minutes", 7200: "2 hours"}.get(delay, "8 hours")
            return retry(delay, "Failed. Retrying on its own in " + wait, failure_retries=attempts + 1)
        return None

    @staticmethod
    def fail_preparation(t, exc):
        t.update(status="failed", result=str(exc))
        t.pop("snoozed_until", None)
        if isinstance(exc, (worker.AgentTimeout, worker.CheckoutTimeout)):
            t["reason"] = "Preparation timed out after two automatic retries"
        elif t.get("failure_retries"):
            t["reason"] = "Failed again after three automatic retries"
