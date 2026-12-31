"""What the dashboard reads: the state, one task, the activity log and a task diff."""

import json
import subprocess
import time
from pathlib import Path

import github_signin
import inbox
import selfcheck


class Dashboard:
    @staticmethod
    def activity_parents(connections):
        """Events of a GitHub repository or Slack channel belong to the account that owns it."""
        return {c["id"]: c.get("github_parent") or c.get("slack_parent") or c["id"] for c in connections}

    def activity_page(self, **filters):
        return self.db.activity_page(parents=self.activity_parents(self.db.rows("connections")), **filters)

    PREVIEW = 400

    def dashboard_task(self, t, preview=False):
        """A task as the page shows it. See docs/specs/dashboard.md#responsiveness-with-a-large-activity-log."""
        t.pop("changes", None)
        t.pop("discarded", None)
        t.pop("paused_state", None)
        if isinstance(t.get("payload"), dict):
            t["payload"] = {k: v for k, v in t["payload"].items() if k == "commit_id"}
        if preview:
            cut = sorted(k for k, v in t.items() if isinstance(v, str) and len(v) > self.PREVIEW)
            if "draft" in cut:
                # A branch proposal's draft is JSON; rows still name its file count and message.
                try:
                    data = json.loads(t["draft"])
                except ValueError:
                    data = None
                if isinstance(data, dict) and isinstance(data.get("files"), list):
                    t["draft_outline"] = dict(files=len(data["files"]), message=str(data.get("message", ""))[: self.PREVIEW])
            for k in cut:
                t[k] = t[k][: self.PREVIEW]
            if cut:
                t["truncated"] = cut
        if self.instances.peers():
            record = self.instances.owner("task:" + t["id"])
            t["owner_here"] = bool(record and record["owner"] == self.instances.id)
            t["owner"] = self.instances.owner_name("task:" + t["id"])
        return t

    def task_view(self, task_id):
        """One task with its full text, as opened in the page."""
        with self.db.lock:
            found = self.db.dashboard_tasks(str(task_id))
            return self.dashboard_task(found[0]) if found else None

    def rows_unless_changed(self, bucket):
        """The bucket's rows, parsed again only after a write. The rows are shared: change one only to save it,
        which voids this copy. See docs/specs/performance.md."""
        with self.db.lock:
            revision = self.db.revision(bucket)
            if self.unchanged.get(bucket, (None,))[0] != revision:
                self.unchanged[bucket] = (revision, self.db.rows(bucket))
            return self.unchanged[bucket][1]

    def state(self):
        with self.db.lock:
            connections = self.db.rows("connections")
            inventories = {}
            for source in connections:
                if self.scope.connection(source):
                    source["status"] = "Ignored"
                if source.get("github_parent") and not source.get("unavailable"):
                    inventories.setdefault(source["github_parent"], []).append(
                        {"name": source["config"]["repository"], "status": source["status"]}
                    )
            for c in connections:
                if c.get("auth_method") == "gh_account":
                    c["repositories"] = inventories.get(c["id"], [])
            parents = self.activity_parents(connections)
            # The log is unbounded; send only the newest events and a summary.
            # See docs/specs/dashboard.md#responsiveness-with-a-large-activity-log.
            activity = self.db.activity_page(limit=50, parents=parents)["events"]
            activity_meta = self.db.activity_meta(parents)
            # The page polls this every few seconds, so tasks carry previews; /api/task has the full text.
            tasks = [self.dashboard_task(t, preview=True) for t in self.db.dashboard_tasks()]
            now = self.now()
            ranks = inbox.project_ranks(self.db.rows("projects"))
            for place, t in enumerate(sorted(tasks, key=lambda t: inbox.importance(t, ranks, now))):
                t.update(ask_line=inbox.ask(t), options=inbox.options(t, self.trustable(t)), urgent=inbox.urgent(t, now),
                         importance=place, needs_you=inbox.needs_you(t))
            if self.instances.peers():
                for c in connections:
                    if not self.owns("connection:" + c["id"]):
                        c["owner"] = self.instances.owner_name("connection:" + c["id"])
            return dict(
                now=now,
                tasks=sorted(tasks, key=lambda t: t["created"], reverse=True),
                app_repository=selfcheck.REPOSITORY,
                activity=activity,
                activity_meta=activity_meta,
                connections=[
                    c for c in connections if not c.get("github_parent") and not c.get("slack_parent")
                ],
                rules=self.db.rows("rules"),
                settings=self.settings(),
                ignorelist=self.scope.config,
                **self.context.state(),
                skills=self.db.rows("skills")[::-1],
                suggestions=self.suggestions.state(),
                orchestrator=self.orchestrator.state(),
                instances=self.instances.state(),
                projects=sorted(self.db.rows("projects"), key=lambda p: not p.get("global")),
            )

    def task_diff(self, key):
        """The task worktree's changes against its base, for the pane beside the card. Read-only."""
        t = self.db.get("tasks", key)
        path = Path(t.get("worktree") or "") if t else None
        if not path or not t.get("worktree") or not path.is_dir():
            raise ValueError("This task has no worktree on this instance.")
        limit, parts = 300_000, []
        try:
            run = lambda *args: subprocess.run(["git", "-C", str(path), *args], capture_output=True, timeout=20,
                                               check=True).stdout.decode("utf-8", "replace")
            parts.append(run("diff", "--no-color", "--no-ext-diff", "HEAD"))
            for name in [n for n in run("ls-files", "--others", "--exclude-standard", "-z").split("\0") if n][:50]:
                file = path / name
                if file.is_file() and not file.is_symlink():
                    text = file.read_bytes()[:100_000].decode("utf-8", "replace")
                    parts.append(f"New file {name}\n" + "".join("+" + line + "\n" for line in text.splitlines()))
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("Could not read this task's changes.") from exc
        text = "\n".join(p for p in parts if p)
        return {"diff": text[:limit], "truncated": len(text) > limit}

    def gh_login(self):
        """The signed-in GitHub CLI account, if any, checked at most every two minutes."""
        at, login = self.gh_login_cache
        if time.monotonic() - at > 120:
            try:
                login = github_signin.active_login()
            except Exception:
                login = None
            self.gh_login_cache = (time.monotonic(), login)
        return login
