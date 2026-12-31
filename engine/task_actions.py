"""What the user can do to one task from the dashboard."""

import time
from pathlib import Path

import bugflow
import connectors
import inbox
import worker

from .common import BUSY, TERMINAL, required, unpromoted, valid_priority


class TaskActions:
    @staticmethod
    def require_movable(t):
        """Moving a ticket on the board: a finished one may still move, a closed or sending one may not."""
        if t["status"] in TERMINAL - {"done"} and not unpromoted(t) or t["status"] in BUSY:
            raise ValueError("This task is closed or sending.")

    @staticmethod
    def require_delivery_settled(t):
        if t["status"] in BUSY:
            raise ValueError("Resolve the delivery outcome first.")

    def require_open(self, t):
        self.require_delivery_settled(t)
        if t["status"] == "closed":
            raise ValueError("This task is closed.")

    # Every handler below runs inside the transaction Actions.action opened, on a row it has just read.

    def undo_change(self, t, d):
        undo = t.get("undo")
        if not undo or undo.get("version") != t["version"]:
            raise ValueError("Nothing to undo. The task changed since.")
        before = dict(t)
        for field in inbox.UNDOABLE:
            if undo.get(field) is None:
                t.pop(field, None)
            else:
                t[field] = undo[field]
        t.pop("undo")
        if all(undo.get(k) == before.get(k) for k in inbox.UNDOABLE if not k.startswith("priority")):
            self.db.put("tasks", t)  # only the priority changed, so a running agent or proposal stays valid
            self.db.log("Priority", "Undone", t["project"], t["id"])
        else:
            self.keep_approval_needed(t)
            self.save(t, "Undone")

    def set_priority(self, t, d):
        self.require_movable(t)
        valid_priority(d.get("priority"))
        self.remember_undo(t, t["version"])
        self.prioritize(t, d["priority"], "user")

    def promote_ticket(self, t, d):
        self.require_movable(t)
        self.remember_undo(t)
        if not unpromoted(t):
            raise ValueError("This task has already left the backlog.")
        self.promote(t, "Promoted by you", reason="Promoted by you")

    def mark_seen(self, t, d):
        self.require_movable(t)
        self.remember_undo(t)
        if t["status"] != "done":
            raise ValueError("Only a finished task can be marked done.")
        t["unread"] = False
        self.save(t, "Marked done by user")

    def snooze(self, t, d):
        self.require_movable(t)
        self.remember_undo(t)
        until = d.get("until")
        if type(until) not in (int, float) or not (until == 0 or self.now() < until <= self.now() + inbox.SNOOZE_LIMIT):
            raise ValueError("Choose a time within the next year.")
        if until:
            t["snoozed_until"] = until
        else:
            t.pop("snoozed_until", None)
        self.keep_approval_needed(t)
        self.save(t, "Snoozed until " + time.strftime("%Y-%m-%d %H:%M", time.localtime(until)) if until else "Snooze ended")

    def close_task(self, t, d):
        self.require_delivery_settled(t)
        if t["status"] == "closed":
            return
        self.remember_undo(t)
        t.update(status="closed", draft="", question="", reason="Closed by you")
        self.save(t, "Closed by user")
        self.context.interaction("closed", "Closed this task as handled by me: " + t["title"], t)

    def dismiss_task(self, t, d):
        self.require_open(t)
        self.remember_undo(t)
        t.update(status="dismissed", draft="", question="")
        self.save(t, "Dismissed by user")
        self.context.interaction("dismissed", "Dismissed this task: " + t["title"], t)

    def retry_task(self, t, d):
        self.require_open(t)
        waiting_retry = t["status"] == "scheduled" and t.get("failure_retries")
        if t["status"] not in {"failed", "question"} and not waiting_retry:
            raise ValueError("Only failed tasks or tasks awaiting an answer can be retried.")
        t.update(status="queued", question="", decision_id="", repository_question=False, due=0, checkout_retries=0)
        for spent in ("agent_retries", "budget_continuations", "failure_retries"):
            t.pop(spent, None)
        self.save(t, "Retry requested")

    def reconcile_delivery(self, t, d):
        """The user checked a write whose outcome the app could not see, and says whether it happened."""
        if t["status"] != "uncertain" or t["version"] != d.get("version") or type(d.get("delivered")) is not bool:
            raise ValueError("Review the current uncertain delivery.")
        if d["delivered"]:
            receipt, milestones = self.verified_delivery(t, d)
            self.finish_delivery(t, receipt, milestones)
        else:
            t["status"] = "review"
            self.save(t, "User verified absence of write")

    def verified_delivery(self, t, d):
        """The receipt and milestones of a write the user says happened, checked on GitHub where it can be."""
        operation, receipt = t.get("operation"), "Delivery verified by user"
        if operation == "publish branch":
            conn = self.db.get("connections", t["github"])
            return receipt, bugflow.reconcile_branch(t, conn, connectors.github_request)
        if operation in {"create issue", "create pull request", "open pull request"}:
            number = self.verified_number(d, "Enter the verified issue or pull request number.")
            conn = self.db.get("connections", t["github"])
            repository = conn["config"]["repository"]
            if operation == "create issue":
                return receipt, {"issue": number, "repository": repository}
            # The pull request of an "open pull request" exists only on top of the reviewed branch.
            branch = (bugflow.reconcile_branch(t, conn, connectors.github_request)
                      if operation == "open pull request" else {})
            return receipt, {**branch, "pr": number, "repository": repository,
                             "url": f"https://github.com/{repository}/pull/{number}"}
        if operation == "submit PR review":
            number = self.verified_number(d, "Enter the GitHub review ID.")
            conn = self.db.get("connections", t["github"])
            review = connectors.github_request(conn, "GET", f"pulls/{t['milestones']['pr']}/reviews/{number}")
            return bugflow.review_receipt(t, review), {}
        return receipt, {}

    @staticmethod
    def verified_number(d, message):
        number = int(d.get("number") or 0)
        if number <= 0:
            raise ValueError(message)
        return number

    def give_feedback(self, t, d):
        self.require_open(t)
        text = required(d, "text")
        # Feedback on a finished task sends it back to its agent.
        if t["status"] in TERMINAL - {"done"}:
            raise ValueError("This task is closed.")
        self.return_to_agent(t, {"text": text}, text, new_feedback=text)
        self.context.interaction("correction", text, t)

    def answer_question(self, t, d):
        self.require_open(t)
        if t["status"] != "question":
            raise ValueError("Question has already been answered.")
        if ("version" in d or "choice" in d) and d.get("version") != t["version"]:
            raise ValueError("The question changed. Open the latest question before answering.")
        choice = self.chosen_answer(t, d["choice"]) if "choice" in d else None
        text = choice.get("value", choice["label"]) if choice else required(d, "text")
        if t.get("calendar_question"):
            return self.answer_calendar(t, text)
        if t.get("repository_question"):
            return self.answer_repository(t, d, text)
        entry = {"question": t["question"], "answer": text}
        if choice:
            entry["detail"] = choice["detail"]
        self.return_to_agent(t, entry, text, new_feedback="" if choice else text)
        self.context.interaction("answer", f"Asked: {entry['question']}\nAnswered: {text}", t)
        if t.get("decision_id"):
            self.share_answer(t["decision_id"], entry)

    @staticmethod
    def chosen_answer(t, index):
        choices = t.get("answer_choices", [])
        if type(index) is not int or not 0 <= index < len(choices):
            raise ValueError("Choose one of the displayed answers.")
        return choices[index]

    def return_to_agent(self, t, entry, text, new_feedback):
        t["feedback"].append(entry)
        t.update(status="queued", draft="", question="", due=0, review_round=0, new_feedback=new_feedback, unread=False)
        t.pop("undo", None)
        self.save(t, text)

    def share_answer(self, decision_id, entry):
        """Tasks that wait for the same decision continue with this answer."""
        for dependent in self.db.rows("tasks"):
            if dependent["status"] == "question" and dependent.get("decision_id") == decision_id:
                dependent["feedback"].append(entry)
                dependent.update(status="queued", question="", due=0)
                self.save(dependent, "Shared answer: " + entry["answer"])

    def answer_calendar(self, t, email):
        if email not in self.calendars():
            raise ValueError("Enter the email address of a connected Calendar account.")
        t["feedback"].append(dict(question=t["question"], answer=email))
        t.update(status="queued", calendar_choice=email, calendar_question=False, question="", due=0, new_feedback="")
        self.save(t, "Selected Google Calendar account")

    def answer_repository(self, t, d, path):
        conn = self.step_source(t)
        if path not in self.repository_candidates(t, conn):
            if d.get("picked_folder") is not True:
                raise ValueError("Choose a matching local checkout for this task.")
            path = self.register_picked_folder(t, d, path, conn)
        t["feedback"].append({"question": t["question"], "answer": path})
        t.update(status="queued", repository=path, repository_question=False, decision_id="", draft="", question="",
                 due=0)
        self.save(t, "Selected repository: " + path)

    def register_picked_folder(self, t, d, path, conn):
        """Check a folder the user picked for this question and add it to the task's project."""
        if d.get("version") != t["version"] or not Path(path).is_absolute():
            raise ValueError("Open the current question and choose a local checkout.")
        path = str(worker.check_checkout_root(path))
        if Path(path).is_relative_to(self.db.root.resolve()):
            raise ValueError("Choose a checkout outside the app’s private storage.")
        if self.scope.task(t) or self.scope.checkout(path):
            raise ValueError("This checkout is ignored.")
        if conn and conn["kind"] == "github" and bugflow.checkout_repository(path) != conn["config"]["repository"].casefold():
            raise ValueError("Choose a checkout of " + conn["config"]["repository"] + ".")
        project = self.db.get("projects", t["project"])
        self.add_project(project["name"], [*project["repos"], path])
        return path

    # Operation -> handler(engine, task, request).
    TASK_CHANGES = {
        "undo": undo_change,
        "set_priority": set_priority,
        "promote": promote_ticket,
        "seen": mark_seen,
        "snooze": snooze,
        "close_task": close_task,
        "dismiss": dismiss_task,
        "retry": retry_task,
        "reconcile": reconcile_delivery,
        "feedback": give_feedback,
        "answer": answer_question,
    }
