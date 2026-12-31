"""What the user can do from the dashboard."""

import time
from pathlib import Path

import agents
import bugflow
import connectors
import github_signin
import inbox
import selfcheck
import worker
import workscope
import workspace_bridge
from store import uid

from .common import SOURCE_ROOT, BUSY, TERMINAL, digest, required, unpromoted, valid_priority


class Actions:
    def action(self, d):
        op = required(d, "op", 40)
        key = d.get("id", "")
        if op.startswith("auth_"):
            return self.signins.action(d)
        if op == "orchestrator_prompt":
            return self.orchestrator.ask(d.get("text"))
        if op == "orchestrator_settings":
            return self.orchestrator.configure(d)
        if op == "agent_sign_in":
            return self.agents.open_sign_in(required(d, "agent", 16))
        if op == "hermes_install":
            self.agents.hermes.ensure_async()
            return
        if op == "hermes_dashboard":
            return self.agents.open_dashboard()
        if op.startswith("setup_") or op.startswith("vps_"):
            return self.setup_action(op, d)
        if op == "check_folder_access":
            path = required(d, "path")
            if not any(path in p["repos"] for p in self.db.rows("projects")):
                raise ValueError("Choose a folder registered under Projects.")
            worker.check_checkout_root(path)
            self.repository_recheck.set()
            self.wake.set()
            return
        if op == "connect_app_repo":
            login = github_signin.active_login()
            account = digest("github.com account", login.casefold())
            repo = selfcheck.REPOSITORY
            source = dict(id=digest(account, repo.casefold()), kind="github", label=repo,
                          config={"repository": repo}, identity=login, auth_method="gh_repository",
                          status="Connected", next=0, revision=uid())
            info = connectors.github_request(source, "GET", "")
            if info.get("full_name", "").casefold() != repo.casefold():
                raise ValueError("Could not verify the app repository.")
            with self.dispatch_lock, self.db.atomic():
                if not any(c["kind"] == "github" and not c.get("unavailable")
                           and c["config"].get("repository", "").casefold() == repo.casefold()
                           for c in self.db.rows("connections")):
                    self.db.put("connections", source)
                    self.db.log("Repository connected", repo, connection=source["id"])
            self.wake.set()
            return
        if op == "chat_source_config":
            return self.suggestions.configure_chat(d)
        if op == "suggestion_config":
            self.suggestions.configure(d)
            return
        if op == "suggestion_scan":
            self.suggestions.next_scan = 0
            self.wake.set()
            return
        if op in {"suggestion_start", "suggestion_dismiss"}:
            self.suggestions.decide(key, op == "suggestion_start")
            return
        if op in {"github_browse", "github_review_item"}:
            account = self.db.get("connections", key)
            if not account or account.get("auth_method") != "gh_account":
                raise ValueError("Connect the GitHub CLI account first.")
            if op == "github_browse":
                return connectors.github_open_work(account, d.get("view"), d.get("page", 1))
            source = next(
                (
                    c
                    for c in self.db.rows("connections")
                    if c.get("github_parent") == key
                    and not c.get("unavailable")
                    and c["config"]["repository"].casefold() == str(d.get("repo", "")).casefold()
                ),
                None,
            )
            if not source:
                raise ValueError(
                    "This repository is outside the connected inventory. Sync the account first."
                )
            if self.scope.connection(source):
                raise ValueError("This repository is ignored.")
            raw = connectors.github_selected_issue(source, d.get("number"))
            event_id = digest(source["id"], raw["key"])
            with self.db.atomic():
                current = self.db.get("connections", source["id"])
                if (
                    not current
                    or current.get("unavailable")
                    or current.get("revision") != source.get("revision")
                ):
                    raise ValueError("The source changed. Refresh the account first.")
                self.ingest(source, raw)
                event = self.db.get("events", event_id)
                if not event or self.scope.matches(event):
                    raise ValueError("This item belongs to an ignored scope.")
                ticket = self.db.get("tasks", event_id)
                if ticket and ticket["status"] == "skipped" and unpromoted(ticket):
                    ticket.update(status="backlog", declined=False, reason="You asked for another look")
                    self.save(ticket, ticket["reason"])
                if not ticket or unpromoted(ticket):
                    event.update(state="new", user_requested=True, generation=event["generation"] + 1)
                    self.db.put("events", event)
                self.wake.set()
            return {"event": event_id}
        if op == "approve":
            return self.approve(key, d.get("version"))
        if op == "pick":
            return self.pick(d)
        if op == "trust":
            return self.trust(d)
        if op == "task_diff":
            return self.task_diff(key)
        if op.startswith("instance_") or op == "move":
            return self.instance_action(op, d)
        if op == "connect":
            self.connect(d)
            self.wake.set()
            return
        if op == "learning_remove":
            self.context.remove(key)
            return
        if op in {"context_retire", "context_restore"}:
            self.context.retire(key, d.get("reason") or "Retired in the dashboard", "user", op == "context_restore")
            return
        if op == "schedule_cancel":
            self.context.cancel_schedule(key, d.get("reason"), "user")
            return
        with self.dispatch_lock, self.db.atomic():
            if op in {"ignorelist", "set_exclusion"}:
                projects = self.db.rows("projects")
                if op == "set_exclusion":
                    field = {"project": "projects", "repository": "repositories"}.get(required(d, "scope"))
                    if not field or type(d.get("ignored")) is not bool:
                        raise ValueError("Choose a project or repository and its ignore state.")
                    change = {"projects": [], "repositories": []}
                    change[field] = [required(d, "value")]
                    value, = workscope.normalize(change, projects)[field]
                    entries = set(self.scope.config[field])
                    if d["ignored"]:
                        entries.add(value)
                    else:
                        entries.discard(value)
                    config = {**self.scope.config, "id": "ignorelist", field: sorted(entries)}
                else:
                    config = workscope.normalize(d, projects)
                if config == self.scope.config:
                    return
                self.db.put("config", config)
                self.refresh_scope()
                self.db.log("Ignore list updated", "Updated excluded projects and repositories")
            elif op in {"self_check", "app_finding"}:
                if not self.db.get("projects", selfcheck.PROJECT):
                    local = SOURCE_ROOT
                    paths = []
                    if (local / ".git").exists() and bugflow.checkout_repository(local) == selfcheck.REPOSITORY.casefold():
                        paths.append(str(local))
                    self.add_project(selfcheck.PROJECT, paths, self.global_project)
                if op == "self_check":
                    if not any(t.get("special") == op and t["status"] in {"queued", "working"}
                               for t in self.db.rows("tasks")):
                        self.new_task("Test MeMyselfAI", selfcheck.PROJECT, source="App testing", special=op)
                else:
                    self.new_task(required(d, "title", 300), selfcheck.PROJECT, required(d, "body", 12000),
                                  source="App testing", kind="bug", special=op)
            elif op in {"task", "compose"}:
                project = required(d, "project", 180) if d.get("project") else self.global_project
                if not self.db.get("projects", project):
                    raise ValueError("Choose an existing project.")
                fields = {}
                if d.get("priority"):
                    fields = dict(priority=valid_priority(d["priority"]), priority_by="user")
                if op == "task":
                    self.new_task(required(d, "title", 1000), project, str(d.get("body", "")), **fields)
                else:
                    items = inbox.split_compose(d.get("text"))
                    for title, body in items:
                        self.new_task(title, project, body, **fields)
                    self.wake.set()
                    return {"created": len(items)}
            elif op == "rank_projects":
                names = d.get("names")
                projects = {p["name"]: p for p in self.db.rows("projects")}
                if not isinstance(names, list) or len(set(names)) != len(names) or any(n not in projects for n in names):
                    raise ValueError("Order existing projects.")
                for name, p in projects.items():
                    place = names.index(name) if name in names else None
                    if p.get("rank") != place:
                        if place is None:
                            p.pop("rank", None)
                        else:
                            p["rank"] = place
                        self.db.put("projects", p)
                self.db.log("Project order", " > ".join(names))
            elif op in {"set_priority", "promote", "snooze", "seen", "undo"}:
                t = self.db.get("tasks", key)
                if not t:
                    raise ValueError("Task was not found.")
                if op == "undo":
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
                    self.wake.set()
                    return
                if t["status"] in TERMINAL - {"done"} and not unpromoted(t) or t["status"] in BUSY:
                    raise ValueError("This task is closed or sending.")
                if op == "set_priority":
                    valid_priority(d.get("priority"))
                    self.remember_undo(t, t["version"])
                    self.prioritize(t, d["priority"], "user")
                    self.wake.set()
                    return
                self.remember_undo(t)
                if op == "promote":
                    if not unpromoted(t):
                        raise ValueError("This task has already left the backlog.")
                    self.promote(t, "Promoted by you", reason="Promoted by you")
                elif op == "seen":
                    if t["status"] != "done":
                        raise ValueError("Only a finished task can be marked done.")
                    t["unread"] = False
                    self.save(t, "Marked done by user")
                else:
                    until = d.get("until")
                    if type(until) not in (int, float) or not (until == 0 or self.now() < until <= self.now() + inbox.SNOOZE_LIMIT):
                        raise ValueError("Choose a time within the next year.")
                    if until:
                        t["snoozed_until"] = until
                    else:
                        t.pop("snoozed_until", None)
                    self.keep_approval_needed(t)
                    self.save(t, "Snoozed until " + time.strftime("%Y-%m-%d %H:%M", time.localtime(until)) if until else "Snooze ended")
            elif op in {"report", "style"}:
                body = required(d, "text")
                self.new_task(
                    ("Recover missed work" if op == "report" else "Learn a writing preference"),
                    d.get("project") or self.global_project,
                    body,
                    special=op,
                    kind="recovery" if op == "report" else "style",
                )
            elif op == "project":
                self.add_project(required(d, "name", 180), d.get("repos", d.get("repo")), d.get("parent"))
            elif op == "rule":
                project = required(d, "project", 180)
                kind = required(d, "kind", 120).lower()
                mode = d.get("mode")
                if not self.db.get("projects", project) or mode not in {"auto", "review", "user"}:
                    raise ValueError("Choose a project and handling rule.")
                self.db.put("rules", dict(id=digest(project, kind), project=project, kind=kind, mode=mode))
                self.db.log("Rule changed", kind + " · " + mode, project)
            elif op == "settings":
                s = self.settings()
                if "dry" in d and type(d["dry"]) is not bool:
                    raise ValueError("Invalid dry mode setting.")
                if "provider" in d:
                    provider = required(d, "provider", 16)
                    if provider not in worker.PROVIDERS:
                        raise ValueError("Choose Claude Code or Codex CLI.")
                    s["provider"] = provider
                if "orchestrator_subscription" in d:
                    if d["orchestrator_subscription"] not in agents.SUBSCRIPTIONS:
                        raise ValueError("Choose the Claude or ChatGPT subscription for the orchestrator.")
                    s["orchestrator_subscription"] = d["orchestrator_subscription"]
                if "slots" in d:
                    if type(d["slots"]) is not int or not 0 <= d["slots"] <= 64:
                        raise ValueError("Enter between 0 and 64 agent slots, or 0 for the default.")
                    s["slots"] = d["slots"]
                if "agent_review" in d:
                    if type(d["agent_review"]) is not bool:
                        raise ValueError("Invalid agent review setting.")
                    s["agent_review"] = d["agent_review"]
                if "auto_repository" in d:
                    if type(d["auto_repository"]) is not bool:
                        raise ValueError("Invalid repository setting.")
                    s["auto_repository"] = d["auto_repository"]
                if "notifications" in d:
                    if type(d["notifications"]) is not bool:
                        raise ValueError("Invalid notification setting.")
                    s["notifications"] = d["notifications"]
                if "preference" in d:
                    if d["preference"] not in {"first", "overflow", "never"}:
                        raise ValueError("Choose where tasks should run.")
                    s["preference"] = d["preference"]
                s["dry"] = d.get("dry", s["dry"])
                self.db.put("config", s)
                self.agents.cache = None
                self.db.log("Settings", f"Dry mode {'on' if s['dry'] else 'off'} · {s['provider']}")
            elif op == "sync":
                for c in self.db.rows("connections"):
                    c["next"] = 0
                    self.db.put("connections", c)
                for e in self.db.rows("events"):
                    if e["state"] == "ignored":
                        e["next"] = 0
                        self.db.put("events", e)
            elif op == "disconnect":
                saved = self.db.get("connections", key)
                if not saved:
                    raise ValueError("Connection has already been removed.")
                if saved.get("workspace_profile"):
                    workspace_bridge.forget(self.db.root, saved["workspace_profile"])
                elif saved.get("auth_method") == "slack_workspace":
                    keys = {saved["credential_key"]}
                    for child in self.db.rows("connections"):
                        if child.get("slack_parent") == key or (
                            child.get("auth_method") == "slack" and child.get("identity") == saved["identity"]
                        ):
                            keys.add(child.get("credential_key", child["id"]))
                            self.db.delete("connections", child["id"])
                    for cred in keys:
                        connectors.delete_secret(cred)
                elif saved.get("slack_parent"):
                    raise ValueError("Manage channels through their Slack workspace.")
                elif saved.get("auth_method") == "gh_account":
                    for child in self.db.rows("connections"):
                        if child.get("github_parent") == key:
                            if child.get("auth_method") == "github_cli":
                                connectors.delete_secret(child["id"])
                            self.db.delete("connections", child["id"])
                elif saved.get("github_parent"):
                    raise ValueError("Manage this repository through its GitHub account.")
                elif saved.get("credential_key"):
                    self.release_shared_credential(saved)
                elif saved.get("auth_method") != "gh_repository":
                    connectors.delete_secret(key)
                self.db.delete("connections", key)
                self.db.log("Disconnected", saved["label"], connection=key)
                for t in self.db.rows("tasks"):
                    e = self.db.get("events", t.get("event", "")) if t["status"] == "backlog" else None
                    if e and not self.db.get("connections", e["connection"]):
                        t.update(status="closed", reason="Its account was disconnected before inspection.")
                        self.save(t, t["reason"])
            elif op in {"accept_skill", "revert_skill", "reject_skill"}:
                self.skill_decision(op, key)
            elif op == "demo":
                if not any(t.get("sample") for t in self.db.rows("tasks")):
                    self.add_project("Sample workspace", "")
                    for title, kind in [
                        ("Reply to the release thread", "draft"),
                        ("Clarify the release date", "question"),
                    ]:
                        self.new_task(
                            title,
                            "Sample workspace",
                            "Synthetic activity for exploring the local approval flow.",
                            source="Sample",
                            kind="reply",
                            sample=True,
                            sample_kind=kind,
                        )
            elif op in {"feedback", "answer", "retry", "dismiss", "close_task", "reconcile"}:
                t = self.db.get("tasks", key)
                if not t:
                    raise ValueError("Task was not found.")
                if t["status"] in BUSY and op != "reconcile":
                    raise ValueError("Resolve the delivery outcome first.")
                if op == "reconcile":
                    if (
                        t["status"] != "uncertain"
                        or t["version"] != d.get("version")
                        or type(d.get("delivered")) is not bool
                    ):
                        raise ValueError("Review the current uncertain delivery.")
                    if d["delivered"]:
                        milestones = {}
                        receipt = "Delivery verified by user"
                        if t.get("operation") == "publish branch":
                            conn = self.db.get("connections", t["github"])
                            milestones = bugflow.reconcile_branch(t, conn, connectors.github_request)
                        elif t.get("operation") in {"create issue", "create pull request"}:
                            number = int(d.get("number") or 0)
                            if number <= 0:
                                raise ValueError("Enter the verified issue or pull request number.")
                            conn = self.db.get("connections", t["github"])
                            typ = "issue" if t["operation"] == "create issue" else "pr"
                            milestones = {typ: number, "repository": conn["config"]["repository"]}
                            if typ == "pr":
                                milestones["url"] = (
                                    f"https://github.com/{conn['config']['repository']}/pull/{number}"
                                )
                        elif t.get("operation") == "submit PR review":
                            number = int(d.get("number") or 0)
                            if number <= 0:
                                raise ValueError("Enter the GitHub review ID.")
                            conn = self.db.get("connections", t["github"])
                            review = connectors.github_request(conn, "GET", f"pulls/{t['milestones']['pr']}/reviews/{number}")
                            receipt = bugflow.review_receipt(t, review)
                        self.finish_delivery(t, receipt, milestones)
                    else:
                        t["status"] = "review"
                        self.save(t, "User verified absence of write")
                elif op == "close_task":
                    if t["status"] != "closed":
                        self.remember_undo(t)
                        t.update(status="closed", draft="", question="", reason="Closed by you")
                        self.save(t, "Closed by user")
                        self.context.interaction("closed", "Closed this task as handled by me: " + t["title"], t)
                elif t["status"] == "closed":
                    raise ValueError("This task is closed.")
                elif op == "dismiss":
                    self.remember_undo(t)
                    t.update(status="dismissed", draft="", question="")
                    self.save(t, "Dismissed by user")
                    self.context.interaction("dismissed", "Dismissed this task: " + t["title"], t)
                elif op == "retry":
                    waiting_retry = t["status"] == "scheduled" and t.get("failure_retries")
                    if t["status"] not in {"failed", "question"} and not waiting_retry:
                        raise ValueError("Only failed tasks or tasks awaiting an answer can be retried.")
                    t.update(status="queued", question="", decision_id="", repository_question=False, due=0, checkout_retries=0)
                    for spent in ("agent_retries", "budget_continuations", "failure_retries"):
                        t.pop(spent, None)
                    self.save(t, "Retry requested")
                else:
                    if op == "answer" and t["status"] != "question":
                        raise ValueError("Question has already been answered.")
                    if op == "answer" and ("version" in d or "choice" in d) and d.get("version") != t["version"]:
                        raise ValueError("The question changed. Open the latest question before answering.")
                    choice = None
                    if op == "answer" and "choice" in d:
                        index = d["choice"]
                        choices = t.get("answer_choices", [])
                        if type(index) is not int or not 0 <= index < len(choices):
                            raise ValueError("Choose one of the displayed answers.")
                        choice = choices[index]
                        text = choice.get("value", choice["label"])
                    else:
                        text = required(d, "text")
                    if t["status"] in TERMINAL and not (op == "feedback" and t["status"] == "done"):
                        raise ValueError("This task is closed.")
                    if op == "answer" and t.get("calendar_question"):
                        if text not in self.calendars():
                            raise ValueError("Enter the email address of a connected Calendar account.")
                        t["feedback"].append(dict(question=t["question"], answer=text))
                        t.update(
                            status="queued",
                            calendar_choice=text,
                            calendar_question=False,
                            question="",
                            due=0,
                            new_feedback="",
                        )
                        self.save(t, "Selected Google Calendar account")
                        self.wake.set()
                        return
                    if op == "answer" and t.get("repository_question"):
                        conn = self.step_source(t)
                        paths = self.repository_candidates(t, conn)
                        if d.get("picked_folder") is True and text not in paths:
                            if d.get("version") != t["version"] or not Path(text).is_absolute():
                                raise ValueError("Open the current question and choose a local checkout.")
                            text = str(worker.check_checkout_root(text))
                            if Path(text).is_relative_to(self.db.root.resolve()):
                                raise ValueError("Choose a checkout outside the app’s private storage.")
                            if self.scope.task(t) or self.scope.checkout(text):
                                raise ValueError("This checkout is ignored.")
                            if conn and conn["kind"] == "github" and bugflow.checkout_repository(text) != conn["config"]["repository"].casefold():
                                raise ValueError("Choose a checkout of " + conn["config"]["repository"] + ".")
                            project = self.db.get("projects", t["project"])
                            self.add_project(project["name"], [*project["repos"], text])
                        elif text not in paths:
                            raise ValueError("Choose a matching local checkout for this task.")
                        t["feedback"].append({"question": t["question"], "answer": text})
                        t.update(
                            status="queued",
                            repository=text,
                            repository_question=False,
                            decision_id="",
                            draft="",
                            question="",
                            due=0,
                        )
                        self.save(t, "Selected repository: " + text)
                        self.wake.set()
                        return
                    entry = {"question": t["question"], "answer": text} if op == "answer" else {"text": text}
                    if choice:
                        entry["detail"] = choice["detail"]
                    t["feedback"].append(entry)
                    # Feedback on a finished task sends it back to its agent.
                    t.update(status="queued", draft="", question="", due=0, review_round=0, new_feedback="" if choice else text,
                             unread=False)
                    t.pop("undo", None)
                    self.save(t, text)
                    self.context.interaction(
                        "answer" if op == "answer" else "correction",
                        f"Asked: {entry['question']}\nAnswered: {text}" if op == "answer" else text, t,
                    )
                    if op == "answer" and t.get("decision_id"):
                        for dependent in self.db.rows("tasks"):
                            if (
                                dependent["status"] == "question"
                                and dependent.get("decision_id") == t["decision_id"]
                            ):
                                dependent["feedback"].append(entry)
                                dependent.update(status="queued", question="", due=0)
                                self.save(dependent, "Shared answer: " + text)
            else:
                raise ValueError("Unknown action")
        self.wake.set()

    def pick(self, d):
        """Run one numbered option of a row, resolved by id against the version on screen."""
        key = required(d, "id", 100)
        with self.dispatch_lock:
            t = self.db.get("tasks", key)
            if not t:
                raise ValueError("Task was not found.")
            if d.get("version") != t["version"]:
                raise ValueError("This task changed. Choose from its current options.")
            chosen = next((o for o in inbox.options(t) if o["id"] == d.get("option")), None)
            if not chosen:
                raise ValueError("Choose one of the displayed options.")
            kind, _, index = chosen["id"].partition(":")
            if kind == "approve":
                return self.approve(key, t["version"])
            if kind == "answer":
                return self.action(dict(op="answer", id=key, choice=int(index), version=t["version"]))
            if kind == "local":
                o = t["agent_options"][int(index)]
                return self.action(dict(op="feedback", id=key, text=o["label"] + (". " + o["detail"] if o.get("detail") else "")))
            if kind in {"retry", "seen"}:
                return self.action(dict(op=kind, id=key))
            if kind == "close":
                return self.action(dict(op="close_task", id=key))
            raise ValueError("Use the control on the task for this option.")
