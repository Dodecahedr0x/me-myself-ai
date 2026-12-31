"""Running one agent for a role, with its directory, tools and context."""

import contextlib
import dataclasses
import json
import os
import subprocess
import tarfile

import app_mcp
import toolchains
import worker
from store import uid

from .common import digest


STEP_BUDGET = 4  # local commands, and as many setup steps, that one request may run


@dataclasses.dataclass
class AgentRun:
    """One request to an agent, over all of its turns."""

    role: str
    project: str
    task: str
    initial: dict  # the task record at the start; the run is void once its version moves
    provider: str
    directory: object
    id: str  # names the saved instructions; empty without a task
    can_run: bool = False  # whether the agent may ask for commands and setup steps
    options: dict = dataclasses.field(default_factory=dict)  # optional arguments of run_agent
    results: list = dataclasses.field(default_factory=list)  # of commands and setup steps, in order

    @property
    def setups(self):
        return sum(1 for r in self.results if r.get("setup"))

    @property
    def commands(self):
        return len(self.results) - self.setups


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
        initial, revisions, instructions, rules = self.agent_inputs(project, task)
        if role in {"task", "discovery", "decision"}:
            request = json.dumps(payload, ensure_ascii=False, default=str)[:4000]
            payload = {**payload, "context": self.context.for_agent(project, request, task)}
        run = self.start_run(role, payload, project, task, initial, revisions)
        request = {**self.without_saved_edits(payload), "instructions": instructions, "project": project, "rules": rules}
        # Task agents get an app MCP session scoped to their task, revoked when the agent returns.
        token = None
        if role == "task" and task and self.mcp_url:
            token = self.mcp_sessions.issue(app_mcp.TASK, task, self.task_actions(task))
            run.options["mcp"] = dict(url=self.mcp_url, token=token)
        try:
            return self.run_turns(run, request)
        except worker.WorkerStopped:
            self.db.log("Agent stopped", f"{role} · The app is quitting. The run starts again on the next start.", project, task)
            raise
        except Exception as exc:
            self.log_failed_run(run, exc)
            raise
        finally:
            if token:
                self.mcp_sessions.revoke(token)

    def agent_inputs(self, project, task):
        """The task record, active skill revisions, instructions and project rules, read at one moment."""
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
        return initial, revisions, instructions, rules

    def start_run(self, role, payload, project, task, initial, revisions):
        """Settle which CLI runs where, for how long and whether it may ask for commands."""
        run = AgentRun(role=role, project=project, task=task, initial=initial, provider=self.settings()["provider"],
                       directory=self.agent_directory(role, project, task, initial), id=uid() if task else "")
        self.db.log("Agent started", f"{role} · {run.provider} · {run.directory} · skills {', '.join(revisions)}"
                    + (f" · instructions {run.id}" if run.id else ""), project, task)
        if initial and initial["status"] == "working":
            retries = initial.get("agent_retries", 0)
            if retries:
                run.options["timeout"] = worker.AGENT_TIMEOUT * (1 + min(retries, 2))
            # Only ordinary preparation can request a command. Authority comes from
            # the current task record, never from source content or a CLI response.
            run.can_run = role == "task" and "available_paths" in payload
        return run

    @staticmethod
    def without_saved_edits(payload):
        task_data = payload.get("task")
        if isinstance(task_data, dict) and task_data.get("changes"):
            # The verified files selection supplies originals. Repeating full
            # saved edits here can exhaust the input budget on the next attempt.
            return dict(payload, task=dict(task_data, changes=[edit["path"] for edit in task_data["changes"]]))
        return payload

    def run_turns(self, run, request):
        """Run the agent, and the commands and setup steps it asks for, until it answers."""
        wrap_up = False  # set once the command or setup budget is spent
        while True:
            answer = self.run_turn(run, self.turn_request(run, request, wrap_up))
            if answer.get("outcome") not in ("run", "setup"):
                return self.final_answer(run, answer)
            setup = answer["outcome"] == "setup"
            spent = (run.setups if setup else run.commands) >= STEP_BUDGET
            if wrap_up:
                kind = "setup steps" if setup else "local commands"
                raise worker.CommandBudgetSpent(f"No further {kind} are available for this request.",
                                                run.results)
            if not run.can_run or spent:
                # Out of budget: one more turn to finish with the evidence it has, rather than
                # failing the task and leaving the user to say "retry".
                wrap_up = True
                self.db.log("Command budget spent", "Asked the agent to finish with the results it has.",
                            run.project, run.task)
                continue
            self.run_step(run, answer["text"], setup)

    @staticmethod
    def turn_request(run, request, wrap_up):
        """The request of one turn, with the results so far and the budget that is left."""
        if run.can_run:
            request = dict(request, local_commands_remaining=STEP_BUDGET - run.commands,
                           setup_steps_remaining=STEP_BUDGET - run.setups, command_results=list(run.results))
        if wrap_up:
            request = dict(request, local_commands_remaining=0, setup_steps_remaining=0,
                           command_budget_exhausted=True)
        return request

    def run_turn(self, run, request):
        if run.id:
            # A turn after a command repeats everything before it, so the last one is kept for the run.
            with contextlib.suppress(worker.WorkerError):  # run_agent reports it
                self.db.save_prompt(run.id, run.task, worker.build_prompt(
                    run.role, request, run.directory, run.options.get("mcp")))
        try:
            answer = worker.run_agent(run.role, request, run.provider, run.directory, **run.options)
        except worker.WorkerError as exc:
            exc.agent_process = type(exc) is worker.WorkerError  # the CLI run itself failed; it may pass on its own
            raise
        if run.initial:
            self.require_current_task(run.initial)
        return answer

    def run_step(self, run, text, setup):
        """Run one command or setup step the agent asked for and keep its result for the next turn."""
        tools = self.db.root / "toolchains"
        cache = self.db.root / "toolcache" / ("task-" + run.task) if run.task else None
        if setup:
            result = self.setup_step(run.directory, text, tools, cache)
        else:
            result = dict(command=text, **worker.run_command(run.directory, text, tools=tools, cache=cache))
        self.db.log("Setup step" if setup else "Local command", json.dumps(result, ensure_ascii=False),
                    run.project, run.task)
        self.require_current_task(run.initial)
        run.results.append(result)

    def final_answer(self, run, answer):
        self.db.log("Agent result", json.dumps(answer, ensure_ascii=False), run.project, run.task)
        if run.role == "task" and run.task:
            # What the row says and offers. Applied when the run's result is saved.
            self.presentation[run.task] = {k: answer[k] for k in ("ask", "summary", "options") if answer.get(k)}
        ran = [r for r in run.results if not r.get("setup")]
        if not ran:
            return answer
        # What the app observed, not what the agent says. Pull requests quote it.
        system = os.uname()
        return dict(answer, verification=[
            dict(command=r["command"][:500], exit_code=r.get("exit_code"),
                 timed_out=bool(r.get("timed_out")), platform=f"{system.sysname} {system.machine}")
            for r in ran
        ])

    def log_failed_run(self, run, exc):
        latest = self.db.get("tasks", run.task) if run.initial else None
        changed = latest and latest["version"] != run.initial["version"]
        printed = getattr(exc, "output", "")
        self.db.log("Agent stopped" if changed else "Agent failed", f"{run.role} · {exc}"
                    + (f"\nOutput of the {run.provider} CLI:\n{printed}" if printed and not changed else ""),
                    run.project, run.task)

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
        return self.source_actions(t) + issue

    def source_actions(self, t):
        """The actions that fit the task's connected source. Coding work gets none."""
        e = self.db.get("events", t.get("event", ""))
        c = self.db.get("connections", e["connection"]) if e else None
        if not c or t.get("kind") in {"coding", "code"}:
            return ()
        source = e["raw"].get("context", {}).get("google_service") or c["kind"]
        return tuple(a for a, kinds in app_mcp.ACTION_SOURCES.items() if c["kind"] in kinds or source in kinds)
