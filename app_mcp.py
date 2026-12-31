"""The app's own MCP server: the only interface agents and Hermes use to act in MemyselfAI.

Each agent session gets a token bound to a role (orchestrator or task) and, for a task agent,
to one task and the action kinds of its type. The service answers MCP JSON-RPC at its
loopback endpoint. Agents reach it through this file run as a stdio bridge. Agents never
receive connector credentials, and only the app's executor talks to providers.
See docs/specs/agents-and-app-mcp.md.
"""

import hashlib
import json
import os
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request

import context
from prompts.guidance import MCP_INSTRUCTIONS
from inbox import PRIORITIES

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
SESSION_SECONDS = 3600
MAX_TEXT = 20000
ORCHESTRATOR = "orchestrator"
TASK = "task"

# Declared task types. Each maps to the existing task kind and the action tools it may use.
TASK_TYPES = {
    "email_reply": {"kind": "reply", "actions": ("send_email",)},
    "chat_reply": {"kind": "reply", "actions": ("send_message",)},
    "github_comment": {"kind": "reply", "actions": ("comment", "close")},
    "github_bug": {"kind": "bug", "actions": ()},
    "follow_up": {"kind": "commitment", "actions": ("send_email", "send_message", "comment", "close")},
    "general": {"kind": "task", "actions": ()},
}
# Which connection kinds each action tool can deliver to.
ACTION_SOURCES = {"send_email": {"email", "gmail"}, "send_message": {"slack"}, "comment": {"github"},
                  "close": {"github"}}
REPLY_ACTIONS = tuple(ACTION_SOURCES)
# Filing a new GitHub issue in one of the task's project repositories. Every task but a bug task gets it.
ISSUE_ACTION = "create_issue"
# How a dispatched task can depend on others. See task-workflow.md#overlapping-and-dependent-tasks.
LINKS = ("after", "replaces")
GATED_ACTIONS = REPLY_ACTIONS + (ISSUE_ACTION,)


def _digest(*values):
    # Same as engine.digest, so decision IDs match questions raised by the engine.
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


class Refused(Exception):
    """A tool call outside the session's capabilities, shown to the agent as a tool error."""


class Session:
    def __init__(self, role, task="", actions=()):
        self.role = role
        self.task = task
        self.actions = frozenset(actions)
        self.expires = time.monotonic() + SESSION_SECONDS


