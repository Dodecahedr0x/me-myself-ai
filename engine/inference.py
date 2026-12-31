"""Running one agent for a role, with its directory, tools and context."""

import contextlib
import json
import os
import subprocess
import tarfile

import app_mcp
import toolchains
import worker
from store import uid

from .common import digest


class Inference:
    def agent_directory(self, role, project, key, task):
        # Discovery only reads activity and never needs the code. A task's checkout may also live on another
        # instance (a server path on this Mac), so opening it would fail on every re-read of the activity.
        if role != "discovery" and task and task.get("worktree") and task["project"] == project:
            return worker.resume_worktree(task["worktree"], self.db.root / "worktrees", task["id"], task.get("repository"))

        root = self.db.root.resolve() / "agent-workspaces"
        folder = root / ("task-" + digest(key) if key else "role-" + role)
        for directory in (root, folder):
            if directory.is_symlink():
                raise ValueError("The app workspace directory must not be a symbolic link.")
            directory.mkdir(mode=0o700, exist_ok=True)
        return folder

    def infer(self, role, payload, project, task=""):
        with self.db.lock:
            initial = self.db.get("tasks", task) if task else None
            if project in self.scope.projects or (initial and (
                initial["status"] in {"closed", "paused"} or self.scope.task(initial)
            )):
                raise ValueError("This task is closed or ignored.")
            revisions = [s["id"] for s in self.db.rows("skills") if s["active"]]
            instructions = {
                kind: (self.db.root / "skills" / (kind + ".md")).read_text() for kind in ("style", "workflow")
            }
            rules = [r for r in self.db.rows("rules") if r["project"] == project]
        if role in {"task", "discovery", "decision"}:
            request = json.dumps(payload, ensure_ascii=False, default=str)[:4000]
            payload = {**payload, "context": self.context.for_agent(project, request, task)}
        provider = self.settings()["provider"]
        directory = self.agent_directory(role, project, task, initial)
        run = uid() if task else ""
        self.db.log("Agent started", f"{role} · {provider} · {directory} · skills {', '.join(revisions)}"
                    + (f" · instructions {run}" if run else ""), project, task)
        task_data = payload.get("task")
        if isinstance(task_data, dict) and task_data.get("changes"):
            # The verified files selection supplies originals. Repeating full
            # saved edits here can exhaust the input budget on the next attempt.
            payload = dict(payload, task=dict(task_data, changes=[edit["path"] for edit in task_data["changes"]]))
        retries = initial.get("agent_retries", 0) if initial and initial["status"] == "working" else 0
        deadline = {"timeout": worker.AGENT_TIMEOUT * (1 + min(retries, 2))} if retries else {}
        request = {**payload, "instructions": instructions, "project": project, "rules": rules}
        # Only ordinary preparation can request a command. Authority comes from
        # the current task record, never from source content or a CLI response.
        can_run = role == "task" and initial and initial["status"] == "working" and "available_paths" in payload
        results = []
        setups = 0
        wrap_up = False  # set once the command or setup budget is spent
        tools = self.db.root / "toolchains"
        cache = self.db.root / "toolcache" / ("task-" + task) if task else None
        # Task agents get an app MCP session scoped to their task, revoked when the agent returns.
        token = None
        if role == "task" and task and self.mcp_url:
            token = self.mcp_sessions.issue(app_mcp.TASK, task, self.task_actions(task))
        mcp = dict(url=self.mcp_url, token=token) if token else None
        try:
            while True:
                commands = sum(1 for r in results if not r.get("setup"))
                if can_run:
                    request = dict(request, local_commands_remaining=4 - commands, setup_steps_remaining=4 - setups,
                                   command_results=list(results))
                if wrap_up:
                    request = dict(request, local_commands_remaining=0, setup_steps_remaining=0,
                                   command_budget_exhausted=True)
                if run:
                    # A turn after a command repeats everything before it, so the last one is kept for the run.
                    with contextlib.suppress(worker.WorkerError):  # run_agent reports it
                        self.db.save_prompt(run, task, worker.build_prompt(role, request, directory, mcp))
                try:
                    answer = worker.run_agent(role, request, provider, directory, **deadline, **({"mcp": mcp} if mcp else {}))
                except worker.WorkerError as exc:
                    exc.agent_process = type(exc) is worker.WorkerError  # the CLI run itself failed; it may pass on its own
                    raise
                if initial:
                    self.require_current_task(initial)
                if answer.get("outcome") not in ("run", "setup"):
                    self.db.log("Agent result", json.dumps(answer, ensure_ascii=False), project, task)
                    if role == "task" and task:
                        # What the row says and offers. Applied when the run's result is saved.
                        self.presentation[task] = {k: answer[k] for k in ("ask", "summary", "options") if answer.get(k)}
                    ran = [r for r in results if not r.get("setup")]
                    if ran:
                        # What the app observed, not what the agent says. Pull requests quote it.
                        system = os.uname()
                        answer = dict(answer, verification=[
                            dict(command=r["command"][:500], exit_code=r.get("exit_code"),
                                 timed_out=bool(r.get("timed_out")), platform=f"{system.sysname} {system.machine}")
                            for r in ran
                        ])
                    return answer
                spent = setups >= 4 if answer["outcome"] == "setup" else commands >= 4
                if wrap_up or not can_run or spent:
                    # Out of budget: one more turn to finish with the evidence it has, rather than
                    # failing the task and leaving the user to say "retry".
                    if wrap_up:
                        kind = "setup steps" if answer["outcome"] == "setup" else "local commands"
                        raise worker.CommandBudgetSpent(f"No further {kind} are available for this request.",
                                                        results)
                    wrap_up = True
                    self.db.log("Command budget spent", "Asked the agent to finish with the results it has.",
                                project, task)
                    continue
                if answer.get("outcome") == "setup":
                    setups += 1
                    result = self.setup_step(directory, answer["text"], tools, cache)
                    self.db.log("Setup step", json.dumps(result, ensure_ascii=False), project, task)
                    self.require_current_task(initial)
                    results.append(result)
                    continue
                command = answer["text"]
                result = dict(command=command, **worker.run_command(directory, command, tools=tools, cache=cache))
                self.db.log("Local command", json.dumps(result, ensure_ascii=False), project, task)
                self.require_current_task(initial)
                results.append(result)
        except worker.WorkerStopped:
            self.db.log("Agent stopped", f"{role} · The app is quitting. The run starts again on the next start.", project, task)
            raise
        except Exception as exc:
            latest = self.db.get("tasks", task) if initial else None
            changed = latest and latest["version"] != initial["version"]
            printed = getattr(exc, "output", "")
            self.db.log("Agent stopped" if changed else "Agent failed", f"{role} · {exc}"
                        + (f"\nOutput of the {provider} CLI:\n{printed}" if printed and not changed else ""), project, task)
            raise
        finally:
            if token:
                self.mcp_sessions.revoke(token)

    def setup_step(self, directory, text, tools, cache):
        """Install an official toolchain or fetch dependencies for a task agent, without asking the user.
        See "Toolchains and dependencies" in local-agent.md."""
        base = dict(command=text, setup=True)
        try:
            action, kind, folder = toolchains.parse(text, directory)
            if action == "install":
                with self.toolchain_lock:
                    detail = toolchains.install(tools, kind)
                return dict(base, exit_code=0, timed_out=False, truncated=False, output=detail)
            result = worker.run_command(directory, toolchains.fetch_command(kind, folder), tools=tools,
                                        cache=cache, network=True, cwd=folder, timeout=900)
            return dict(base, **result)
        except (toolchains.SetupError, worker.WorkerError, OSError, ValueError, KeyError, TypeError,
                tarfile.TarError, subprocess.SubprocessError) as exc:
            return dict(base, exit_code=1, timed_out=False, truncated=False, output=f"{type(exc).__name__}: {exc}")

    def task_actions(self, key):
        """Action tools a task agent may call: its declared type, or the kind of its source."""
        t = self.db.get("tasks", key) or {}
        if t.get("special") or t.get("kind") in {"bug", "bugfix"} or t.get("task_type") == "github_bug":
            return ()  # a bug files its issue through its own milestones
        issue = (app_mcp.ISSUE_ACTION,)
        declared = app_mcp.TASK_TYPES.get(t.get("task_type", ""))
        if declared:
            return declared["actions"] + issue
        e = self.db.get("events", t.get("event", ""))
        c = self.db.get("connections", e["connection"]) if e else None
        if not c or t.get("kind") in {"coding", "code"}:
            return issue
        source = e["raw"].get("context", {}).get("google_service") or c["kind"]
        return tuple(a for a, kinds in app_mcp.ACTION_SOURCES.items() if c["kind"] in kinds or source in kinds) + issue
