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

    def calendar_preview(self, task, event, details):
        calendars = self.calendars()
        origin = self.db.get("connections", event["connection"]) if event else {}
        address = (origin or {}).get("identity")
        if address not in calendars:
            address = None
        if task.get("calendar_choice") in calendars:
            address = task["calendar_choice"]
        if not address and len(calendars) == 1:
            address = next(iter(calendars))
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
        with self.db.atomic():
            e = self.db.get("events", key)
            if not e or e["state"] == "working" or (not report and e["state"] not in {"new", "ignored"}):
                return
            if self.scope.matches(e):
                return
            if (self.db.get("tasks", key) or {}).get("status") == "closed":
                e["state"] = "handled"
                self.db.put("events", e)
                return
            e["state"] = "working"
            self.db.put("events", e)
        r = e["raw"]
        try:
            projects = self.db.rows("projects")
            project_names = [p["name"] for p in projects]
            source = self.db.get("connections", e["connection"])
            if source and source["kind"] == "github" and not e["project"]:
                repo = source["config"]["repository"].casefold()
                matches = [
                    p["name"]
                    for p in projects
                    if not p.get("global")
                    and (any(bugflow.checkout_repository(path) == repo for path in self.project_paths(p))
                         or "github.com/" + repo in self.project_origins(p))
                ]
                parents = {p["name"]: p.get("parent") for p in projects}
                broader = {parent for name in matches for parent in self.ancestors(name, parents)}
                matches = [name for name in matches if name not in broader]
                if len(matches) == 1:
                    e["project"] = matches[0]
            if self.previously_sent(e):
                out = dict(owned=False, relevant=False, reason="Already delivered by this app")
            elif r.get("owned"):
                out = dict(owned=True, relevant=False, reason="Another person owns this work.")
            elif bot := self.bot_comment(r):
                out = dict(owned=False, relevant=False,
                           reason=f"Automated comment by {bot}. The pull request or issue is judged from its own activity.")
            else:
                out = self.infer(
                    "discovery",
                    dict(
                        event=r,
                        thread=self.thread_context(e),
                        miss_report=report,
                        user_requested=e.get("user_requested", False),
                        now=self.now(),
                        projects=project_names,
                        project_groups={
                            p["name"]: p.get("parent") or self.global_project
                            for p in projects
                            if not p.get("global")
                        },
                        global_scope=self.global_project,
                        source=source["label"] if source else "",
                    ),
                    e["project"],
                    key,
                )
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
            inferred_paths = []
            if (out.get("relevant") and source and source["kind"] == "github" and not source.get("unavailable")
                    and e["project"] in {"", self.global_project} and not self.scope.matches(e)):
                try:
                    inferred_paths = self.repository_candidates({"project": self.global_project}, source)
                except bugflow.CheckoutAccessError:
                    pass  # Preparation can ask for access if the task needs this folder.
            with self.db.atomic():
                if self.db.get("events", key)["generation"] != e["generation"]:
                    return
                c = self.db.get("connections", e["connection"])
                if not c or c.get("unavailable"):
                    return
                t = self.db.get("tasks", key)
                waiting = bool(t and unpromoted(t))
                if t and not waiting:
                    e["project"] = t["project"]
                elif not e["project"]:
                    suggested = out.get("project")
                    e["project"] = suggested if suggested in project_names else self.global_project
                if self.scope.matches(e) or (t and t["status"] == "closed"):
                    e["state"] = "handled" if t and t["status"] == "closed" else "new"
                    self.db.put("events", e)
                    return
                if (not t or waiting) and (out.get("relevant") or out.get("owned")):
                    if len(inferred_paths) == 1 and not self.scope.path(inferred_paths[0]):
                        e["project"] = self.checkout_project(c, inferred_paths[0])
                    fields = dict(
                        source=r.get("context", {}).get("google_service") or c["kind"],
                        event=key,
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
                        self.new_task(title, e["project"], r["body"], id=key, **fields)
                elif waiting and t["status"] == "backlog":
                    t.update(status="skipped", declined=True, project=e["project"],
                             reason=out.get("reason") or "Nothing to do here.")
                    self.save(t, "Not promoted: " + t["reason"])
                elif t and out.get("owned") and t["status"] not in BUSY | TERMINAL:
                    t.update(status="skipped", draft="")
                    self.save(t, out.get("reason") or "Someone else is handling this")
                if (
                    out.get("relevant")
                    and not (r.get("owned") or out.get("owned"))
                    and not r.get("authored")
                    and r.get("context", {}).get("google_service") != "Calendar"
                ):
                    self.schedule_deadline(
                        key, e["project"], key, out.get("title") or r["title"], out.get("deadline")
                    )
                if r.get("authored"):
                    self.skill("style", out.get("style") or "", False, "Previously authored content")
                    self.followups(key, e["project"], out.get("commitments", []), r["destination"])
                e["state"] = "handled" if (out.get("relevant") or out.get("owned")) else "ignored"
                e["next"] = self.now() + 4 * 3600
                e.pop("discovery_failed", None)
                self.db.put("events", e)
                self.db.log("Discovery", out.get("reason", "Reviewed source"), e["project"], key)
        except Exception as exc:
            if isinstance(exc, worker.WorkerStopped):
                return  # the event is read again on restart
            with self.db.atomic():
                latest = self.db.get("events", key)
                if latest and latest["generation"] == e["generation"]:
                    e.update(state="ignored", next=self.now() + 300, discovery_failed=True)
                    self.db.put("events", e)
                self.db.log("Discovery failed", str(exc), e["project"], key)
            if report:
                raise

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
                due = promise.get("due")
                origin = self.db.get("tasks", parent) or {}
                event_id = origin.get("event") or parent
                event = self.db.get("events", event_id)
                c = self.db.get("connections", event["connection"]) if event else None
                self.new_task(
                    title,
                    project,
                    f"Fulfill the commitment to {destination}: {title}",
                    id=key,
                    parent=parent,
                    event=event_id if event else "",
                    source=c["kind"] if c else "Local",
                    account=event["raw"]["account"] if event else "",
                    kind="commitment",
                    status="scheduled" if due and due > self.now() else "queued",
                    due=due or 0,
                    destination=destination,
                )
                self.schedule_deadline(key, project, event_id if event else "", title, due)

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
        with self.db.atomic():
            t = self.db.get("tasks", key)
            if not t or t["status"] not in {"queued", "scheduled"} or t.get("due", 0) > self.now():
                return
            if not self.owns("task:" + key):
                return
            if self.scope.task(t):
                self.save(t, "Paused by the workspace ignore list")
                return
            here = self.instances.me()["platform"]
            if not self.platform_fits(t, {"platform": here}):
                # No fitting instance took it in time: run here and note what stays unverified.
                t.update(verification_unavailable=t["needs_platform"], needs_platform="")
            t.update(status="working", local_commands_available=True)
            t.pop("related_snapshot", None)
            self.save(t, "Agent picked up task")
            version = t["version"]
        try:
            if t.get("special") == "self_check":
                checks = selfcheck.run()
            elif t.get("special") == "app_finding":
                update = selfcheck.prepare_finding(self, t)
            elif t.get("special") == "report":
                update = self.recover(t)
            elif t.get("special") == "merge":
                update = self.prepare_merge(t)
            elif t.get("special") == "style":
                response = self.infer(
                    "style", {"feedback": t["body"], "clarifications": t["feedback"]}, t["project"], key
                )
                with self.db.atomic():
                    self.require_current_task(t)
                    self.skill("style", response["body"], False, t["body"])
                if response.get("question"):
                    update = self.decision(t, response["question"])
                else:
                    update = dict(
                        status="done",
                        result="Style suggestion ready for review."
                        if response["body"]
                        else "No reusable writing preference was identified.",
                    )
            else:
                update = self.prepare(t)
            with self.db.atomic():
                latest = self.db.get("tasks", key)
                if latest["version"] != version:
                    return
                if not self.owns("task:" + key):
                    self.db.log("Result discarded", "Another instance owns this task now.", t["project"], key)
                    return
                if t.get("special") == "self_check":
                    update = selfcheck.record_results(self, t, checks)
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
        except Exception as exc:
            self.presentation.pop(key, None)
            if isinstance(exc, worker.WorkerStopped):
                return  # the app is quitting; the task stays working and is queued again on restart
            with self.db.atomic():
                latest = self.db.get("tasks", key)
                if latest["version"] == version and self.owns("task:" + key):
                    attempts = latest.get("checkout_retries", 0)
                    if isinstance(exc, bugflow.IssueClosed):
                        latest.update(status="closed", reason=str(exc), draft="", question="", decision_id="")
                    elif isinstance(exc, bugflow.CheckoutAccessError):
                        latest.update(status="question", question=str(exc), repository_question=True,
                                      checkout_inaccessible=True, reason="Waiting for access to the registered checkout")
                    elif isinstance(exc, bugflow.BaseMoved) and not latest.get("base_stale"):
                        # One automatic pass to move the edits onto the new head; then it waits for a retry.
                        latest.update(status="queued", due=0, base_stale=True, result=str(exc),
                                      reason="The default branch moved; preparing a replacement fix on its new head")
                    elif isinstance(exc, worker.CheckoutTimeout) and attempts < 2:
                        delay = (30, 120)[attempts]
                        latest.update(status="scheduled", due=self.now() + delay, checkout_retries=attempts + 1,
                                      result=str(exc), reason=f"Retrying checkout access in {delay} seconds")
                    elif isinstance(exc, worker.CommandBudgetSpent) and latest.get("budget_continuations", 0) < 2:
                        # The agent wanted more commands than one attempt allows. Continue in a fresh attempt
                        # that starts from what it has already observed, instead of waiting on a retry.
                        attempt = latest.get("budget_continuations", 0) + 1
                        carried = [dict(r, output=str(r.get("output", ""))[-3000:])
                                   for r in latest.get("earlier_command_results", []) + exc.results][-8:]
                        latest.update(status="scheduled", due=self.now() + 5, budget_continuations=attempt,
                                      earlier_command_results=carried, result=str(exc),
                                      reason=f"Continuing with a fresh set of commands ({attempt} of 2)")
                    elif isinstance(exc, worker.AgentTimeout) and latest.get("agent_retries", 0) < 2:
                        attempt = latest.get("agent_retries", 0)
                        delay = (30, 120)[attempt]
                        latest.update(status="scheduled", due=self.now() + delay, agent_retries=attempt + 1,
                                      result=str(exc), reason=f"Retrying agent preparation in {delay} seconds")
                    elif latest.get("failure_retries", 0) < len(inbox.RETRY_DELAYS) and getattr(exc, "agent_process", False):
                        # The agent process itself failed, which can pass on its own: three spaced retries, then
                        # Needs you. Failures only the user can resolve, such as an overlap, reach them at once.
                        attempt = latest.get("failure_retries", 0)
                        delay = inbox.RETRY_DELAYS[attempt]
                        latest.update(status="scheduled", due=self.now() + delay, failure_retries=attempt + 1,
                                      result=str(exc), reason="Failed. Retrying on its own in " + {1800: "30 minutes", 7200: "2 hours"}.get(delay, "8 hours"))
                    else:
                        latest.update(status="failed", result=str(exc))
                        latest.pop("snoozed_until", None)
                        if isinstance(exc, (worker.AgentTimeout, worker.CheckoutTimeout)):
                            latest["reason"] = "Preparation timed out after two automatic retries"
                        elif latest.get("failure_retries"):
                            latest["reason"] = "Failed again after three automatic retries"
                    self.save(latest, str(exc))
        self.wake.set()
