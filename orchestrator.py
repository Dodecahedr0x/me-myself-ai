"""Scheduled Hermes runs: discovery sweeps, a morning digest and answers to the user's prompts.

Hermes acts only through the app MCP server with an orchestrator session that exists for one run.
See docs/specs/hermes-orchestrator.md.
"""

import datetime
import hashlib
import json
import os
import re
import signal
import subprocess
import threading
import uuid

import app_mcp
from prompts import hermes

SWEEP_SECONDS = 15 * 60
SETTLE_SECONDS = 60
MIN_GAP_SECONDS = 2 * 60
DIGEST_TIME = (8, 30)
CLEANUP_TIME = (7, 0)
RUN_TIMEOUT = 10 * 60
DEFAULT_BUDGET = 50
BACKOFF = (60, 300, 1800, 3600)
MAX_OUTPUT = 64 * 1024
THREAD_LIMIT = 200

TASK_LINK = re.compile(r"\]\(task:([A-Za-z0-9_-]{1,200})\)")
ATTENTION = ("review", "question", "failed", "uncertain")
MAX_REFS = 12


def _provider_message(text):
    """The message inside a provider's error, else the whole text."""
    match = re.search(r"'message': '([^']+)'", text)
    return (match.group(1) if match else text)[:500]


class Orchestrator:
    def __init__(self, engine):
        self.engine = engine
        self.db = engine.db
        self.lock = threading.Lock()
        self.process = None
        self.running = ""

    # Persistent state

    def config(self):
        row = self.db.get("config", "orchestrator")
        if not row:
            row = dict(id="orchestrator", enabled=True, budget=DEFAULT_BUDGET, last_sweep=0, signature="",
                       last_digest="", failures=0, retry_at=0, status="idle", error="", pending="")
        return row

    def save(self, **changes):
        with self.db.atomic():
            row = self.config()
            row.update(changes)
            self.db.put("config", row)
        return row

    def messages(self):
        return sorted(self.db.rows("orchestrator_thread"), key=lambda m: m["at"])

    def task_refs(self, text, attention=False):
        """Ids of real tasks linked as task:<id>, in order; with attention, every task that needs the user."""
        refs = []
        for ident in TASK_LINK.findall(text):
            if ident not in refs and self.db.get("tasks", ident):
                refs.append(ident)
        if attention:
            waiting = sorted((t for t in self.db.rows("tasks") if t["status"] in ATTENTION),
                             key=lambda t: t["created"], reverse=True)
            refs += [t["id"] for t in waiting if t["id"] not in refs]
        return refs[:MAX_REFS]

    def add_message(self, role, text, tasks=()):
        with self.db.atomic():
            self.db.put("orchestrator_thread", dict(id=uuid.uuid4().hex, at=self.engine.now(), role=role, text=text,
                                                    tasks=list(tasks)))
            rows = self.messages()
            for old in rows[: max(0, len(rows) - THREAD_LIMIT)]:
                self.db.delete("orchestrator_thread", old["id"])

    def today_start(self):
        local = datetime.datetime.fromtimestamp(self.engine.now()).astimezone()
        return local.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()

    def used_today(self):
        start = self.today_start()
        return sum(1 for t in self.engine.rows_unless_changed("tasks")
                   if t.get("origin") == "orchestrator" and t.get("dispatched", t["created"]) >= start)

    def remaining(self):
        return max(0, int(self.config().get("budget", DEFAULT_BUDGET)) - self.used_today())

    def state(self):
        c = self.config()
        return dict(
            enabled=c["enabled"], status=self.running or c["status"], error=c["error"], budget=c["budget"],
            used_today=self.used_today(), last_sweep=c["last_sweep"], pending=bool(c["pending"]),
            messages=self.messages()[-30:],
        )

    # Scheduling

    def signature(self):
        events = sorted((e["id"], e.get("generation", 0)) for e in self.engine.rows_unless_changed("events"))
        tasks = sorted((t["id"], t["status"]) for t in self.engine.rows_unless_changed("tasks"))
        # A new interaction to learn from makes a sweep due even when nothing else changed.
        learn = sorted(i["id"] for i in self.engine.context.pending_interactions())
        return hashlib.sha256(json.dumps([events, tasks, learn]).encode()).hexdigest()

    def due(self, now):
        c = self.config()
        if not c["enabled"] or not self.engine.mcp_url or self.running or now < c.get("retry_at", 0):
            return None
        if c["pending"]:
            return "prompt"
        local = datetime.datetime.fromtimestamp(now).astimezone()
        today, clock = local.date().isoformat(), (local.hour, local.minute)
        if clock >= DIGEST_TIME and c["last_digest"] != today:
            return "digest"
        if (clock >= CLEANUP_TIME and c.get("last_cleanup") != today
                and any(self.engine.context.stale(e) for e in self.db.rows("context"))):
            return "cleanup"
        return "sweep" if self._sweep_due(c, now) else None

    def _sweep_due(self, c, now):
        if now - c["last_sweep"] < MIN_GAP_SECONDS or self.signature() == c["signature"]:
            return False
        newest = max((e["raw"].get("timestamp", 0) for e in self.db.rows("events")), default=0)
        newest = max([newest, *(i["at"] for i in self.engine.context.pending_interactions())])
        settled = now - newest >= SETTLE_SECONDS
        return now - c["last_sweep"] >= SWEEP_SECONDS or (settled and newest > c["last_sweep"])

    def ask(self, text):
        if not isinstance(text, str) or not text.strip() or len(text) > 4000:
            raise ValueError("Write a message for your assistant.")
        c = self.config()
        if c["pending"]:
            raise ValueError("Your assistant is still answering your last message.")
        self.add_message("user", text.strip())
        self.engine.context.interaction("chat", text.strip())
        self.save(pending=text.strip(), retry_at=0)
        self.engine.wake.set()

    def configure(self, data):
        changes = {}
        if "enabled" in data:
            if type(data["enabled"]) is not bool:
                raise ValueError("Invalid orchestrator setting.")
            changes["enabled"] = data["enabled"]
        if "budget" in data:
            budget = data["budget"]
            if type(budget) is not int or not 0 <= budget <= 500:
                raise ValueError("Choose a daily limit from 0 to 500.")
            changes["budget"] = budget
        if data.get("run_now"):
            changes.update(signature="", last_sweep=0, retry_at=0)
        self.save(**changes)
        self.engine.wake.set()

    # Running Hermes

    def prompt(self, purpose, c):
        now = datetime.datetime.fromtimestamp(self.engine.now()).astimezone()
        messages = self.messages() if purpose == "prompt" else ()
        return hermes.render(purpose, self.remaining(), now, messages, c.get("pending", ""))

    def run(self, purpose):
        if not self.lock.acquire(blocking=False):
            return
        try:
            self.running = {"sweep": "sweeping", "digest": "writing digest", "cleanup": "cleaning context",
                            "prompt": "answering"}[purpose]
            self._run(purpose)
        finally:
            self.running = ""
            self.process = None
            self.lock.release()
            self.engine.wake.set()

    def _run(self, purpose):
        c = self.config()
        reason = self._unready_reason()
        if reason:
            self.save(status="waiting", error=reason, retry_at=self.engine.now() + BACKOFF[1])
            if purpose == "prompt":
                self.add_message("app", reason)
                self.save(pending="")
            return
        token = self.engine.mcp_sessions.issue(app_mcp.ORCHESTRATOR)
        # One path for every run: Hermes' gateway may keep the MCP bridge from an earlier run, and the
        # bridge reads this file on each call. Runs are serial, and the file is removed after each.
        token_file = self.engine.db.root / "hermes" / "mcp-token"
        try:
            self._write_token(token_file, token)
            answer = self._ask_hermes(purpose, c, token_file)
        except Exception as exc:
            self._record_failure(purpose, c, exc)
            return
        finally:
            self.engine.agents.hermes.stop_gateway()
            self.engine.mcp_sessions.revoke(token)
            try:
                token_file.unlink()
            except OSError:
                pass
        self._record_answer(purpose, answer)

    def _unready_reason(self):
        """Why Hermes cannot run now, or an empty text."""
        hermes = next((h for h in self.engine.agents.inventory()["harnesses"] if h["id"] == "hermes"), {})
        if hermes.get("state") == "ready":
            return ""
        return {"sign_in": "Hermes needs you to sign in (Settings → Agents).",
                "not_installed": "Hermes is not installed.",
                "unsupported_version": "This Hermes version is not supported."}.get(
            hermes.get("state"), "Hermes is not available.")

    @staticmethod
    def _write_token(token_file, token):
        token_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = token_file.with_name("mcp-token." + uuid.uuid4().hex)
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(token)
        os.replace(temporary, token_file)

    def _ask_hermes(self, purpose, c, token_file):
        """Run Hermes once with the app's tools. Returns its answer, or raises with the reason."""
        entry = app_mcp.launch_config(self.engine.mcp_url, token_file)
        self.engine.agents.write_hermes_config([entry["command"], *entry["args"]], entry["env"])
        command, env = self.engine.agents.hermes_command(self.prompt(purpose, c))
        self.engine.agents.hermes.stop_gateway()  # Left from an earlier run or direct use.
        started = datetime.datetime.now()
        self.db.log("Orchestrator run", purpose)
        with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, env=env, cwd=token_file.parent,
                              start_new_session=True) as process:
            self.process = process
            try:
                out, err = process.communicate(timeout=RUN_TIMEOUT)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate()
                raise RuntimeError("Hermes did not finish within 10 minutes.") from None
        answer = out[:MAX_OUTPUT].decode("utf-8", "replace").strip()
        if process.returncode or not answer:
            tail = err[-2000:].decode("utf-8", "replace").strip().splitlines()
            # One-shot mode hides errors and exits 0; its log keeps the provider's message.
            reason = (tail[-1] if tail else "") or self.logged_error(started)
            raise RuntimeError(reason or f"Hermes exited with status {process.returncode} without an answer.")
        return answer

    def _record_failure(self, purpose, c, exc):
        failures = c.get("failures", 0) + 1
        delay = BACKOFF[min(failures, len(BACKOFF)) - 1]
        self.save(status="failed", error=str(exc)[:500], failures=failures, retry_at=self.engine.now() + delay)
        self.db.log("Orchestrator failed", f"{purpose}: {str(exc)[:500]}")
        if purpose == "prompt":
            self.add_message("app", "Your assistant could not answer: " + str(exc)[:300])
            self.save(pending="")

    def _record_answer(self, purpose, answer):
        changes = dict(status="idle", error="", failures=0, retry_at=0)
        today = datetime.datetime.fromtimestamp(self.engine.now()).astimezone().date().isoformat()
        if purpose == "sweep":
            # Taken after the run, so the work this sweep dispatched does not trigger another sweep.
            changes.update(last_sweep=self.engine.now(), signature=self.signature())
            self.db.log("Orchestrator sweep", answer[:4000])
        elif purpose == "cleanup":
            changes.update(last_cleanup=today)
            self.db.log("Orchestrator cleanup", answer[:4000])
        elif purpose == "digest":
            changes.update(last_digest=today)
            self.add_message("hermes", answer[:8000], self.task_refs(answer[:8000], attention=True))
        else:
            changes.update(pending="")
            self.add_message("hermes", answer[:8000], self.task_refs(answer[:8000]))
        self.save(**changes)

    def logged_error(self, since):
        """The provider error Hermes recorded during this run: a request dump, else its error log."""
        home = self.engine.db.root / "hermes"
        return self._dumped_error(home / "sessions", since) or self._error_in_log(home / "logs" / "errors.log", since)

    @staticmethod
    def _dumped_error(folder, since):
        dumps = sorted(folder.glob("request_dump_*.json"), key=lambda p: p.stat().st_mtime)
        for dump in reversed(dumps[-20:]):
            if datetime.datetime.fromtimestamp(dump.stat().st_mtime) < since:
                break
            try:
                error = json.loads(dump.read_text(errors="replace")).get("error") or {}
            except (OSError, ValueError):
                continue
            message = _provider_message(error.get("message", "") if isinstance(error, dict) else str(error))
            if message:
                return message
        return ""

    @staticmethod
    def _error_in_log(path, since):
        try:
            lines = path.read_text(errors="replace").splitlines()[-200:]
        except OSError:
            return ""
        for line in reversed(lines):
            try:
                at = datetime.datetime.strptime(line[:19], "%Y-%m-%d %H:%M:%S")
            except ValueError:
                continue
            if at < since.replace(microsecond=0):
                return ""
            if " ERROR " in line:
                return _provider_message(line.split(": ", 1)[-1])
        return ""

    def close(self):
        process = self.process
        if process and process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except OSError:
                pass
