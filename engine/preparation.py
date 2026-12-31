"""Preparing a task: opening its checkout, running its agent and storing the proposal."""

import dataclasses
import re

import bugflow
import connectors
import worker
from prompts import guidance

from .common import digest, required

BUG_KINDS = {"bug", "bugfix"}
CODE_KINDS = BUG_KINDS | {"coding", "code"}


@dataclasses.dataclass
class Run:
    """What the steps of one preparation share."""

    t: dict  # the task as last saved; replaced when its checkout changes
    e: dict  # its source event, if any
    conn: dict  # the connection of that event
    parent: dict  # the task this one is a step of
    repo_source: dict  # the connection that selects the checkout
    location: str  # the task's own worktree
    repository: str  # the checkout that worktree comes from
    candidates: list = None  # registered checkouts, once looked up
    files: dict = dataclasses.field(default_factory=dict)
    omissions: dict = dataclasses.field(default_factory=dict)
    available: list = dataclasses.field(default_factory=list)
    children: list = dataclasses.field(default_factory=list)
    related: dict = dataclasses.field(default_factory=dict)
    out: dict = None  # the agent's answer
    update: dict = None  # the task fields this preparation sets

    @property
    def bug(self):
        return self.t["kind"].lower() in BUG_KINDS

    @property
    def coding(self):
        return self.t["kind"].lower() in CODE_KINDS

    def github_item(self, pull):
        """Whether the source is a GitHub issue (pull=False) or pull request (pull=True)."""
        return bool(self.conn and self.conn["kind"] == "github"
                    and self.e["raw"].get("context", {}).get("is_pull_request") is pull)

    @property
    def linked(self):
        """Whether a GitHub item or an original task can name the repository."""
        return self.github_item(pull=False) or self.github_item(pull=True) or bool(self.parent)

    @property
    def hints(self):
        """The text that says which files matter."""
        t = self.t
        return "\n".join((t.get("question", ""), t.get("result", ""), t["title"], t["body"],
                          self.parent["body"] if self.parent else "", self.e["raw"]["body"] if self.e else ""))


