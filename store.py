"""Transactional local storage for the desktop service."""

import collections
import contextlib
import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path


def uid():
    return uuid.uuid4().hex


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lock = threading.RLock()
        # Counts writes per bucket, so readers can tell that nothing changed. See `revision`.
        self.writes = collections.Counter()
        self.run = uid()[:8]
        # Set by sync.Sync: journals writes to synced data once the instance has a peer.
        self.observer = None
        self.conn = sqlite3.connect(
            self.root / "workspace.sqlite3", check_same_thread=False, isolation_level=None
        )
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS records (bucket TEXT, id TEXT, data TEXT NOT NULL, PRIMARY KEY(bucket,id))"
        )
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS activity (seq INTEGER PRIMARY KEY, at REAL, kind TEXT, project TEXT, task TEXT, detail TEXT)"
        )

        # Every ownership check looks up an item's handoffs. See docs/specs/performance.md.
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS handoffs_item ON records(json_extract(data,'$.item')) WHERE bucket='handoffs'"
        )

        with self.atomic():
            columns = {row[1] for row in self.conn.execute("PRAGMA table_info(activity)")}
            if "connection" not in columns:
                self.conn.execute("ALTER TABLE activity ADD COLUMN connection TEXT NOT NULL DEFAULT ''")

    @contextlib.contextmanager
    def atomic(self):
        with self.lock:
            outer = not self.conn.in_transaction
            if outer:
                self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield
                if outer:
                    self.conn.commit()
            except BaseException:
                if outer:
                    self.conn.rollback()
                    self.writes[""] += 1  # whatever was read inside the transaction is void
                raise

    def revision(self, *buckets):
        """Changes whenever a row in these buckets may have changed, and at every start."""
        with self.lock:
            return ".".join(map(str, (self.run, self.writes[""], *(self.writes[b] for b in buckets))))

    def get(self, bucket, key):
        with self.lock:
            row = self.conn.execute(
                "SELECT data FROM records WHERE bucket=? AND id=?", (bucket, key)
            ).fetchone()
            return json.loads(row[0]) if row else None

    def rows(self, bucket):
        with self.lock:
            return [
                json.loads(row[0])
                for row in self.conn.execute(
                    "SELECT data FROM records WHERE bucket=? ORDER BY rowid", (bucket,)
                )
            ]

    def put(self, bucket, row):
        with self.atomic():
            self.writes[bucket] += 1
            old = self.get(bucket, row["id"]) if self.observer else None
            self.conn.execute(
                "INSERT INTO records VALUES (?,?,?) ON CONFLICT(bucket,id) DO UPDATE SET data=excluded.data",
                (bucket, row["id"], json.dumps(row)),
            )
            if self.observer:
                self.observer.record(bucket, row["id"], old, json.loads(json.dumps(row)))

    def delete(self, bucket, key):
        with self.atomic():
            self.writes[bucket] += 1
            old = self.get(bucket, key) if self.observer else None
            self.conn.execute("DELETE FROM records WHERE bucket=? AND id=?", (bucket, key))
            if self.observer and old is not None:
                self.observer.record(bucket, key, old, None)

    def log(self, kind, detail, project="", task="", connection=""):
        row = dict(at=time.time(), kind=kind, project=project, task=task, detail=str(detail), connection=connection)
        with self.atomic():
            self.conn.execute(
                "INSERT INTO activity(at,kind,project,task,detail,connection) VALUES (?,?,?,?,?,?)",
                tuple(row[k] for k in ("at", "kind", "project", "task", "detail", "connection")),
            )
            if self.observer:
                self.observer.record_activity(row)

    def dashboard_tasks(self):
        """Attach the original source independently of the current delivery target."""
        with self.lock:
            rows = self.conn.execute(
                """SELECT t.data, json_extract(c.data,'$.kind'),
                          json_extract(e.data,'$.raw.context.google_service'),
                          json_extract(e.data,'$.raw.account'), coalesce(nullif(json_extract(e.data,'$.raw.context.repository'),''),
                              case when json_extract(c.data,'$.kind')='github' then json_extract(c.data,'$.config.repository') end),
                          json_extract(e.data,'$.raw.context.channel'), json_extract(c.data,'$.label'),
                          json_extract(workspace.data,'$.label')
                     FROM records AS t
                LEFT JOIN records AS e ON e.bucket='events' AND e.id=json_extract(t.data,'$.event')
                LEFT JOIN records AS c ON c.bucket='connections' AND c.id=json_extract(e.data,'$.connection')
                LEFT JOIN records AS workspace ON workspace.bucket='connections'
                          AND workspace.id=json_extract(c.data,'$.slack_parent')
                    WHERE t.bucket='tasks'"""
            )
            tasks = []
            for data, kind, service, account, repository, channel, label, workspace in rows:
                task = json.loads(data)
                if kind or service or account or repository or channel:
                    task["origin"] = dict(
                        source=service or kind,
                        account=account,
                        repository=repository,
                        channel=(label or channel) if channel else None,
                        workspace=workspace,
                    )
                tasks.append(task)
            return tasks

    def task_connection(self, key):
        """The connection a task or event came from, for activity logged without one."""
        t = self.get("tasks", key) or {}
        e = self.get("events", t.get("event") or key) or {}
        return e.get("connection") or t.get("source_connection") or ""

    def history(self, since=0):
        """Activity newest first, after the row id `since`. Rows are only ever added, so a caller that keeps
        what it has needs only the newer ones."""
        with self.lock:
            cols = ("id", "at", "kind", "project", "task", "detail", "connection")
            found = {}
            rows = []
            for values in self.conn.execute(
                "SELECT seq,at,kind,project,task,detail,connection FROM activity WHERE seq>? ORDER BY seq DESC", (since,)
            ):
                row = dict(zip(cols, values))
                if not row["connection"]:
                    key = row["task"]
                    if key not in found:
                        found[key] = self.task_connection(key) if key else ""
                    row["connection"] = found[key]
                rows.append(row)
            return rows
