"""What the user can do from the dashboard: one table of operations, and those without a module of their own."""

import agents
import bugflow
import inbox
import selfcheck
import worker

from .common import SOURCE_ROOT, required, valid_priority
from .connection_actions import ConnectionActions
from .project_actions import ProjectActions


class Actions:
    def action(self, d):
        op = required(d, "op", 40)
        if op.startswith("auth_"):
            return self.signins.action(d)
        if op.startswith(("setup_", "vps_")):
            return self.setup_action(op, d)
        if op.startswith("instance_") or op == "move":
            return self.instance_action(op, d)
        if op in self.DIRECT_OPS:
            return self.DIRECT_OPS[op](self, d)
        with self.dispatch_lock, self.db.atomic():
            result = self.apply_change(op, d)
        self.wake.set()
        return result

    def apply_change(self, op, d):
        if op in self.TASK_CHANGES:
            t = self.db.get("tasks", d.get("id", ""))
            if not t:
                raise ValueError("Task was not found.")
            return self.TASK_CHANGES[op](self, t, d)
        if op in self.CHANGES:
            return self.CHANGES[op](self, d)
        raise ValueError("Unknown action")

    def install_hermes(self, d):
        self.agents.hermes.ensure_async()

    def check_folder_access(self, d):
        path = required(d, "path")
        if not any(path in p["repos"] for p in self.db.rows("projects")):
            raise ValueError("Choose a folder registered under Projects.")
        worker.check_checkout_root(path)
        self.repository_recheck.set()
        self.wake.set()

    def configure_suggestions(self, d):
        self.suggestions.configure(d)

    def scan_suggestions(self, d):
        self.suggestions.next_scan = 0
        self.wake.set()

    def start_suggestion(self, d):
        self.suggestions.decide(d.get("id", ""), True)

    def dismiss_suggestion(self, d):
        self.suggestions.decide(d.get("id", ""), False)

    def connect_source(self, d):
        self.connect(d)
        self.wake.set()

    def remove_learning(self, d):
        self.context.remove(d.get("id", ""))

    def retire_context(self, d, restore=False):
        self.context.retire(d.get("id", ""), d.get("reason") or "Retired in the dashboard", "user", restore)

    def restore_context(self, d):
        self.retire_context(d, restore=True)

    def cancel_schedule(self, d):
        self.context.cancel_schedule(d.get("id", ""), d.get("reason"), "user")

    # Operations that wait on other programs or services, or that take their own locks: handler(engine, request).
    DIRECT_OPS = {
        "orchestrator_prompt": lambda self, d: self.orchestrator.ask(d.get("text")),
        "orchestrator_settings": lambda self, d: self.orchestrator.configure(d),
        "agent_sign_in": lambda self, d: self.agents.open_sign_in(required(d, "agent", 16)),
        "hermes_install": install_hermes,
        "hermes_dashboard": lambda self, d: self.agents.open_dashboard(),
        "check_folder_access": check_folder_access,
        "connect_app_repo": ConnectionActions.connect_app_repository,
        "chat_source_config": lambda self, d: self.suggestions.configure_chat(d),
        "suggestion_config": configure_suggestions,
        "suggestion_scan": scan_suggestions,
        "suggestion_start": start_suggestion,
        "suggestion_dismiss": dismiss_suggestion,
        "github_browse": ConnectionActions.browse_github,
        "github_review_item": ConnectionActions.review_github_item,
        "approve": lambda self, d: self.approve(d.get("id", ""), d.get("version")),
        "pick": lambda self, d: self.pick(d),
        "trust": lambda self, d: self.trust(d),
        "task_diff": lambda self, d: self.task_diff(d.get("id", "")),
        "connect": connect_source,
        "learning_remove": remove_learning,
        "context_retire": retire_context,
        "context_restore": restore_context,
        "schedule_cancel": cancel_schedule,
        "ignorelist": ProjectActions.set_ignorelist,
        "set_exclusion": ProjectActions.set_exclusion,
    }

    def ensure_app_project(self):
        """The project that work on the app itself belongs to, with the running checkout when it is one."""
        if self.db.get("projects", selfcheck.PROJECT):
            return
        paths = []
        if (SOURCE_ROOT / ".git").exists() and bugflow.checkout_repository(SOURCE_ROOT) == selfcheck.REPOSITORY.casefold():
            paths.append(str(SOURCE_ROOT))
        self.add_project(selfcheck.PROJECT, paths, self.global_project)

    def start_self_check(self, d):
        self.ensure_app_project()
        if not any(t.get("special") == "self_check" and t["status"] in {"queued", "working"}
                   for t in self.db.rows("tasks")):
            self.new_task("Test MeMyselfAI", selfcheck.PROJECT, source="App testing", special="self_check")

    def report_app_finding(self, d):
        self.ensure_app_project()
        self.new_task(required(d, "title", 300), selfcheck.PROJECT, required(d, "body", 12000),
                      source="App testing", kind="bug", special="app_finding")

    def requested_task_fields(self, d):
        """The project and the optional priority of tasks the user writes."""
        project = required(d, "project", 180) if d.get("project") else self.global_project
        if not self.db.get("projects", project):
            raise ValueError("Choose an existing project.")
        if d.get("priority"):
            return project, dict(priority=valid_priority(d["priority"]), priority_by="user")
        return project, {}

    def create_task(self, d):
        project, fields = self.requested_task_fields(d)
        self.new_task(required(d, "title", 1000), project, str(d.get("body", "")), **fields)

    def compose_tasks(self, d):
        project, fields = self.requested_task_fields(d)
        items = inbox.split_compose(d.get("text"))
        for title, body in items:
            self.new_task(title, project, body, **fields)
        return {"created": len(items)}

    def report_missed_work(self, d):
        body = required(d, "text")
        self.new_task("Recover missed work", d.get("project") or self.global_project, body,
                      special="report", kind="recovery")

    def teach_style(self, d):
        body = required(d, "text")
        self.new_task("Learn a writing preference", d.get("project") or self.global_project, body,
                      special="style", kind="style")

    # Each setting the user can change: its name, what it accepts and the message for anything else.
    SETTING_CHECKS = (
        ("dry", lambda v: type(v) is bool, "Invalid dry mode setting."),
        ("provider", lambda v: v in worker.PROVIDERS, "Choose Claude Code or Codex CLI."),
        ("orchestrator_subscription", lambda v: v in agents.SUBSCRIPTIONS,
         "Choose the Claude or ChatGPT subscription for the orchestrator."),
        ("slots", lambda v: type(v) is int and 0 <= v <= 64,
         "Enter between 0 and 64 agent slots, or 0 for the default."),
        ("agent_review", lambda v: type(v) is bool, "Invalid agent review setting."),
        ("auto_repository", lambda v: type(v) is bool, "Invalid repository setting."),
        ("notifications", lambda v: type(v) is bool, "Invalid notification setting."),
        ("preference", lambda v: v in {"first", "overflow", "never"}, "Choose where tasks should run."),
    )

    def change_settings(self, d):
        s = self.settings()
        for field, accepts, message in self.SETTING_CHECKS:
            if field not in d:
                continue
            value = required(d, "provider", 16) if field == "provider" else d[field]
            if not accepts(value):
                raise ValueError(message)
            s[field] = value
        self.db.put("config", s)
        self.agents.cache = None
        self.db.log("Settings", f"Dry mode {'on' if s['dry'] else 'off'} · {s['provider']}")

    def accept_skill(self, d):
        self.skill_decision("accept_skill", d.get("id", ""))

    def revert_skill(self, d):
        self.skill_decision("revert_skill", d.get("id", ""))

    def reject_skill(self, d):
        self.skill_decision("reject_skill", d.get("id", ""))

    def add_sample_tasks(self, d):
        if any(t.get("sample") for t in self.db.rows("tasks")):
            return
        self.add_project("Sample workspace", "")
        for title, kind in [("Reply to the release thread", "draft"), ("Clarify the release date", "question")]:
            self.new_task(title, "Sample workspace", "Synthetic activity for exploring the local approval flow.",
                          source="Sample", kind="reply", sample=True, sample_kind=kind)

    # Operations that run in one transaction under the dispatch lock: handler(engine, request). Those on one
    # task are in TaskActions.TASK_CHANGES.
    CHANGES = {
        **ProjectActions.PROJECT_CHANGES,
        **ConnectionActions.CONNECTION_CHANGES,
        "self_check": start_self_check,
        "app_finding": report_app_finding,
        "task": create_task,
        "compose": compose_tasks,
        "report": report_missed_work,
        "style": teach_style,
        "settings": change_settings,
        "accept_skill": accept_skill,
        "revert_skill": revert_skill,
        "reject_skill": reject_skill,
        "demo": add_sample_tasks,
    }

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
            if chosen["id"].partition(":")[0] == "approve":
                return self.approve(key, t["version"])
            return self.action(self.option_request(t, chosen["id"]))

    @staticmethod
    def option_request(t, option):
        """The operation a row's option stands for."""
        kind, _, index = option.partition(":")
        if kind == "answer":
            return dict(op="answer", id=t["id"], choice=int(index), version=t["version"])
        if kind == "local":
            o = t["agent_options"][int(index)]
            return dict(op="feedback", id=t["id"], text=o["label"] + (". " + o["detail"] if o.get("detail") else ""))
        if kind in {"retry", "seen"}:
            return dict(op=kind, id=t["id"])
        if kind == "close":
            return dict(op="close_task", id=t["id"])
        raise ValueError("Use the control on the task for this option.")
