"""Transactional local storage for the desktop service."""

import collections
import contextlib
import json
import shutil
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
        # Counts writes per bucket, so readers can tell that nothing changed. See `revision`.
        self.writes = collections.Counter()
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

    def revision(self, bucket):
        """Changes whenever a row in the bucket may have changed."""
        return self.writes[""], self.writes[bucket]

    def shrink(self, least=20_000_000):
        """Give freed space back to the disk once it is a quarter of the file. Everything waits meanwhile.
        Returns the bytes given back. See docs/specs/performance.md#storage-cleanup."""
        with self.lock:
            pages, free, size = (self.conn.execute("PRAGMA " + name).fetchone()[0]
                                 for name in ("page_count", "freelist_count", "page_size"))
            # VACUUM writes a full copy to the log and then to the file.
            if self.conn.in_transaction or free * size < least or free * 4 < pages \
                    or shutil.disk_usage(self.root).free < 3 * (pages - free) * size:
                return 0
            self.conn.execute("VACUUM")
            self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
            return (pages - self.conn.execute("PRAGMA page_count").fetchone()[0]) * size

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
                if any((kind, service, account, repository, channel)):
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

    @staticmethod
    def _activity_query(task, before, projects):
        where, args = [], []
        if task:
            where.append("task=?")
            args.append(str(task))
        if before is not None:
            where.append("seq<?")
            args.append(int(before))
        if projects is not None:
            where.append("coalesce(project,'') IN (%s)" % ",".join("?" * len(projects)))
            args.extend(str(p) for p in projects)
        sql = "SELECT seq,at,kind,project,task,detail,connection FROM activity"
        if where:
            sql += " WHERE " + " AND ".join(where)
        return sql + " ORDER BY seq DESC", args

    def activity_page(self, query="", connection="", projects=None, task="", before=None, limit=200, parents=None):
        """Newest events first, filtered like the Activity view; `more` says whether older matches exist."""
        if projects is not None and not projects:
            return dict(events=[], more=False)
        parents = parents or {}
        term = (query or "").strip().lower()

        def matches(event):
            if connection and event["connection"] != connection:
                return False
            return not term or any(term in str(event[k] or "").lower() for k in ("kind", "detail", "project"))

        events = []
        with self.reader() as conn:
            source = self._sources(conn)
            for row in conn.execute(*self._activity_query(task, before, projects)):
                event = dict(zip(self.ACTIVITY_COLUMNS, row))
                found = source(event["connection"], event["task"])
                event["connection"] = parents.get(found, found)
                if not matches(event):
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
            return [
                dict(zip(self.ACTIVITY_COLUMNS, row))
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