class Preparation:
    def prepare(self, t):
        e = self.db.get("events", t.get("event", ""))
        conn = self.db.get("connections", e["connection"]) if e else None
        if e and (not conn or conn.get("unavailable")):
            raise ValueError("The source account is disconnected.")
        settled = self.prepared_without_agent(t, e)
        if settled is not None:
            return settled
        if t.get("new_feedback"):
            self.learn_preference(t)
        parent = self.step_parent(t)
        run = Run(t=t, e=e, conn=conn, parent=parent, repo_source=self.step_source(t) if parent else conn,
                  location=t["worktree"], repository=t.get("repository", ""))
        self.find_linked_checkout(run)
        stopped = self.open_checkout(run)
        if stopped is not None:
            return stopped
        context = self.task_context(run)
        run.out = self.saved_fix(run) or self.ask_task_agent(run, context)
        run.update = self.result_update(run)
        moving = self.other_platform(run)
        if moving:
            return moving
        self.note_unverified(run)
        return self.settle(run)

    def prepared_without_agent(self, t, e):
        """The outcome of a task that needs no task agent, or None."""
        if t.get("sample"):
            return self.sample_prepare(t)
        if t.get("calendar_details") and not t.get("new_feedback"):
            return self.calendar_preview(t, e, t["calendar_details"])
        if self.rule(t["project"], t["kind"]) == "user" and not t["feedback"]:
            return self.decision(
                t, "Your project rule leaves this decision to you. How should this task be handled?"
            )
        return None

    def learn_preference(self, t):
        """Suggest a style revision from the user's latest feedback, and ask when it is ambiguous."""
        preference = self.infer(
            "style", {"feedback": t["new_feedback"], "task": t["title"]}, t["project"], t["id"]
        )
        with self.db.atomic():
            self.require_current_task(t)
            self.skill("style", preference.get("body", ""), False, t["new_feedback"])
            if preference.get("question"):
                ident = digest(t["id"], t["new_feedback"], "style clarification")
                if not self.db.get("tasks", ident):
                    self.new_task(
                        "Clarify writing preference",
                        t["project"],
                        t["new_feedback"],
                        special="style",
                        parent=t["id"],
                        id=ident,
                        kind="style",
                    )

    # The task's checkout.
    def find_linked_checkout(self, run):
        """Select the repository of a GitHub item or a step, whatever the kind of the task."""
        # A pull request also gets its repository's checkout, starting at the PR's head, so a review can
        # run the PR's tests. See "Global work and project repositories" in task-execution.md.
        if run.location or not run.linked:
            return
        if run.parent and not run.repository:
            run.repository = run.parent.get("repository", "")
        self.select_repository(run)

    def select_repository(self, run):
        """Keep the run's repository if it is a candidate, else match one; empty when none fits."""
        if run.candidates is None:
            run.candidates = self.with_verified_checkout(
                run.t, self.repository_candidates(run.t, run.repo_source, clone=True))
        if run.repository not in run.candidates:
            run.repository = self.match_repository(run.t, run.repo_source, run.candidates)

    def open_checkout(self, run):
        """Open the task's worktree and read its files, when the task needs one. Returns the task update
        when the preparation stops here instead."""
        if not (run.coding or run.location or (run.linked and run.repository)):
            return None
        if self.scope.checkout(run.repository or run.location):
            raise ValueError("This checkout belongs to an ignored repository.")
        if not run.location:
            self.select_repository(run)
            if not run.repository:
                return self.ask_repository(run)
            if not self.record_repository(run):
                return {}
        run.location = str(self.open_worktree(run))
        self.record_checkout(run)
        if self.follows_default_branch(run):
            self.follow_default_branch(run)
        run.files = worker.worktree_context(run.location, run.hints, run.omissions, run.available)
        return None

    def open_worktree(self, run):
        if not run.repository:
            # Older tasks stored only the verified task worktree.
            return worker.resume_worktree(run.location, self.db.root / "worktrees", run.t["id"])
        return worker.prepare_worktree(run.repository, self.db.root / "worktrees", run.t["id"],
                                       base="remote", pull=self.pull_request_number(run.t),
                                       token=self.github_token(self.origin_of(run.repository)))

    def ask_repository(self, run):
        t, candidates = run.t, run.candidates
        question = (
            "Which repository should this task use?"
            if candidates
            else "Where is this task’s local checkout?"
        )
        decision = self.decision(
            t, question + ("\n" + "\n".join(candidates) if candidates else "")
        )
        if decision["status"] == "queued":
            answer = decision["feedback"][-1]["answer"]
            if answer in candidates:
                return {**decision, "repository": answer}
        return {
            **decision,
            "status": "question",
            "question": decision.get("question") or question,
            "repository_question": True,
            "answer_choices": self.repository_answers(candidates),
            "repository_options": candidates,
            "decision_id": digest(t["id"], "repository"),
        }

    def record_repository(self, run):
        """Save the selected repository. False when it is ignored, which pauses the task."""
        with self.db.atomic():
            latest = self.require_current_task(run.t)
            latest["repository"] = run.repository
            if self.scope.task(latest):
                self.save(latest, "Selected repository is ignored")
                return False
            self.db.put("tasks", latest)
        return True

    def record_fields(self, run, fields):
        """Save task fields without a new version, and carry them on the run."""
        run.t = dict(run.t, **fields)
        with self.db.atomic():
            latest = self.require_current_task(run.t)
            latest.update(fields)
            self.db.put("tasks", latest)

    def record_checkout(self, run):
        self.record_fields(run, dict(repository=run.repository, worktree=run.location,
                                     github_repository=bugflow.checkout_repository(run.location)))
        if run.t.get("changes") and not run.t.get("changes_base"):
            # Edits saved by an earlier build: record the base they sit on before anything moves.
            with self.db.atomic():
                latest = self.require_current_task(run.t)
                latest["changes_base"] = worker.worktree_head(run.location)
                self.db.put("tasks", latest)
            run.t = dict(run.t, changes_base=latest["changes_base"])

    def follows_default_branch(self, run):
        """Whether the task holds an unpublished fix, which follows the default branch."""
        t = run.t
        return (run.repository and t.get("changes") and not (t.get("milestones") or {}).get("branch")
                and (run.github_item(pull=False) or run.bug)
                and not self.pull_request_number(t))

    def follow_default_branch(self, run):
        # An unpublished fix follows the default branch. See "Resuming after the default branch
        # advances" in task-execution.md. The fetch waits while overlaps are unresolved and runs at
        # most every REFRESH_INTERVAL unless approval found the base moved; an interrupted refresh
        # is redone from the saved edits and their recorded base either way.
        t = run.t
        unresolved = list((t.get("base_moved") or {}).get("conflicts") or [])
        fetch = not unresolved and (t.get("base_stale")
                                    or self.now() - t.get("base_checked", 0) >= self.REFRESH_INTERVAL)
        moved = worker.refresh_worktree(run.location, run.repository, t["changes"], base=t.get("changes_base"),
                                        token=self.github_token(self.origin_of(run.repository)), fetch=fetch)
        refreshed = dict(base_checked=self.now()) if fetch else {}
        if moved:
            conflicts = sorted(set(unresolved) | set(moved["conflicts"]))
            refreshed.update(changes=moved["changes"], changes_base=moved["start"], base_stale=False,
                             partial_changes=bool(conflicts), verification=[],
                             base_moved=dict(start=moved["start"], previous=moved["previous"],
                                             conflicts=conflicts))
        if refreshed:
            self.record_fields(run, refreshed)
        if moved:
            self.db.log("Moved to the new default branch",
                        f"{moved['previous'][:12]} -> {moved['start'][:12]}"
                        + ("; overlapping edits to resolve: " + ", ".join(conflicts) if conflicts else ""),
                        t["project"], t["id"])

    # The task agent.
    @staticmethod
    def saved_fix(run):
        """The answer of a bug whose finished fix is already saved and in delivery: no agent runs again."""
        t = run.t
        if (run.bug and t.get("changes") and t.get("milestones") and not t.get("partial_changes")
                and not t.get("base_moved")):
            return dict(outcome="done", text=t["result"], kind="bug")
        return None

    # Questions about state the app records or can look up. See "State the app can look up" in task-execution.md.
    STATE_QUESTION = re.compile(
        r"\b(?:which|what)\s+(?:pr|pull request|branch|instance|machine|commit)\b"
        r"|\b(?:is|was|has|have)\s+(?:it|they|this|that|the\s+(?:pr|pull request|branch|fix))\s+(?:been\s+)?merged\b"
        r"|\bonly\s+on\s+\S+\?"
        r"|\b(?:pr|pull request)\s+(?:is\s+)?(?:open|linked|merged)\b.*\?", re.I)

    # Questions that hand the user a check. See "Checks this machine cannot run" in task-execution.md.
    CHECK_REQUEST = re.compile(
        r"\b(?:in (?:a|the|your) browser|browser check|by hand|manually (?:check|test|verify|try|confirm)"
        r"|click(?:ing)? through|check and report|(?:run|try) (?:it|this|that|the (?:build|tests?)) yourself"
        r"|(?:did|does|has|have) (?:it|the (?:app )?(?:build|tests?|check)) (?:work|pass(?:ed)?|succeed(?:ed)?))\b",
        re.I)

    # Questions the agent must settle itself: the context field that returns one, its pattern and the note.
    SEND_BACKS = (("state_question", STATE_QUESTION, guidance.STATE_QUESTION),
                  ("check_request", CHECK_REQUEST, guidance.CHECK_REQUEST))

    def ask_task_agent(self, run, context):
        t = run.t
        asked = context
        out = self.infer("task", asked, t["project"], t["id"])
        if run.location and out["outcome"] == "question":
            self.save_partial_files(run, out)
            followup = self.requested_files_context(run, context, out)
            if followup:
                asked = followup
                out = self.infer("task", asked, t["project"], t["id"])
                if out["outcome"] == "question":
                    self.save_partial_files(run, out)
        for field, pattern, note in self.SEND_BACKS:
            # The user does not track pull requests, branches or instances for the app, and does not run its
            # checks. Each kind of question goes back once. See "State the app can look up" and "Checks this
            # machine cannot run" in task-execution.md. An answer that needs another machine moves there instead.
            if (out["outcome"] == "question" and pattern.search(out["text"])
                    and not self.needed_platform(t, out)):
                self.db.log("Question sent back to the agent", out["text"], t["project"], t["id"])
                self.save_partial_files(run, out)
                asked = dict(asked, **{field: dict(asked=out["text"][:1000], note=note)})
                out = self.infer("task", asked, t["project"], t["id"])
        return out

    def save_partial_files(self, run, out):
        """Keep edits returned with an unfinished answer."""
        if run.location and out.get("files"):
            self.save_prepared_files(run.t, out["files"], run.files, partial=True)

    @staticmethod
    def requested_files_context(run, context, out):
        """The context again with the files the agent asked for, or None when there is nothing new to read."""
        # One more bounded read only for files the agent lists in read_files; a file named in a question
        # for the user is not a request. See "Resuming preparation when local evidence is available".
        if not out.get("read_files"):
            return None
        omissions = {}
        wanted = "\n".join("`" + path.strip().removeprefix("./") + "`" for path in out["read_files"])
        extra = worker.worktree_context(run.location, wanted + "\n" + run.hints, omissions)
        new_files = extra.keys() - run.files.keys() - {edit["path"] for edit in out.get("files") or []}
        if not new_files and not omissions.keys() - run.omissions.keys():
            return None
        run.files = extra
        return dict(context, files=extra, omitted_files=omissions, file_request=out["text"])

    def save_prepared_files(self, task, edits, originals, *, partial):
        with self.db.atomic():
            latest = self.require_current_task(task)
            if self.scope.checkout(task["worktree"]):
                raise ValueError("This checkout belongs to an ignored repository.")
            worker._validate_files(edits)
            changes = {edit["path"]: edit for edit in latest.get("changes", [])}
            # Saved changes hold each file's full resulting text, which may be
            # larger than one agent response may carry.
            applied = worker.apply_worktree_edits(task["worktree"], edits, originals)
            changes.update((edit["path"], edit) for edit in applied)
            saved = list(changes.values())
            worker._validate_files(saved, saved=True)
            paths = [edit["path"] for edit in applied]
            recorded = dict(changes=saved, partial_changes=partial)
            if not latest.get("changes"):
                recorded["changes_base"] = worker.worktree_head(task["worktree"])
            moved = latest.get("base_moved")
            if moved and moved.get("conflicts"):
                left = [p for p in moved["conflicts"] if p not in paths
                        or bugflow.CONFLICT_MARKER.search(changes[p]["content"])]
                recorded["base_moved"] = dict(moved, conflicts=left)
            latest.update(recorded)
            self.db.put("tasks", latest)
            self.db.log("Files edited", "\n".join(paths), task["project"], task["id"])
            task.update(recorded)

    # From the agent's answer to the task's next state.
    @staticmethod
    def result_update(run):
        update = dict(
            result=run.out["text"],
            worktree=run.location,
            repository=run.repository,
            repository_question=False,
            context_checked=True,
            checkout_retries=0,
            new_feedback="",
            question="",
            draft="",
            commitments=[],
            due=0,
        )
        if run.out.get("verification"):
            update["verification"] = run.out["verification"]
        return update

    def needed_platform(self, t, out):
        """The other kind of machine an answer asks for, or "" when it asks for none or none was reachable before."""
        need = self.PLATFORMS.get(out.get("needs_platform", ""), "")
        return "" if need == self.instances.me()["platform"] or t.get("verification_unavailable") else need

    def other_platform(self, run):
        """The update that moves the task to the kind of machine a check needs, or None to continue here."""
        t, out, update = run.t, run.out, run.update
        need = self.needed_platform(t, out)
        if not need:
            return None
        # A check needs another kind of machine. Move there rather than ask the user to run it.
        # See "Checks this machine cannot run" in task-execution.md.
        name = self.PLATFORM_NAMES[need]
        if self.platform_peer({**t, "needs_platform": need}):
            self.save_partial_files(run, out)
            return dict(update, status="queued", needs_platform=need, platform_since=self.now(),
                        reason=f"Moving to a {name} instance to run checks this machine cannot: " + out["text"][:300])
        return dict(update, status="queued", needs_platform="", verification_unavailable=need,
                    reason=f"No {name} instance is reachable; continuing and noting what stays unverified")

    @staticmethod
    def note_unverified(run):
        out, update = run.out, run.update
        update["needs_platform"] = ""
        if out.get("unverified"):
            update["unverified"] = out["unverified"]
            if out["outcome"] == "done" and not run.bug:
                update["result"] += "\n\nStill to verify:\n" + "\n".join("- " + item for item in out["unverified"])

    def settle(self, run):
        """Turn the agent's answer into the task's next state: a question, a proposal or a finished result."""
        out, outcome = run.out, run.out["outcome"]
        kind = self.answered_kind(run)
        rerouted = self.reroute(run, kind)
        if rerouted is not None:
            return rerouted
        self.suggest_style(run)
        if outcome == "question":
            self.start_independent_steps(run)
            return {**run.update, "related_snapshot": digest(run.related),
                    **self.decision(run.t, run.update["result"])}
        if out.get("files") and not run.location:
            return self.ask_with_result(run, "Which local Git repository should be linked to this project?")
        self.save_finished_files(run)
        if run.bug:
            return self.prepare_fix(run)
        if self.ships_as_fix(run):
            run.update["kind"] = "bug"
            return self.prepare_fix(run)
        if outcome == "done":
            return self.finished_result(run)
        if not run.e:
            return self.ask_with_result(
                run, "This task has no connected destination. Should I keep this as a local result?")
        return self.reply_proposal(run, run.update["result"], kind, out.get("commitments", []),
                                   out.get("complete_after_send", False))

    def ask_with_result(self, run, question):
        return {**run.update, **self.decision(run.t, question)}

    @staticmethod
    def answered_kind(run):
        """The task's kind after the answer. Edits, or a question about a checkout, make it coding work."""
        out = run.out
        kind = out.get("kind") or run.t["kind"]
        needs_checkout = out["outcome"] == "question" and re.search(
            r"\b(worktree|(?:git|local|registered) checkout)\b", run.update["result"], re.I)
        if not run.location and (out.get("files") or needs_checkout) and kind.lower() not in BUG_KINDS:
            return "coding"
        return kind

    def reroute(self, run, kind):
        """The update of an answer that needs a coding workspace, a calendar, a destination or nothing; else None."""
        t, e, out, update = run.t, run.e, run.out, run.update
        if not run.coding and kind.lower() in CODE_KINDS:
            return dict(
                update, status="queued", kind=kind, reason="Preparing a dedicated coding workspace"
            )
        if out["outcome"] == "draft":
            if out.get("calendar_event"):
                return {**update, **self.calendar_preview(t, e, out["calendar_event"])}
            if e and e["raw"].get("context", {}).get("google_service"):
                return self.ask_with_result(
                    run, "Which mail conversation or calendar event should this activity lead to?")
        if out["outcome"] == "skip":
            return dict(update, status="skipped", reason=update["result"])
        return None

    def suggest_style(self, run):
        """Keep the agent's style suggestion when it had the user's own words to learn from."""
        t, e = run.t, run.e
        if run.out.get("style") and (t["feedback"] or (e and e["raw"].get("authored"))):
            with self.db.atomic():
                self.require_current_task(t)
                self.skill("style", run.out["style"], False, "Task agent suggestion")

    def start_independent_steps(self, run):
        """Start the steps that can proceed while the user answers, at most six per task."""
        t = run.t
        with self.db.atomic():
            self.require_current_task(t)
            remaining = max(0, 6 - sum(bool(child.get("depth")) for child in run.children))
            for step in run.out.get("independent_steps", []):
                title = required(step, "title", 300)
                ident = digest(t["id"], title)
                if remaining and not self.db.get("tasks", ident) and t.get("depth", 0) < 2:
                    self.new_task(
                        title,
                        t["project"],
                        required(step, "body"),
                        id=ident,
                        parent=t["id"],
                        depth=t.get("depth", 0) + 1,
                    )
                    remaining -= 1

    def save_finished_files(self, run):
        if run.out.get("files"):
            self.save_prepared_files(run.t, run.out["files"], run.files, partial=False)
        moved = run.t.get("base_moved")
        if moved and moved.get("conflicts"):
            raise ValueError("The default branch moved and these files still overlap the fix: "
                             + ", ".join(moved["conflicts"]) + ". Retry so the agent resolves them.")
        if moved:
            run.update["base_moved"] = None
        run.update["partial_changes"] = False

    @staticmethod
    def ships_as_fix(run):
        # Finished edits for an open issue ship as a fix branch and PR, never as a silent "done" and
        # never as an issue comment describing the PR. Saved edits decide this, not the task's label:
        # an agent may have relabeled it (say, "pull_request"). See task-execution.md.
        return (run.out["outcome"] in ("done", "draft") and run.github_item(pull=False)
                and run.location and run.t.get("changes"))

    def prepare_fix(self, run):
        """The next milestone of a bug fix, or the notice to its reporter once the pull request is verified."""
        t, e, update = run.t, run.e, run.update
        github = self.github_for({**t, **update}, run.conn)
        if not github or not t.get("changes"):
            return self.ask_with_result(
                run, "The fix needs a connected GitHub repository and worktree changes. Which repository and fix should I use?")
        change = bugflow.prepare(
            {**t, **update}, e, github, connectors.github_request, connectors.github_identity
        )
        if change:
            return {**update, **change, "github": github["id"]}
        if not e:
            return self.ask_with_result(
                run, "Which connected source thread should receive the reporter notification?")
        url = t["milestones"]["url"]
        if e["raw"].get("authored"):
            # The user reported it, so the verified PR is the whole outcome; no notice to themselves.
            return dict(update, status="done", kind="bug",
                        result=update["result"].rstrip() + "\n\nPull request: " + url)
        return self.reporter_notice(run, url)

    def reporter_notice(self, run, url):
        t, e = run.t, run.e
        canonical = bugflow.reporter_message(e, url)
        notice = self.infer(
            "task",
            {
                "instruction": guidance.REPORTER,
                "verified_message": canonical,
                "task": t,
                "event": e["raw"],
            },
            t["project"],
            t["id"],
        )
        if notice["outcome"] == "question":
            return self.ask_with_result(run, notice["text"])
        text = notice["text"]
        if url not in text:
            text += " " + url
        mention = bugflow.reporter_mention(e)
        if mention and mention not in text:
            text = mention + " " + text
        return self.reply_proposal(run, text, "bug", notice.get("commitments", []), True)

    def finished_result(self, run):
        e = run.e
        if e and run.conn["kind"] == "email" and not e["raw"].get("authored") and not run.t["receipts"]:
            return self.ask_with_result(run, "This email has no delivered reply. Does it need a response?")
        return dict(run.update, status="done")

    @staticmethod
    def reply_proposal(run, draft, kind, commitments, complete_after_send):
        """The reply to the source thread, waiting for review."""
        raw = run.e["raw"]
        subject = raw.get("context", {}).get("subject", "") if run.conn["kind"] == "email" else ""
        if subject and not subject.casefold().startswith("re:"):
            subject = "Re: " + subject
        return dict(
            run.update,
            status="review",
            draft=draft,
            subject=subject,
            account=raw["account"],
            destination=raw["destination"],
            operation="reply",
            kind=kind,
            categories=["reply", kind],
            commitments=commitments,
            complete_after_send=complete_after_send,
            next_step=run.out.get("next_step", ""),
        )

    def sample_prepare(self, t):
        if t.get("sample_kind") == "question" and not t["feedback"]:
            return dict(status="question", question="Which release date should I use in the update?")
        reply = "The export fix is ready for review. The linked PR now handles empty rows and its checks are passing."
        if t["feedback"]:
            reply += "\n\n" + str(t["feedback"][-1].get("answer") or t["feedback"][-1].get("text", ""))
        return dict(
            status="review",
            draft=reply,
            operation="reply",
            account="Demo account",
            destination="#release · local sample",
            reason="Sample reply ready",
            categories=["reply"],
            commitments=[],
        )
