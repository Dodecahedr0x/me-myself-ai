"""What the dashboard reads: the state, one task, the activity log and a task diff."""

import json
import os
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
            self.shorten_texts(t)
        if self.instances.peers():
            record = self.instances.owner("task:" + t["id"])
            t["owner_here"] = bool(record and record["owner"] == self.instances.id)
            t["owner"] = self.instances.owner_name("task:" + t["id"])
        return t

    def shorten_texts(self, t):
        cut = sorted(k for k, v in t.items() if isinstance(v, str) and len(v) > self.PREVIEW)
        if not cut:
            return
        outline = self.branch_outline(t["draft"]) if "draft" in cut else None
        if outline:
            t["draft_outline"] = outline
        for k in cut:
            t[k] = t[k][: self.PREVIEW]
        t["truncated"] = cut

    def branch_outline(self, draft):
        """A branch proposal's draft is JSON; rows still name its file count and message."""
        try:
            data = json.loads(draft)
        except ValueError:
            return None
        if not isinstance(data, dict) or not isinstance(data.get("files"), list):
            return None
        return dict(files=len(data["files"]), message=str(data.get("message", ""))[: self.PREVIEW])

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
            self.describe_connections(connections)
            parents = self.activity_parents(connections)
            # The log is unbounded; send only the newest events and a summary.
            # See docs/specs/dashboard.md#responsiveness-with-a-large-activity-log.
            activity = self.db.activity_page(limit=50, parents=parents)["events"]
            activity_meta = self.db.activity_meta(parents)
            # The page polls this every few seconds, so tasks carry previews; /api/task has the full text.
            tasks = [self.dashboard_task(t, preview=True) for t in self.db.dashboard_tasks()]
            now = self.now()
            self.describe_rows(tasks, now)
            return dict(
                now=now,
                tasks=sorted(tasks, key=lambda t: t["created"], reverse=True),
                app_repository=selfcheck.REPOSITORY,
                app_version=os.environ.get("MEMYSELFAI_APP_VERSION", ""),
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

    def describe_connections(self, connections):
        """Add what the page shows with each connection: ignored, an account's repositories, another owner."""
        inventories = {}
        for source in connections:
            if self.scope.connection(source):
                source["status"] = "Ignored"
            if source.get("github_parent") and not source.get("unavailable"):
                inventories.setdefault(source["github_parent"], []).append(
                    {"name": source["config"]["repository"], "status": source["status"]}
                )
        paired = self.instances.peers()
        for c in connections:
            if c.get("auth_method") == "gh_account":
                c["repositories"] = inventories.get(c["id"], [])
            if paired and not self.owns("connection:" + c["id"]):
                c["owner"] = self.instances.owner_name("connection:" + c["id"])

    def describe_rows(self, tasks, now):
        """Add each task's place in the user's order, what it asks and its numbered options."""
        ranks = inbox.project_ranks(self.db.rows("projects"))
        for place, t in enumerate(sorted(tasks, key=lambda t: inbox.importance(t, ranks, now))):
            t.update(ask_line=inbox.ask(t), options=inbox.options(t, self.trustable(t)), urgent=inbox.urgent(t, now),
                     importance=place, needs_you=inbox.needs_you(t))

    def task_diff(self, key):
        """The task worktree's changes against its base, for the pane beside the card. Read-only."""
        worktree = (self.db.get("tasks", key) or {}).get("worktree")
        if not worktree or not Path(worktree).is_dir():
            raise ValueError("This task has no worktree on this instance.")
        try:
            text = self.worktree_changes(Path(worktree))
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("Could not read this task's changes.") from exc
        limit = 300_000
        return {"diff": text[:limit], "truncated": len(text) > limit}

    @staticmethod
    def worktree_changes(path):
        """Edits to tracked files, then the first 50 new files as added lines."""
        def git(*args):
            return subprocess.run(["git", "-C", str(path), *args], capture_output=True, timeout=20,
                                  check=True).stdout.decode("utf-8", "replace")

        parts = [git("diff", "--no-color", "--no-ext-diff", "HEAD")]
        for name in [n for n in git("ls-files", "--others", "--exclude-standard", "-z").split("\0") if n][:50]:
            file = path / name
            if file.is_file() and not file.is_symlink():
                text = file.read_bytes()[:100_000].decode("utf-8", "replace")
                parts.append(f"New file {name}\n" + "".join("+" + line + "\n" for line in text.splitlines()))
        return "\n".join(p for p in parts if p)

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
