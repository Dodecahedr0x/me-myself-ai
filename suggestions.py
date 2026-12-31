"""Evidence-based suggestions from connected sources and explicitly selected Mac activity."""

import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import threading

import desktop_chats
from store import uid

WINDOW = 3 * 3600
INTERVAL = 300
SKIP = {"node_modules", "target", "build", "dist", "__pycache__", "vendor", "DerivedData", "Library"}


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def foreground_app():
    script = (
        'ObjC.import("AppKit"); ObjC.unwrap($.NSWorkspace.sharedWorkspace.frontmostApplication.localizedName)'
    )
    result = subprocess.run(
        ["/usr/bin/osascript", "-l", "JavaScript", "-e", script], capture_output=True, timeout=5, check=True
    )
    return result.stdout.decode().strip()[:160]


def recent_commits(root, start, end):
    if not (root / ".git").exists():
        return []

    def git(*args):
        return subprocess.run(
            ["/usr/bin/git", "--no-pager", "-C", str(root), *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=8,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0"},
        )

    email = git("config", "--get", "user.email").stdout.strip()
    if not email or git("rev-parse", "--verify", "--quiet", "HEAD").returncode:
        return []
    result = git(
        "log",
        "HEAD",
        "--no-show-signature",
        "--no-notes",
        "--max-count=100",
        f"--since=@{int(start) - 1}",
        "--format=%H%x00%ct%x00%ae%x00%s",
    )
    if result.returncode:
        raise ValueError("Could not read recent Git history.")
    rows = []
    for line in result.stdout.splitlines():
        fields = line.split(b"\0", 3)
        if len(fields) != 4 or fields[2].lower() != email.lower() or not fields[1].isdigit():
            continue
        sha, when, _, subject = fields
        at = int(when)
        if start <= at <= end:
            rows.append(
                dict(
                    id=fingerprint(["commit", str(root), sha.decode("ascii")]),
                    source="Git",
                    title=subject.decode("utf-8", "replace")[:300],
                    detail=f"{root.name} · {sha[:10].decode('ascii')}",
                    folder=str(root),
                    at=at,
                )
            )
    return rows[:16]


def _changed_file(path, root, folder, start, end):
    """The file's entry when it was modified inside the window, else None."""
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not start <= info.st_mtime <= end:
        return None
    return dict(
        id=fingerprint(["file", str(path), info.st_mtime_ns]),
        source="File",
        title=str(path.relative_to(root)),
        detail="Modified in " + folder,
        at=info.st_mtime,
        folder=folder,
    )


def _changed_in(directory, names, root, folder, start, end, unreadable):
    """The modified files among names, hidden ones left out. Collects the errors of those it cannot read."""
    entries = []
    for name in names:
        if name.startswith("."):
            continue
        try:
            entry = _changed_file(directory / name, root, folder, start, end)
        except OSError as exc:
            unreadable.append(exc)
            continue
        if entry:
            entries.append(entry)
    return entries


def _project_dirs(directory, names, workspace):
    return sorted(
        d
        for d in names
        if not d.startswith(".")
        and d not in SKIP
        and not (directory / d).is_symlink()
        and directory / d != workspace
    )


def changed_files(folder, start, end, workspace, scope):
    root = Path(folder)
    if root.is_symlink() or root.resolve() != root or not root.is_dir():
        raise ValueError("Folder is unavailable.")
    entries = []
    visited = 0
    unreadable = []
    for base, dirs, files in os.walk(root, onerror=unreadable.append):
        directory = Path(base)
        if scope.path(directory) or ((directory / ".git").exists() and scope.checkout(directory)):
            dirs.clear()
            continue
        dirs[:] = _project_dirs(directory, dirs, workspace)
        visited += len(dirs)
        remaining = max(0, 25000 - visited)
        entries.extend(_changed_in(directory, sorted(files)[:remaining], root, folder, start, end, unreadable))
        visited += len(files)
        if visited >= 25000:
            break
    partial = bool(unreadable) or visited >= 25000
    return sorted(entries, key=lambda r: (r["at"], r["id"]), reverse=True)[:20], partial


class Suggestions:
    def __init__(self, engine):
        self.engine = engine
        self.db = engine.db
        self.next_scan = 0
        self.lock = threading.Lock()

    def config(self):
        return self.db.get("config", "local_activity") or dict(
            id="local_activity", folders=[], foreground=False, revision=""
        )

    def state(self):
        return dict(
            config=self.config(),
            scan=self.db.get("config", "suggestion_scan") or {},
            pending=[s for s in self.db.rows("suggestions") if s["status"] == "pending" and not self.engine.scope.task(s)],
        )

    def _work_folder(self, value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Choose a folder.")
        folder = Path(value).expanduser()
        if not folder.is_absolute() or not folder.is_dir():
            raise ValueError("Choose an existing absolute folder.")
        folder = folder.resolve()
        workspace = self.db.root.resolve()
        if folder == workspace or workspace in folder.parents:
            raise ValueError("Choose a work folder outside the agent's data directory.")
        return str(folder)

    def configure(self, data):
        folders, focus = data.get("folders"), data.get("foreground")
        if not isinstance(folders, list) or type(focus) is not bool:
            raise ValueError("Choose folders and an app activity setting.")
        paths = list(dict.fromkeys([self._work_folder(value) for value in folders]))
        with self.db.atomic():
            self.db.put("config", dict(self.config(), folders=paths, foreground=focus, revision=uid()))
            self.db.log(
                "Local activity configured", f"{len(paths)} watched folders", connection="desktop:mac"
            )
            if not focus:
                for observation in self.db.rows("app_observations"):
                    self.db.delete("app_observations", observation["id"])
            self.next_scan = 0
            self.engine.wake.set()

    @staticmethod
    def _chat_choice(data):
        """The checked provider, switch and resolved export folder from a settings request."""
        provider = data.get("provider")
        enabled = data.get("enabled")
        folder = data.get("folder", "")
        if (
            not isinstance(provider, str)
            or provider not in desktop_chats.NAMES
            or type(enabled) is not bool
            or not isinstance(folder, str)
        ):
            raise ValueError("Choose a supported desktop chat source.")
        if enabled and folder:
            path = Path(folder)
            if not path.is_absolute() or not path.is_dir():
                raise ValueError("Choose the extracted chat export folder.")
            folder = str(path.resolve())
        return provider, enabled, folder

    def _drop_pending_from(self, provider):
        """Delete undecided suggestions that rest on this chat source."""
        for item in self.db.rows("suggestions"):
            if item["status"] == "pending" and any(
                r.get("chat_source") == provider for r in item["evidence"]
            ):
                self.db.delete("suggestions", item["id"])

    def configure_chat(self, data):
        provider, enabled, folder = self._chat_choice(data)
        with self.db.atomic():
            config = self.config()
            chats = config.setdefault("chats", {})
            previous = chats.get(provider)
            if enabled and previous and previous["folder"] == folder:
                return
            if enabled:
                chats[provider] = dict(folder=folder, revision=uid())
            else:
                chats.pop(provider, None)
            config["revision"] = uid()
            self.db.put("config", config)
            self._drop_pending_from(provider)
            self.db.delete("config", "suggestion_scan")
            self.db.log(
                "Chat source connected" if enabled else "Chat source disconnected",
                desktop_chats.NAMES[provider],
                connection="desktop:" + provider,
            )
            self.next_scan = 0
        self.engine.wake.set()

    def connected(self):
        return {c["id"]: c for c in self.db.rows("connections") if not c.get("unavailable")}

    # Each reader adds what it finds to records and what it could not read to gaps.

    def _read_chats(self, config, start, now, records, gaps):
        for provider, settings in config.get("chats", {}).items():
            try:
                entries, missing = desktop_chats.collect(provider, settings, start, now)
            except (OSError, ValueError):
                entries, missing = (
                    [],
                    [desktop_chats.NAMES[provider] + ": Could not read local chat activity."],
                )
            records.extend(entries)
            gaps.extend(missing)
            self.db.log(
                "Activity scan",
                " · ".join([f"{len(entries)} recent exchanges", *missing]),
                connection="desktop:" + provider,
            )

    def _read_folders(self, config, start, now, records, gaps):
        for folder in config["folders"]:
            if self.engine.scope.checkout(folder):
                continue
            try:
                entries, partial = changed_files(folder, start, now, self.db.root.resolve(), self.engine.scope)
                records.extend(entries)
                records.extend(recent_commits(Path(folder), start, now))
                if partial:
                    gaps.append(folder + ": partial scan")
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                gaps.append(folder + ": " + str(exc))

    def _sample_foreground_app(self, config, start, now, records, gaps):
        """Record the frontmost app and read back the samples inside the window, deleting older ones."""
        try:
            name = foreground_app()
        except (OSError, ValueError, subprocess.SubprocessError):
            name = ""
            gaps.append("Could not read the frontmost app.")
        with self.db.atomic():
            if self.config()["revision"] != config["revision"]:
                return
            if name and name not in {"MeMyselfAI", "loginwindow"}:
                self.db.put(
                    "app_observations",
                    dict(
                        id=fingerprint(["app", name]),
                        source="Mac app",
                        title=name,
                        detail="Frontmost app when sampled",
                        at=now,
                    ),
                )
            for row in self.db.rows("app_observations"):
                if start <= row["at"] <= now:
                    records.append(row)
                else:
                    self.db.delete("app_observations", row["id"])

    def _read_mac(self, config, start, now, records, gaps):
        before, gaps_before = len(records), len(gaps)
        self._read_folders(config, start, now, records, gaps)
        if config["foreground"]:
            self._sample_foreground_app(config, start, now, records, gaps)
        if config["foreground"] or config["folders"]:
            self.db.log(
                "Activity scan",
                " · ".join([f"{len(records) - before} recent observations", *gaps[gaps_before:]]),
                connection="desktop:mac",
            )

    @staticmethod
    def _event_record(e, c):
        """An event of a connected source as suggestion evidence."""
        r = e["raw"]
        repository = c["config"].get("repository") if c["kind"] == "github" else None
        return dict(
            id=e["id"],
            source=r.get("context", {}).get("google_service") or c["kind"],
            title=r["title"][:300],
            detail=r["body"][:600],
            authored_by_user=bool(r.get("authored")),
            destination=r["destination"],
            at=r["timestamp"],
            url=r.get("url", ""),
            project=e["project"],
            connection=c["id"],
            **({"repository": repository} if repository else {}),
            generation=e["generation"],
        )

    def _read_events(self, start, now, records):
        sources = self.connected()
        for e in self.db.rows("events"):
            c = sources.get(e["connection"])
            r = e["raw"]
            if not c or not start <= r["timestamp"] <= now or r.get("owned") or self.engine.scope.matches(e):
                continue
            records.append(self._event_record(e, c))

    def _newest_per_source(self, records):
        """Keep a busy mailbox or directory from crowding out the other sources."""
        counts = {}
        recent = {}
        for row in sorted(records, key=lambda r: (r["at"], r["id"]), reverse=True):
            if self.engine.scope.matches(row):
                continue
            source = row["source"]
            if counts.get(source, 0) < 16:
                recent[row["id"]] = row
                counts[source] = counts.get(source, 0) + 1
        return recent

    def gather(self, config, now):
        start = now - WINDOW
        records = []
        gaps = []
        self._read_chats(config, start, now, records, gaps)
        self._read_mac(config, start, now, records, gaps)
        self._read_events(start, now, records)
        return self._newest_per_source(records), gaps

    def _superseded(self, config, scope):
        """The settings or the ignored scopes changed since this scan started."""
        return self.config()["revision"] != config["revision"] or self.engine.scope is not scope

    def _save_scan(self, config, **scan):
        with self.db.atomic():
            if self.config()["revision"] == config["revision"]:
                self.db.put("config", dict(id="suggestion_scan", **scan))

    @staticmethod
    def _has_new_evidence(evidence, tasks, prior):
        """Something other than app usage happened that no task or earlier suggestion covers."""
        covered = {t["id"] for t in tasks} | {s["anchor"] for s in prior}
        return any(r["source"] != "Mac app" and k not in covered for k, r in evidence.items())

    def _suggest(self, config, scope, evidence, now, signature):
        """Ask for suggestions when new evidence appeared. False when the scan was superseded meanwhile."""
        last = self.db.get("config", "suggestion_scan") or {}
        # An unstarted backlog ticket is not work in hand, so its item can still be suggested.
        tasks = [t for t in self.db.rows("tasks") if not scope.task(t) and not self.engine.unpromoted(t)]
        prior = [s for s in self.db.rows("suggestions") if not scope.task(s)]
        if not self._has_new_evidence(evidence, tasks, prior) or signature == last.get("signature"):
            return True
        projects = [p["name"] for p in self.db.rows("projects")]
        payload = dict(
            evidence=list(evidence.values()),
            existing_tasks=[dict(title=t["title"], status=t["status"]) for t in tasks[-100:]],
            previous_suggestions=[s["title"] for s in prior[-80:]],
            projects=projects,
            global_scope=self.engine.global_project,
            now=now,
        )
        if self._superseded(config, scope):
            return False
        out = self.engine.infer("suggestions", payload, self.engine.global_project)
        with self.db.atomic():
            if self._superseded(config, scope):
                return False
            self.record(out["suggestions"], evidence, projects)
        return True

    def run(self, _=None):
        if not self.lock.acquire(blocking=False):
            return
        config = self.config()
        scope = self.engine.scope
        now = self.engine.now()
        self.next_scan = now + INTERVAL
        gaps = []
        try:
            evidence, gaps = self.gather(config, now)
            signature = fingerprint([(k, r.get("generation")) for k, r in sorted(evidence.items())])
            if self._suggest(config, scope, evidence, now, signature):
                self._save_scan(config, at=now, signature=signature, gaps=gaps)
        except Exception as exc:
            self._save_scan(config, at=now, gaps=gaps + [str(exc)[:400]])
        finally:
            self.lock.release()

    @staticmethod
    def evidence_connection(row):
        if row.get("chat_source"):
            return "desktop:" + row["chat_source"]
        return row.get("connection") or "desktop:mac"

    def _is_new(self, proposal, refs, evidence, used, titles):
        """The proposal cites known evidence, is not a repeat and does not rest on app usage alone."""
        anchor = proposal["anchor"]
        ticket = self.db.get("tasks", anchor)
        if anchor in used or (ticket and not self.engine.unpromoted(ticket)) or any(k not in evidence for k in refs):
            return False
        return evidence[anchor]["source"] != "Mac app" and proposal["title"].strip().casefold() not in titles

    def record(self, proposals, evidence, projects):
        prior = self.db.rows("suggestions")
        used = {s["anchor"] for s in prior}
        titles = {s["title"].strip().casefold() for s in prior} | {
            t["title"].strip().casefold() for t in self.db.rows("tasks") if not self.engine.unpromoted(t)
        }
        for p in proposals:
            anchor = p["anchor"]
            refs = list(dict.fromkeys([anchor, *p["evidence"]]))
            if not self._is_new(p, refs, evidence, used, titles):
                continue
            rows = [evidence[k] for k in refs]
            if not self.valid_sources(rows):
                continue
            project = p["project"] if p["project"] in projects else self.engine.global_project
            suggestion = dict(
                id=fingerprint(["suggestion", anchor]),
                anchor=anchor,
                title=p["title"],
                reason=p["reason"],
                body=p["body"],
                project=project,
                evidence=rows,
                status="pending",
                created=self.engine.now(),
            )
            if self.engine.scope.task(suggestion):
                continue
            self.db.put("suggestions", suggestion)
            self.db.log(
                "Task suggested",
                p["title"] + " · " + p["reason"],
                project,
                connection=self.evidence_connection(rows[0]),
            )
            used.add(anchor)
            titles.add(p["title"].strip().casefold())

    def _event_is_current(self, row, sources):
        """The event behind the evidence is unchanged, unowned, still connected and not already put aside."""
        e = self.db.get("events", row["id"])
        t = self.db.get("tasks", row["id"])
        if t and t["status"] in {"skipped", "dismissed", "closed", "paused"} and not self.engine.unpromoted(t):
            return False
        return bool(
            e
            and e["generation"] == row["generation"]
            and not e["raw"].get("owned")
            and row["connection"] in sources
        )

    def _is_current(self, row, sources, config):
        """The evidence still comes from a source the user has enabled."""
        if self.engine.scope.matches(row):
            return False
        chat = row.get("chat_source")
        if chat and config.get("chats", {}).get(chat, {}).get("revision") != row.get("chat_revision"):
            return False
        if "folder" in row and row["folder"] not in config["folders"]:
            return False
        if row["source"] == "Mac app" and not config["foreground"]:
            return False
        return "connection" not in row or self._event_is_current(row, sources)

    def valid_sources(self, rows):
        sources = self.connected()
        config = self.config()
        return all(self._is_current(r, sources, config) for r in rows)

    def _start_task(self, s):
        """Promote the suggestion's backlog ticket or create its task. Returns the task's id."""
        if self.engine.scope.task(s):
            raise ValueError("This suggestion belongs to an ignored scope.")
        if not self.valid_sources(s["evidence"]):
            raise ValueError(
                "The source activity changed. Dismiss this suggestion and review the latest activity."
            )
        primary = s["evidence"][0]
        event = self.db.get("events", s["anchor"]) if "connection" in primary else None
        task_id = event["id"] if event else s["id"]
        ticket = self.db.get("tasks", task_id)
        if ticket and self.engine.unpromoted(ticket):
            self.engine.promote(ticket, "Promoted from a suggestion", title=s["title"], body=s["body"],
                                project=s["project"], reason=s["reason"], surfaced_reason=s["reason"],
                                evidence=s["evidence"],
                                source_connection=self.evidence_connection(primary))
        elif not ticket:
            fields = dict(
                id=task_id,
                source="Activity suggestion",
                reason=s["reason"],
                evidence=s["evidence"],
                source_connection=self.evidence_connection(primary),
            )
            if event:
                raw = event["raw"]
                fields.update(
                    event=event["id"],
                    source=primary["source"],
                    url=raw.get("url", ""),
                    account=raw["account"],
                    destination=raw["destination"],
                )
            self.engine.new_task(s["title"], s["project"], s["body"], **fields)
        return task_id

    def decide(self, key, start):
        with self.db.atomic():
            s = self.db.get("suggestions", key)
            if not s or s["status"] != "pending":
                raise ValueError("This suggestion has already been handled.")
            if start:
                s["task"] = self._start_task(s)
            s["status"] = "started" if start else "dismissed"
            self.db.put("suggestions", s)
            self.db.log(
                "Suggestion " + s["status"],
                s["title"],
                s["project"],
                s.get("task", ""),
                connection=self.evidence_connection(s["evidence"][0]),
            )
        self.engine.wake.set()
