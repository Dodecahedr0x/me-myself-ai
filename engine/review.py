"""The agent review of prepared work before it reaches the user."""

import json

import worker

from .common import BRANCH_OPERATIONS, REVIEW_ERRORS, REVIEW_ROUNDS


class Review:
    def review_context(self, t):
        e = self.db.get("events", t.get("event", "")) if t.get("event") else None
        proposal = t["draft"] if t["review_outcome"] == "review" else ""
        context = dict(
            task={k: t.get(k) for k in ("title", "body", "kind", "feedback", "account", "destination", "operation",
                                        "commitments", "unverified")},
            proposal=proposal,
            result=t["result"],
            verification=t.get("verification", []),
            required_changes=t.get("required_changes", []),
            reviews=t.get("reviews", [])[-REVIEW_ROUNDS:],
            event=e["raw"] if e else {},
            thread=self.thread_context(e) if e else [],
            now=self.now(),
        )
        if t.get("operation") not in BRANCH_OPERATIONS or not proposal:
            # A branch proposal already carries the full files.
            context["changes"] = t.get("changes", [])
        self.add_related_tasks(t, context)
        self.fit_review_budget(context)
        return context

    @staticmethod
    def fit_review_budget(context):
        """Halve the largest file, then the proposal, until the context fits."""
        # Leave room for the instructions and thread; a cut is stated so it is never mistaken for the whole.
        budget = worker.MAX_INPUT // 2
        while len(json.dumps(context, ensure_ascii=False, default=str).encode()) > budget:
            changes = context.get("changes") or []
            whole = max((c for c in changes if len(c["content"]) > 2000), key=lambda c: len(c["content"]), default=None)
            if whole:
                context["changes"] = [
                    dict(c, content=c["content"][:len(c["content"]) // 2], truncated=True) if c is whole else c
                    for c in changes]
            elif len(context["proposal"]) > 4000:
                context.update(proposal=context["proposal"][:len(context["proposal"]) // 2], proposal_truncated=True)
            else:
                break

    def ticket_to_review(self, key):
        """The ticket, if it is due for review here and not ignored."""
        with self.db.atomic():
            t = self.db.get("tasks", key)
            if not t or t["status"] != "reviewing" or t.get("due", 0) > self.now() or not self.owns("task:" + key):
                return None
            if self.scope.task(t):
                self.save(t, "Paused by the workspace ignore list")
                return None
            return t

    def check_work(self, key):
        t = self.ticket_to_review(key)
        if not t:
            return
        verdict, error = None, "Agent review was turned off."
        if self.settings().get("agent_review", True):
            try:
                verdict = self.infer("review", self.review_context(t), t["project"], key)
            except worker.WorkerStopped:
                return  # the app is quitting; the ticket is reviewed after the restart
            except Exception as exc:
                error = str(exc)
        with self.db.atomic():
            latest = self.db.get("tasks", key)
            if latest["version"] != t["version"] or not self.owns("task:" + key):
                return
            if not verdict and self.settings().get("agent_review", True) and t.get("review_errors", 0) < REVIEW_ERRORS:
                latest.update(review_errors=t.get("review_errors", 0) + 1, due=self.now() + 60)
                self.save(latest, "Agent review will be retried: " + error)
            else:
                self.apply_review(latest, verdict, error)
        self.wake.set()

    def apply_review(self, t, verdict, error=""):
        """Move a reviewed ticket: on to the user or Done, or back to Todo with the required changes."""
        outcome = t["review_outcome"]
        rejected = bool(verdict) and verdict["verdict"] != "pass"
        changes = verdict["changes"] if rejected else []
        rounds = t.get("review_round", 0) + 1 if rejected else 0
        summary = verdict["summary"] if verdict else "Not reviewed: " + error
        entry = dict(verdict=verdict["verdict"] if verdict else "unavailable", summary=summary, changes=changes,
                     at=self.now())
        t.update(reviews=(t.get("reviews", []) + [entry])[-12:], review_errors=0, review_outcome="", due=0,
                 required_changes=changes, review_round=rounds)
        if changes and rounds < REVIEW_ROUNDS:
            self.return_for_changes(t, outcome, summary, changes)
            return
        t.update(review_round=0, previous_attempt="")
        if outcome == "done":
            t["unread"] = True  # a finished result waits to be read
        if verdict and not rejected:
            t.update(status=outcome)
            self.save(t, "Agent review passed: " + summary)
            return
        self.hand_over_unapproved(t, outcome, summary, changes)

    def return_for_changes(self, t, outcome, summary, changes):
        """Queue the ticket again with the changes the review requires."""
        # A branch proposal repeats whole files that are already in the worktree.
        text = outcome == "review" and t.get("operation") not in BRANCH_OPERATIONS
        t.update(status="queued", previous_attempt=t["draft"] if text else t["result"],
                 draft="", reason="Changes requested: " + summary)
        if t.get("changes") and (outcome == "done" or t.get("operation") in BRANCH_OPERATIONS):
            t["partial_changes"] = True  # the edits stay, and an agent works on them again
        self.save(t, "\n- ".join(["Agent review requested changes: " + summary, *changes]))

    def hand_over_unapproved(self, t, outcome, summary, changes):
        """Give the user work the review did not pass: a proposal to judge, or a failed result."""
        points = "\n".join("- " + c for c in changes)
        if changes and outcome == "done":
            t.update(status="failed", previous_attempt=t["result"], reason="Agent review did not pass",
                     result=f"Agent review still requested changes after {REVIEW_ROUNDS} rounds.\n{summary}\n{points}")
        else:
            t.update(status=outcome, unreviewed_version=t["version"] + 1)  # save() moves the version to this value
        self.save(t, "\n- ".join(["Handed over without passing agent review: " + summary, *changes]))

    def promote(self, t, note, **fields):
        """Move a backlog or declined ticket to Todo without waiting for an inspector."""
        t.update(fields, status="queued", declined=False, due=0)
        self.save(t, note)
        e = self.db.get("events", t.get("event", ""))
        if e and e["state"] in {"new", "ignored"}:
            e["state"] = "handled"
            self.db.put("events", e)
