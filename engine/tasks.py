"""Creating, saving, resuming and closing tasks."""

from pathlib import Path

import inbox
from store import uid

from .common import BUSY, TERMINAL, UNREVIEWED_OPERATIONS, digest, unpromoted, valid_priority


class Tasks:
    unpromoted = staticmethod(unpromoted)

    def unpublished_issue_work(self, t):
        """A coding task closed as done while its edits for a still-open GitHub issue went nowhere."""
        if (t["status"] != "done" or t.get("kind", "").lower() not in {"coding", "code"}
                or not t.get("changes") or t.get("milestones") or t.get("receipts")):
            return False
        e = self.db.get("events", t.get("event", ""))
        context = (e or {}).get("raw", {}).get("context", {})
        return context.get("is_pull_request") is False and context.get("state") == "open"

    # What a paused ticket keeps, so its project can be switched back on. See ticket-board.md#active-projects.
    KEPT = ("status", "reason", "draft", "question", "answer_choices", "question_context")

    def resume(self, t):
        kept = t.pop("paused_state", None) or {}
        backlog = t.pop("paused_backlog", False)  # paused by an earlier version of the app
        t.update(status="backlog" if backlog else "scheduled" if t.get("due", 0) > self.now() else "queued",
                 reason="Its project is active again")
        if kept.get("status") in {"backlog", "reviewing", "review", "question", "failed"}:
            t.update({k: kept[k] for k in self.KEPT if k in kept})
            for field in kept["user_only"]:
                t[field] = t["version"] + 1  # save() moves the version to this value
        self.save(t, "Resumed: its project or repository is active again")

    def retire_paused(self, e):
        """New activity makes what a paused ticket kept out of date, so it starts again when it resumes."""
        for row in self.db.rows("tasks"):
            if row["status"] != "paused" or (row.get("paused_state") or {}).get("status") in {None, "backlog"}:
                continue
            source = self.db.get("events", row["event"]) if row.get("event") else None
            if source and (source["id"] == e["id"] or self.same_thread(e, source)):
                row["paused_state"] = {}
                self.save(row, "New activity while paused; the earlier draft was retired")

    def clean_storage(self, _=None):
        """Daily: drop replaced sync history and give the space back. See docs/specs/performance.md#storage-cleanup."""
        repeated = self.instances.drop_repeats()
        if repeated:
            self.db.log("Activity cleaned", f"Removed {repeated:,} repeated checkout questions.")
        removed = self.instances.compact()
        freed = 0 if self.stop.is_set() else self.db.shrink()
        if freed:
            self.db.log("Storage cleaned", f"Removed {removed:,} replaced sync entries and freed {freed / 1e6:,.0f} MB.")

    def new_task(self, title, project, body="", log=True, **fields):
        task = dict(
            id=uid(),
            title=title,
            project=project,
            body=body,
            status="queued",
            source="Local",
            kind="task",
            reason="",
            draft="",
            question="",
            result="",
            destination="",
            account="",
            version=0,
            created=self.now(),
            commitments=[],
            feedback=[],
            worktree="",
            receipts=[],
        )
        task.update(fields)
        if task["reason"]:
            task["surfaced_reason"] = task["reason"]
        self.save(task, "Task created" if log else "")
        return task

    def pause(self, t):
        """Put the ticket aside and keep what resume() needs."""
        if t["status"] != "paused":
            t["paused_state"] = {**{k: t[k] for k in self.KEPT if k in t}, "user_only": [
                k for k in ("unreviewed_version", "takeover_version") if t.get(k) == t["version"]]}
        t.update(status="paused", reason="Paused by the workspace ignore list", draft="", question="")

    def save(self, t, message, connection=""):
        if t["status"] not in TERMINAL | BUSY and self.scope.task(t):
            self.pause(t)
        if t["status"] != "paused":
            t.pop("paused_state", None)
        if t["status"] != "question" or t.get("checkout_inaccessible"):
            t.pop("answer_choices", None)
            t.pop("question_context", None)
        t["version"] += 1
        self.db.put("tasks", t)
        if message:
            self.db.log(t["status"], message, t["project"], t["id"], connection)

    def require_current_task(self, task):
        latest = self.db.get("tasks", task["id"])
        if latest["version"] != task["version"] or self.scope.task(latest):
            raise ValueError("The task changed during preparation.")
        return latest

    # Agent review: a second agent checks finished work. See "Agent review" in ticket-board.md.
    def staged(self, t, update):
        """Send finished work to agent review first, when this kind of result is reviewed."""
        outcome = update.get("status")
        if outcome not in {"review", "done"}:
            return update
        if self.skips_agent_review(t, update):
            return dict(update, required_changes=[], previous_attempt="")
        return dict(update, status="reviewing", review_outcome=outcome, review_errors=0, due=0)

    def skips_agent_review(self, t, update):
        if not self.settings().get("agent_review", True) or t.get("sample") or t.get("special"):
            return True
        if update["status"] == "done":
            return bool(t.get("receipts") or t.get("milestones"))  # it only closes work already delivered
        operation = update.get("operation", t.get("operation", "reply"))
        return operation in UNREVIEWED_OPERATIONS and not update.get("issue_action")

    def prioritize(self, t, value, by, reason=""):
        """Store a priority without a new version, so proposals and running agents stay valid."""
        t.update(priority=valid_priority(value), priority_by=by)
        self.db.put("tasks", t)
        self.db.log("Priority", f"{value.title()}, set by {'you' if by == 'user' else 'the ' + by}" + (f": {reason}" if reason else ""),
                    t["project"], t["id"])

    @staticmethod
    def calendar_answers(calendars):
        return [dict(label=email, detail="Use this calendar for the event.", value=email)
                for email in sorted(calendars) if len(email) <= 32][:3]

    @staticmethod
    def repository_answers(paths):
        folders = [Path(path) for path in paths]
        choices = []
        for index, folder in enumerate(folders[:3]):
            label = folder.name
            if any(other != folder and other.name == label for other in folders):
                label = folder.parent.name + "/" + label
            if len(label) > 32 or any(choice["label"] == label for choice in choices):
                label = f"Checkout {index + 1}"
            choices.append(dict(label=label, detail=str(folder), value=str(folder)))
        return choices

    def format_existing_question(self, target):
        key, version = target
        task = self.db.get("tasks", key)
        if not task or task["version"] != version or self.scope.task(task):
            return
        old = task["question"]
        if task.get("repository_question"):
            paths = self.repository_candidates(task, self.step_source(task))
            prompt = "Which local checkout should this task use?" if paths else "Where is this task’s local checkout?"
            choices = self.repository_answers(paths)
        elif task.get("calendar_question"):
            prompt = "Which calendar should receive this event?"
            choices = self.calendar_answers(self.calendars())
        else:
            response = self.infer("decision", {"question": old, "task": task, "dry": True}, task["project"], key)
            prompt, choices = response["question"], response.get("choices", [])
        with self.db.atomic():
            latest = self.db.get("tasks", key)
            if latest["version"] == version and not self.scope.task(latest):
                latest.update(question=prompt, question_context=old, answer_choices=choices)
                self.save(latest, "Prepared queue question and answer choices")

    def decision(self, t, question):
        response = self.infer(
            "decision",
            {"question": question, "task": t, "dry": self.settings()["dry"]},
            t["project"],
            t["id"],
        )
        q = response.get("question") or question
        category = response.get("kind") or t["kind"] or "decision"
        entry = {"question": q, "answer": response.get("answer")}
        if entry["answer"] and self.may_decide(t, category) and entry not in t["feedback"]:
            return dict(status="queued", feedback=t["feedback"] + [entry])
        return dict(
            status="question",
            question=q,
            question_context=response.get("context") or (question if question != q else ""),
            answer_choices=response.get("choices", []),
            decision_kind=category,
            decision_id=digest(t["project"], " ".join(question.casefold().split())),
            reason="Waiting for your answer",
            awaits_evidence=bool(response.get("awaits_evidence")),
        )

    def may_decide(self, t, category):
        """Whether the user's rules let the agent answer this kind of question itself."""
        categories = {category, t["kind"]}
        if t["commitments"]:
            categories.add("commitment")
        return not self.settings()["dry"] and all(self.rule(t["project"], kind) == "auto" for kind in categories)

    def remember_undo(self, t, version=None):
        """What Z restores. Valid only while the task stays at the version this change saves."""
        t["undo"] = {**{k: t.get(k) for k in inbox.UNDOABLE}, "version": t["version"] + 1 if version is None else version}