class Sessions:
    def __init__(self):
        self.lock = threading.Lock()
        self.active = {}

    @staticmethod
    def _key(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def issue(self, role, task="", actions=()):
        if role not in (ORCHESTRATOR, TASK) or (role == TASK) != bool(task):
            raise ValueError("Invalid agent session.")
        token = secrets.token_urlsafe(32)
        with self.lock:
            self.active[self._key(token)] = Session(role, task, actions)
        return token

    def get(self, token):
        if not isinstance(token, str) or not token:
            return None
        with self.lock:
            session = self.active.get(self._key(token))
            if session and session.expires < time.monotonic():
                del self.active[self._key(token)]
                return None
            return session

    def revoke(self, token):
        with self.lock:
            self.active.pop(self._key(token), None)

    def revoke_task(self, task):
        with self.lock:
            for key in [k for k, s in self.active.items() if s.task == task]:
                del self.active[key]


def _schema(required=(), **properties):
    return {"type": "object", "properties": properties, "required": list(required),
            "additionalProperties": False}


_S = {"type": "string"}
_N = {"type": "integer", "minimum": 1, "maximum": 50}
_IDS = {"type": "array", "items": {"type": "string"}, "maxItems": 12}

# name: (roles, description, input schema)
TOOLS = {
    "list_tasks": ({ORCHESTRATOR, TASK}, "List tasks. A task agent sees only its own task.",
                   _schema(status=_S, limit=_N)),
    "read_task": ({ORCHESTRATOR, TASK}, "Read one task with its draft, question, result and history.",
                  _schema(["id"], id=_S)),
    "search_activity": ({ORCHESTRATOR}, "Search connected activity by words in its title or body.",
                        _schema(["query"], query=_S, limit=_N)),
    "read_item": ({ORCHESTRATOR, TASK}, "Read one activity item. A task agent can read only its own thread.",
                  _schema(["id"], id=_S)),
    "read_thread": ({TASK}, "Read this task's source message and the earlier messages in its thread.", _schema()),
    "list_projects": ({ORCHESTRATOR, TASK}, "List projects.", _schema()),
    "read_rules": ({ORCHESTRATOR}, "Read the decision rules of a project.", _schema(["project"], project=_S)),
    "dispatch_task": ({ORCHESTRATOR},
                      "Start a fresh task agent on one activity item. The agent investigates, does the work "
                      "or skips it if nothing is needed. Types: " + ", ".join(TASK_TYPES) + ". "
                      "after: ids of started tasks that must finish first. replaces: ids of started tasks that "
                      "this one makes obsolete.",
                      _schema(["type", "title", "evidence"], type={"type": "string", "enum": list(TASK_TYPES)},
                              title=_S, body=_S, project=_S, evidence=_S, after=_IDS, replaces=_IDS,
                              priority={"type": "string", "enum": list(PRIORITIES)})),
    "prioritize_task": ({ORCHESTRATOR}, "Set the priority of a ticket in the backlog or the todo list: urgent, "
                        "high, medium or low. Free agents take the highest priority first.",
                        _schema(["id", "priority", "reason"], id=_S,
                                priority={"type": "string", "enum": list(PRIORITIES)}, reason=_S)),
    "post_update": ({ORCHESTRATOR}, "Post an update for the user in the activity log.", _schema(["text"], text=_S)),
    "record_progress": ({TASK}, "Record a progress note on this task.", _schema(["note"], note=_S)),
    "ask_user": ({TASK}, "Ask the user one specific question. The task waits for the answer.",
                 _schema(["question"], question=_S)),
    "complete_task": ({TASK}, "Finish this task with a local result.", _schema(["summary"], summary=_S)),
    "skip_task": ({TASK}, "Skip this task, for example because someone else owns it.",
                  _schema(["reason"], reason=_S)),
    "send_email": ({TASK}, "Send the exact email reply text to this task's source thread. "
                   "The app decides whether it needs the user's review first.", _schema(["text"], text=_S)),
    "send_message": ({TASK}, "Send the exact chat reply text to this task's source thread. "
                     "The app decides whether it needs the user's review first.", _schema(["text"], text=_S)),
    "comment": ({TASK}, "Post the exact comment text on this task's GitHub issue or pull request. "
                "The app decides whether it needs the user's review first.", _schema(["text"], text=_S)),
    "close": ({TASK}, "Post the exact closing comment on this task's GitHub issue or pull request, then close it. "
              "The app decides whether it needs the user's review first.", _schema(["text"], text=_S)),
    ISSUE_ACTION: ({TASK}, "File a new GitHub issue with this exact title and body in one of this task's project "
                   "repositories (owner/name; required when there are several). Outside dry mode it is filed at "
                   "once; in dry mode the user reviews it first. Filing it completes the task.",
                   _schema(["title", "body"], title=_S, body=_S, repository=_S)),
}
# Shared context and schedules, curated by the orchestrator. See docs/specs/context-and-schedules.md.
CONTEXT_TOOLS = tuple(name for name in context.TOOLS if name != "activity_recent")
for _name in CONTEXT_TOOLS:
    TOOLS[_name] = ({ORCHESTRATOR}, *context.TOOLS[_name])


def _text(args, key, limit=MAX_TEXT, empty=False):
    value = args.get(key, "")
    if not isinstance(value, str) or (not empty and not value.strip()) or len(value) > limit:
        raise Refused(f"Invalid {key}.")
    return value


def _limit(args):
    value = args.get("limit", 20)
    return value if isinstance(value, int) and 1 <= value <= 50 else 20


def _task_summary(t):
    summary = {k: t.get(k, "") for k in ("id", "title", "project", "status", "source", "kind", "reason", "created",
                                         "priority", "priority_by", "destination")}
    return {**summary, **{k: t[k] for k in (*LINKS, "superseded_by") if t.get(k)}}


def _item(e, connection, sent_by_app=False):
    raw = e["raw"]
    return dict(
        id=e["id"],
        source=raw.get("context", {}).get("google_service") or (connection or {}).get("kind", ""),
        account=raw.get("account", ""),
        title=raw.get("title", "")[:300],
        body=raw.get("body", "")[:MAX_TEXT],
        author=raw.get("context", {}).get("author", ""),
        authored_by_user=bool(raw.get("authored")),
        # The app delivered this item itself (a reply a task sent). It records finished work, not a request.
        sent_by_app=sent_by_app,
        at=raw.get("timestamp"),
        url=raw.get("url", ""),
        project=e.get("project", ""),
        **_github_state(raw.get("context", {})),
    )


def _github_state(source):
    """Whether a GitHub item is a pull request, and if it is open, closed or merged."""
    if "is_pull_request" not in source:
        return {}
    return dict(is_pull_request=source["is_pull_request"],
                state="merged" if source.get("merged") else source.get("state", ""))


class Tools:
    """Tool implementations on top of the engine. Every call checks the session first."""

    def __init__(self, engine):
        self.engine = engine
        self.db = engine.db

    def visible(self, session):
        return [
            {"name": name, "description": description, "inputSchema": schema}
            for name, (roles, description, schema) in TOOLS.items()
            if session.role in roles and (name not in GATED_ACTIONS or name in session.actions)
        ]

    def call(self, session, name, args):
        if name not in TOOLS or session.role not in TOOLS[name][0]:
            raise Refused(f"{name} is not available to this agent.")
        if name in GATED_ACTIONS and name not in session.actions:
            raise Refused(f"{name} is not allowed for this task type.")
        if not isinstance(args, dict):
            raise Refused("Arguments must be an object.")
        if name in CONTEXT_TOOLS:
            try:
                return self.engine.context.call(name, args)
            except ValueError as exc:
                raise Refused(str(exc)) from None
        return getattr(self, name)(session, args)

    def own_task(self, session, key=None):
        key = session.task if key is None else key
        if session.role == TASK and key != session.task:
            raise Refused("A task agent can read only its own task.")
        t = self.db.get("tasks", key)
        if not t:
            raise Refused("Task not found.")
        return t

    def connection(self, e):
        return self.db.get("connections", e["connection"]) if e else None

    # Reads

    def list_tasks(self, session, args):
        status = args.get("status")
        rows = [self.own_task(session)] if session.role == TASK else self.db.rows("tasks")
        rows = [t for t in rows if not status or t["status"] == status]
        rows.sort(key=lambda t: t["created"], reverse=True)
        return [_task_summary(t) for t in rows[: _limit(args)]]

    def read_task(self, session, args):
        t = self.own_task(session, _text(args, "id", 200))
        keys = ("event", "body", "draft", "question", "result", "feedback", "commitments", "receipts", "account",
                "destination", "version")
        return {**_task_summary(t), **{k: t.get(k) for k in keys}}

    def search_activity(self, session, args):
        words = _text(args, "query", 300).casefold().split()
        hits = []
        for e in self.db.rows("events"):
            raw = e["raw"]
            text = (raw.get("title", "") + "\n" + raw.get("body", "")).casefold()
            if all(w in text for w in words):
                hits.append(e)
        hits.sort(key=lambda e: e["raw"].get("timestamp", 0), reverse=True)
        out = []
        for e in hits[: _limit(args)]:
            row = _item(e, self.connection(e), self.engine.previously_sent(e))
            row["body"] = row["body"][:600]
            out.append(row)
        return out

    def read_item(self, session, args):
        e = self.db.get("events", _text(args, "id", 200))
        if not e:
            raise Refused("Item not found.")
        if session.role == TASK:
            own = self.db.get("events", self.own_task(session).get("event", ""))
            if not own or not (e["id"] == own["id"] or self.engine.same_thread(own, e)):
                raise Refused("A task agent can read only items in its own thread.")
        return _item(e, self.connection(e), self.engine.previously_sent(e))

    def read_thread(self, session, args):
        e = self.db.get("events", self.own_task(session).get("event", ""))
        if not e:
            return {"source": None, "earlier": []}
        return {"source": _item(e, self.connection(e), self.engine.previously_sent(e)), "earlier": self.engine.thread_context(e)}

    def list_projects(self, session, args):
        return [{"name": p["name"], "parent": p.get("parent") or "", "global": bool(p.get("global"))}
                for p in self.db.rows("projects")]

    def read_rules(self, session, args):
        project = _text(args, "project", 200)
        return [{"kind": r["kind"], "mode": r["mode"]} for r in self.db.rows("rules") if r["project"] == project]

    # Orchestrator

    def _project(self, args):
        name = args.get("project") or self.engine.global_project
        if not isinstance(name, str) or not any(p["name"] == name for p in self.db.rows("projects")):
            raise Refused("Unknown project.")
        return name

    def _event(self, key):
        e = self.db.get("events", key) if isinstance(key, str) else None
        c = self.connection(e)
        if not e or not c or c.get("unavailable"):
            raise Refused("Activity item not found or its connection is unavailable.")
        if e["raw"].get("owned"):
            raise Refused("Someone else owns this work.")
        return e, c

    def _not_sent_by_app(self, e):
        # The app's own delivered reply comes back as activity but is never new work. Without this check the
        # orchestrator reads a posted PR description as the user's request and redoes the task.
        if self.engine.previously_sent(e):
            raise Refused("The app posted this item itself as a task's reply; it is not new work.")

    def spend(self, session):
        """A runaway guard on new tasks per day. Returning an existing task costs nothing."""
        orchestrator = getattr(self.engine, "orchestrator", None)
        if session.role == ORCHESTRATOR and orchestrator and orchestrator.remaining() <= 0:
            raise Refused("Today's safety limit on new tasks is reached. Stop dispatching; the next "
                          "sweep after midnight picks up what remains.")

    def dispatch_task(self, session, args):
        kind = args.get("type")
        if kind not in TASK_TYPES:
            raise Refused("Unknown task type.")
        e, c = self._event(args.get("evidence"))
        self._not_sent_by_app(e)
        title = _text(args, "title", 300)
        body = _text(args, "body", empty=True)
        project = self._project(args) if args.get("project") else e.get("project") or self.engine.global_project
        priority = args.get("priority")
        if priority is not None and priority not in PRIORITIES:
            raise Refused("Choose urgent, high, medium or low.")
        links = {name: self._task_ids(args, name, e["id"]) for name in LINKS}
        with self.engine.dispatch_lock, self.db.atomic():
            existing = self.db.get("tasks", e["id"])
            if existing and not self.engine.unpromoted(existing):
                return {"status": "exists", "task": existing["id"], "task_status": existing["status"]}
            if not self.engine.owns("connection:" + c["id"]):
                # Only the connection's owner creates tasks from its evidence. It picks this up after sync.
                if self.db.get("dispatch_requests", e["id"]):
                    return {"status": "exists", "task": e["id"], "task_status": "forwarded"}
                self.spend(session)
                self.db.put("dispatch_requests", dict(
                    id=e["id"], connection=c["id"], type=kind, title=title, body=body, project=project,
                    role=session.role, priority=priority, done=False, **links))
                return {"status": "forwarded", "task": e["id"],
                        "owner": self.engine.instances.owner_name("connection:" + c["id"])}
            self.spend(session)
            self._create(e, c, kind, title, body, project, session.role, priority, links)
        self.engine.wake.set()
        return {"status": "queued", "task": e["id"]}

    def _task_ids(self, args, name, own):
        """Tasks that a dispatch waits for or replaces. Only started ones count: their own links are fixed, so
        tasks can never wait for each other in a circle."""
        ids = args.get(name) or []
        if not isinstance(ids, list) or len(ids) > 12 or not all(isinstance(i, str) for i in ids):
            raise Refused(f"{name} must be a list of at most 12 task ids.")
        for ident in ids:
            t = self.db.get("tasks", ident)
            if not t or ident == own or self.engine.unpromoted(t):
                raise Refused(f"{ident} in {name} is not a started task. Use ids from list_tasks.")
        return list(dict.fromkeys(ids))

    def _create(self, e, c, kind, title, body, project, role, priority=None, links=None):
        """Put the item in Todo: promote its backlog ticket, or make one for an item without a ticket."""
        raw = e["raw"]
        fields = dict(kind=TASK_TYPES[kind]["kind"], task_type=kind, reason="Dispatched by the orchestrator",
                      origin=role, dispatched=self.engine.now(), **{k: v for k, v in (links or {}).items() if v})
        t = self.db.get("tasks", e["id"])
        if priority and (t or {}).get("priority_by") != "user":
            fields.update(priority=priority, priority_by=role)
        if t:
            self.engine.promote(t, "Promoted by the orchestrator", title=title, body=body or t["body"],
                                project=project, **fields)
            return
        self.engine.new_task(
            title, project, body, id=e["id"], event=e["id"], source=c["kind"],
            account=raw["account"], destination=raw["destination"], url=raw.get("url", ""), **fields,
        )

    def prioritize_task(self, session, args):
        t = self.own_task(session, _text(args, "id", 200))
        if t["status"] not in {"backlog", "queued", "scheduled"}:
            raise Refused("Only tickets in the backlog or the todo list have an order to change.")
        if t.get("priority_by") == "user":
            return {"status": "kept", "priority": t["priority"], "detail": "The user set this priority."}
        try:
            with self.engine.dispatch_lock, self.db.atomic():
                self.engine.prioritize(self.own_task(session, t["id"]), args.get("priority"), session.role,
                                       _text(args, "reason", 1000))
        except ValueError as exc:
            raise Refused(str(exc)) from None
        return {"status": "set", "priority": args["priority"]}

    def fulfil(self, request_id):
        """On the connection's owner: create the task another instance's orchestrator dispatched."""
        with self.engine.dispatch_lock, self.db.atomic():
            request = self.db.get("dispatch_requests", request_id)
            if not request or request.get("done") or not self.engine.owns("connection:" + request["connection"]):
                return
            e = self.db.get("events", request_id)
            c = self.db.get("connections", request["connection"])
            t = self.db.get("tasks", request_id)
            if e and c and (not t or self.engine.unpromoted(t)) and not self.engine.previously_sent(e):
                known = any(p["name"] == request["project"] for p in self.db.rows("projects"))
                project = request["project"] if known else e.get("project") or self.engine.global_project
                self._create(e, c, request["type"], request["title"], request["body"], project, request["role"],
                             request.get("priority"), {k: request.get(k) for k in LINKS})
            self.db.put("dispatch_requests", {**request, "done": True})
        self.engine.wake.set()

    def post_update(self, session, args):
        self.db.log("Orchestrator update", _text(args, "text", 4000))
        return {"status": "posted"}

    # Task progress

    def record_progress(self, session, args):
        t = self.own_task(session)
        self.db.log("Agent progress", _text(args, "note", 4000), t["project"], t["id"])
        return {"status": "recorded"}

    def _update(self, session, change, message):
        with self.engine.dispatch_lock, self.db.atomic():
            t = self.own_task(session)
            if t["status"] in {"sending", "uncertain", "done", "dismissed", "skipped"}:
                raise Refused(f"This task is {t['status']} and cannot change now.")
            t.update(self.engine.staged(t, change))
            self.engine.save(t, message)
        self.engine.wake.set()
        return t

    def ask_user(self, session, args):
        question = _text(args, "question", 4000)
        t = self.own_task(session)
        change = dict(status="question", question=question, decision_kind=t["kind"] or "decision",
                      reason="Waiting for your answer",
                      decision_id=_digest(t["project"], " ".join(question.casefold().split())))
        t = self._update(session, change, question)
        return {"status": t["status"]}

    def complete_task(self, session, args):
        t = self.own_task(session)
        if t.get("event") and not t["receipts"]:
            raise Refused("This task's reply has not been delivered. Send it or ask the user.")
        summary = _text(args, "summary")
        self._update(session, dict(status="done", result=summary, draft="", question=""), "Completed by agent")
        return {"status": "done"}

    def skip_task(self, session, args):
        reason = _text(args, "reason", 4000)
        self._update(session, dict(status="skipped", reason=reason, draft="", question=""), reason)
        return {"status": "skipped"}

    # Actions: the executor decides between review and delivery.

    def _reply(self, session, args, action):
        text = _text(args, "text")

        def change(t):
            e, c = self._event(t.get("event"))
            source = e["raw"].get("context", {}).get("google_service") or c["kind"]
            if c["kind"] not in ACTION_SOURCES[action] and source not in ACTION_SOURCES[action]:
                raise Refused(f"{action} cannot deliver to a {c['kind']} source.")
            subject = e["raw"].get("context", {}).get("subject", "") if c["kind"] == "email" else ""
            if subject and not subject.casefold().startswith("re:"):
                subject = "Re: " + subject
            operation = "close" if action == "close" else "reply"
            return dict(
                status="review", draft=text, subject=subject, account=e["raw"]["account"],
                destination=e["raw"]["destination"], operation=operation,
                categories=sorted({operation, t["kind"]}), question="",
            )

        return self._act(session, action, change)

    def _act(self, session, action, change):
        """Record one action version from change(task), then let the executor review or deliver it."""
        with self.engine.dispatch_lock:
            with self.db.atomic():
                t = self.own_task(session)
                if t["status"] == "uncertain":
                    return {"status": "uncertain",
                            "detail": "The last send has an unknown outcome. It must be reconciled first."}
                t = self._update(session, change(t), "Agent proposed " + action)
                version = t["version"]
                automatic = t["status"] == "review" and self.engine.auto(t)
            if t["status"] == "reviewing":
                return {"status": "pending_review", "action_version": version,
                        "detail": "Another agent checks this exact text, then the user's delivery rules apply."}
            if not automatic:
                return {"status": "pending_review", "action_version": version,
                        "detail": "The user must approve this exact text before it is sent."}
            try:
                self.engine.deliver(t["id"], version, automatic=True)
            except ValueError as exc:
                latest = self.db.get("tasks", t["id"])
                status = "uncertain" if latest["status"] == "uncertain" else "rejected"
                return {"status": status, "detail": str(exc)}
        latest = self.db.get("tasks", t["id"])
        receipt = latest["receipts"][-1] if latest["receipts"] else {}
        return {"status": "sent", "receipt": receipt.get("receipt", "") if isinstance(receipt, dict) else receipt}

    def send_email(self, session, args):
        return self._reply(session, args, "send_email")

    def send_message(self, session, args):
        return self._reply(session, args, "send_message")

    def comment(self, session, args):
        return self._reply(session, args, "comment")

    def close(self, session, args):
        return self._reply(session, args, "close")

    def issue_repositories(self, t):
        """Connected GitHub repositories a task may file a new issue in, keyed by lowercase owner/name."""
        names = self._project_repositories(t["project"])
        e = self.db.get("events", t.get("event", ""))
        source = self.connection(e)
        if source and source["kind"] == "github" and source["config"].get("repository"):
            names.add(source["config"]["repository"].casefold())
        found = {}
        for c in self.db.rows("connections"):
            repo = c["config"].get("repository", "") if c["kind"] == "github" else ""
            if (repo.casefold() in names and c.get("identity") and not c.get("unavailable")
                    and not self.engine.scope.connection(c)):
                found.setdefault(repo.casefold(), c)
        return found

    def _project_repositories(self, project):
        """Lowercase owner/name of the GitHub origins of a project and its descendants. Global names none."""
        engine = self.engine
        names = set()
        if project == engine.global_project:
            return names
        projects = self.db.rows("projects")
        parents = {p["name"]: p.get("parent") for p in projects}
        for p in projects:
            if p["name"] == project or project in engine.ancestors(p["name"], parents):
                names |= {o.removeprefix("github.com/").casefold() for o in engine.project_origins(p)
                          if o.casefold().startswith("github.com/")}
        return names

    def create_issue(self, session, args):
        title = _text(args, "title", 256)
        body = _text(args, "body", 60000)
        asked = args.get("repository", "")
        if not isinstance(asked, str):
            raise Refused("Invalid repository.")

        def change(t):
            options = self.issue_repositories(t)
            allowed = ", ".join(sorted(c["config"]["repository"] for c in options.values())) or "none"
            if asked:
                conn = options.get(asked.strip().removeprefix("https://github.com/").casefold())
                if not conn:
                    raise Refused(f"{asked} is not a connected repository of this task's project. Allowed: {allowed}.")
            elif len(options) == 1:
                conn = next(iter(options.values()))
            else:
                raise Refused(f"Name the repository for this issue. Allowed: {allowed}.")
            repo = conn["config"]["repository"]
            return dict(
                status="review", operation="create issue", issue_action=True, github=conn["id"],
                account=conn["identity"], destination=repo, payload=dict(title=title, body=body),
                draft=title + "\n\n" + body, subject="", categories=["issue"], question="",
            )

        return self._act(session, "create_issue", change)


def _initialized(params):
    asked = params.get("protocolVersion") if isinstance(params, dict) else None
    return {
        "protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
        "capabilities": {"tools": {}},
        "serverInfo": {"name": "memyselfai", "version": "1"},
        "instructions": MCP_INSTRUCTIONS,
    }


def _call_tool(tools, session, params):
    name = params.get("name") if isinstance(params, dict) else None
    try:
        arguments = params.get("arguments") or {}
        result = tools.call(session, name, arguments)
        error = False
        if session.role == TASK and name != "record_progress":  # progress notes make their own entry
            tools.db.log("Agent tool", f"{name} {json.dumps(arguments, ensure_ascii=False)[:1000]}", task=session.task)
    except Refused as exc:
        tools.db.log("Agent tool refused", f"{name}: {exc}", task=session.task)
        # Hermes counts every error result against the server and stops calling it after three in
        # a row, so a few refused dispatches would cut a sweep off from every tool. A refusal is an
        # answer, not a fault: the orchestrator gets it as a plain result with a "refused" field.
        result, error = {"refused": str(exc)}, session.role != ORCHESTRATOR
    return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}], "isError": error}


