"""Transactional local storage for the desktop service."""

import contextlib
import json
import sqlite3
import threading
import time
import uuid
import zlib
from pathlib import Path


def uid():
    return uuid.uuid4().hex


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lock = threading.RLock()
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
        self.conn.execute("CREATE TABLE IF NOT EXISTS prompts (id TEXT PRIMARY KEY, task TEXT, at REAL, data BLOB)")
        self.conn.execute("CREATE INDEX IF NOT EXISTS prompts_task ON prompts(task, at)")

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
                raise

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
            old = self.get(bucket, row["id"]) if self.observer else None
            self.conn.execute(
                "INSERT INTO records VALUES (?,?,?) ON CONFLICT(bucket,id) DO UPDATE SET data=excluded.data",
                (bucket, row["id"], json.dumps(row)),
            )
            if self.observer:
                self.observer.record(bucket, row["id"], old, json.loads(json.dumps(row)))

    def delete(self, bucket, key):
        with self.atomic():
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

    # What each agent was told, for the ticket log. See docs/specs/ticket-board.md#saved-instructions.
    # Kept on this instance only: never journalled for sync, and pruned as new ones arrive.
    PROMPTS_PER_TASK = 20
    PROMPT_DAYS = 30

    def save_prompt(self, ident, task, text):
        now = time.time()
        with self.atomic():
            self.conn.execute("INSERT OR REPLACE INTO prompts VALUES (?,?,?,?)", (ident, task, now, zlib.compress(text)))
            self.conn.execute("DELETE FROM prompts WHERE at<?", (now - self.PROMPT_DAYS * 86400,))
            self.conn.execute(
                "DELETE FROM prompts WHERE task=? AND id NOT IN (SELECT id FROM prompts WHERE task=? ORDER BY at DESC LIMIT ?)",
                (task, task, self.PROMPTS_PER_TASK))

    def prompt(self, ident):
        with self.lock:
            row = self.conn.execute("SELECT data FROM prompts WHERE id=?", (ident,)).fetchone()
        return zlib.decompress(row[0]).decode() if row else None

    def dashboard_tasks(self, task_id=None):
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
                    WHERE t.bucket='tasks'""" + (" AND t.id=?" if task_id is not None else ""),
                () if task_id is None else (task_id,),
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

    # Paged and aggregated reads of the activity log. See docs/specs/dashboard.md#responsiveness-with-a-large-activity-log.
    # The log grows without limit, so the dashboard never receives it whole.
    ACTIVITY_COLUMNS = ("id", "at", "kind", "project", "task", "detail", "connection")
    _SOURCE = """SELECT coalesce(json_extract(e.data,'$.connection'),json_extract(t.data,'$.source_connection'),'')
                   FROM (SELECT ? AS id) AS a
              LEFT JOIN records AS t ON t.bucket='tasks' AND t.id=a.id
              LEFT JOIN records AS e ON e.bucket='events'
                    AND e.id=coalesce(nullif(json_extract(t.data,'$.event'),''),a.id)"""

    @contextlib.contextmanager
    def reader(self):
        """A read-only connection of its own, so long reads never hold the writers' lock."""
        conn = sqlite3.connect((self.root / "workspace.sqlite3").as_uri() + "?mode=ro", uri=True)
        try:
            yield conn
        finally:
            conn.close()

    def _sources(self, conn):
        """Resolve an event's connection the way history() does, one lookup per task."""
        cache = {}

        def source(connection, task):
            if connection:
                return connection
            if not task:
                return ""
            if task not in cache:
                cache[task] = conn.execute(self._SOURCE, (task,)).fetchone()[0]
            return cache[task]

        return source

    def activity_page(self, query="", connection="", projects=None, task="", before=None, limit=200, parents=None):
        """Newest events first, filtered like the Activity view; `more` says whether older matches exist."""
        parents = parents or {}
        term = (query or "").strip().lower()
        where, args = [], []
        if task:
            where.append("task=?")
            args.append(str(task))
        if before is not None:
            where.append("seq<?")
            args.append(int(before))
        if projects is not None:
            if not projects:
                return dict(events=[], more=False)
            where.append("coalesce(project,'') IN (%s)" % ",".join("?" * len(projects)))
            args.extend(str(p) for p in projects)
        sql = "SELECT seq,at,kind,project,task,detail,connection FROM activity"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY seq DESC"
        events = []
        with self.reader() as conn:
            source = self._sources(conn)
            for row in conn.execute(sql, args):
                event = dict(zip(self.ACTIVITY_COLUMNS, row))
                found = source(event["connection"], event["task"])
                event["connection"] = parents.get(found, found)
                if connection and event["connection"] != connection:
                    continue
                if term and not any(term in str(event[k] or "").lower() for k in ("kind", "detail", "project")):
                    continue
                if len(events) == limit:
                    return dict(events=events, more=True, **self._discovery(conn, task))
                events.append(event)
            return dict(events=events, more=False, **self._discovery(conn, task))

    @staticmethod
    def _discovery(conn, task):
        if not task:
            return {}
        row = conn.execute(
            "SELECT detail FROM activity WHERE task=? AND kind='Discovery' ORDER BY seq LIMIT 1", (str(task),)
        ).fetchone()
        return dict(discovery=row[0] if row else None)

    def activity_report(self, since, parents=None):
        """Event counts per 15-minute slot and tallies by connection, project and kind since `since`."""
        parents = parents or {}
        slot = 900
        with self.reader() as conn:
            counts = {
                int(n): c
                for n, c in conn.execute(
                    "SELECT CAST((at-?)/? AS INTEGER),count(*) FROM activity WHERE at>=? GROUP BY 1",
                    (since, slot, since),
                )
            }
            source = self._sources(conn)
            by = dict(connection={}, project={}, kind={})
            for task, connection, kind, project, n in conn.execute(
                "SELECT task,connection,kind,project,count(*) FROM activity WHERE at>=? GROUP BY 1,2,3,4", (since,)
            ):
                found = source(connection, task)
                for key, value in (("connection", parents.get(found, found)), ("project", project), ("kind", kind)):
                    if key == "project" and not value:
                        continue
                    by[key][value or ""] = by[key].get(value or "", 0) + n
        return dict(since=since, slot=slot, counts=counts, total=sum(counts.values()), **{"by_" + k: v for k, v in by.items()})

    def activity_meta(self, parents=None):
        """Latest event per task, projects and connections in the log, read incrementally."""
        parents = parents or {}
        with self.lock:
            meta = getattr(self, "_activity_meta", None)
            if meta is None:
                meta = self._activity_meta = dict(seq=0, task_last={}, projects=set(), connections=set())
            for seq, at, task, project, connection in self.conn.execute(
                "SELECT seq,at,task,project,connection FROM activity WHERE seq>? ORDER BY seq", (meta["seq"],)
            ):
                meta["seq"] = seq
                if task:
                    meta["task_last"][task] = max(at, meta["task_last"].get(task, 0))
                if project:
                    meta["projects"].add(project)
                if connection:
                    meta["connections"].add(connection)
            return dict(
                task_last=dict(meta["task_last"]),
                projects=sorted(meta["projects"]),
                connections=sorted({parents.get(c, c) for c in meta["connections"]}),
            )

    def history(self):
        with self.lock:
            cols = ("id", "at", "kind", "project", "task", "detail", "connection")
            return [
                dict(zip(cols, row))
                for row in self.conn.execute(
                    """SELECT a.seq,a.at,a.kind,a.project,a.task,a.detail,
                              coalesce(nullif(a.connection,''),json_extract(e.data,'$.connection'),json_extract(t.data,'$.source_connection'),'')
                         FROM activity AS a
                    LEFT JOIN records AS t ON t.bucket='tasks' AND t.id=a.task
                    LEFT JOIN records AS e ON e.bucket='events'
                          AND e.id=coalesce(nullif(json_extract(t.data,'$.event'),''),a.task)
                     ORDER BY a.seq DESC"""
                )
            ]