def handle(tools, session, message):
    """Answer one MCP JSON-RPC message. Returns None for notifications."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
    ident = message.get("id")
    method = message.get("method")
    if ident is None:
        return None
    params = message.get("params") or {}
    if method == "initialize":
        result = _initialized(params)
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": tools.visible(session)}
    elif method == "tools/call":
        result = _call_tool(tools, session, params)
    else:
        return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32601, "message": "Method not found"}}
    return {"jsonrpc": "2.0", "id": ident, "result": result}


def _session_token():
    try:
        with open(os.environ["MEMYSELFAI_MCP_TOKEN_FILE"], encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return ""  # Between runs: the service refuses the call.


def _message_id(line):
    try:
        return json.loads(line).get("id")
    except (ValueError, AttributeError):
        return None


def bridge(stdin=sys.stdin.buffer, stdout=sys.stdout.buffer):
    """Relay MCP stdio to the service. The token is read from a private file, never from argv.

    The file is read again for every call: Hermes keeps its gateway, and so this bridge, running
    between orchestrator runs, and each run writes a new token to the same file.
    """
    url = os.environ["MEMYSELFAI_MCP_URL"]
    for line in stdin:
        if not line.strip():
            continue
        request = urllib.request.Request(
            url, data=line, method="POST",
            headers={"Authorization": "Bearer " + _session_token(), "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=300) as response:
                body = response.read()
        except urllib.error.HTTPError as exc:
            ident = _message_id(line)
            if ident is None:
                continue
            body = json.dumps({"jsonrpc": "2.0", "id": ident,
                               "error": {"code": -32000, "message": f"MemyselfAI refused the call ({exc.code})."}}).encode()
        except OSError:
            sys.exit("MemyselfAI is not running.")
        if body.strip():
            stdout.write(body.strip() + b"\n")
            stdout.flush()


def launch_config(url, token_file):
    """The MCP server entry handed to an agent CLI."""
    return {
        "command": sys.executable,
        "args": [os.path.abspath(__file__)],
        "env": {"MEMYSELFAI_MCP_URL": url, "MEMYSELFAI_MCP_TOKEN_FILE": str(token_file)},
    }


if __name__ == "__main__":
    bridge()
