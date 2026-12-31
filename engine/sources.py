"""Reading connected accounts into source events."""

import connectors
import google_workspace
import workspace_bridge

from .common import BUSY, TERMINAL, digest, unpromoted


class Sources:
    def close_finished_sources(self, events=None):
        """Close open tasks whose GitHub issue or PR was closed after they began. See task-workflow.md."""
        latest = {}
        for e in self.db.rows("events") if events is None else events:
            raw = e.get("raw") or {}
            context = raw.get("context") or {}
            if "is_pull_request" not in context or not raw.get("destination"):
                continue
            if raw["destination"] not in latest or raw["timestamp"] >= latest[raw["destination"]]["timestamp"]:
                latest[raw["destination"]] = raw
        finished = {d: r for d, r in latest.items() if (r.get("context") or {}).get("state") == "closed"}
        if not finished:
            return
        tasks = self.rows_unless_changed("tasks")
        by_id = {t["id"]: t for t in tasks}

        def destination(t):
            # A step without its own destination works on its parent's item.
            seen = set()
            while not t.get("destination") and t.get("depth") and t.get("parent") not in seen:
                seen.add(t.get("parent"))
                t = by_id.get(t.get("parent")) or {}
            return t.get("destination")

        for t in tasks:
            raw = finished.get(destination(t))
            if not raw or t["status"] in TERMINAL | BUSY | {"working"} or not self.owns("task:" + t["id"]):
                continue
            context = raw["context"]
            if (context.get("closed_at") or raw["timestamp"]) < t.get("created", 0):
                continue  # the task was made for an item that was already closed
            with self.db.atomic():
                current = self.db.get("tasks", t["id"])
                if not current or current["version"] != t["version"]:
                    continue
                how = "merged" if context.get("merged") else "closed"
                kind = "PR" if context.get("is_pull_request") else "issue"
                current.update(status="closed", draft="", question="", decision_id="",
                               reason=f"The {kind} was {how} on GitHub, so nothing is left to do here.")
                self.save(current, f"Closed because {raw['destination']} was {how} on GitHub")

    def ingest(self, conn, raw):
        with self.db.atomic():
            if self.scope.connection(conn):
                return
            current = self.db.get("connections", conn["id"])
            if not current or current.get("unavailable") or current.get("revision") != conn.get("revision"):
                return
            key = digest(conn["id"], raw["key"])
            prev = self.db.get("events", key)
            if prev and prev["raw"] == raw:
                return
            if self.scope.matches(raw) or self.scope.matches(prev):
                if prev:  # Kept current for when the project is active again; nothing is discovered now.
                    self.db.put("events", {**prev, "raw": raw})
                    t = self.db.get("tasks", key)
                    if t and t["status"] == "paused":
                        self.db.put("tasks", {**t, "body": raw["body"]})
                if not raw.get("authored"):
                    self.retire_paused(dict(id=key, connection=conn["id"], raw=raw))
                return
            e = dict(
                id=key,
                connection=conn["id"],
                project=prev["project"] if prev else "",
                raw=raw,
                state="new",
                generation=(prev or {}).get("generation", 0) + 1,
            )
            t = self.db.get("tasks", key)
            if t and unpromoted(t):
                t.update(status="backlog", declined=False, title=raw["title"], body=raw["body"], reason="")
                self.save(t, "New activity; waiting for inspection")
            elif t and t["status"] not in TERMINAL | BUSY:
                t.update(
                    status="skipped" if raw.get("owned") else "queued",
                    body=raw["body"],
                    draft="",
                    question="",
                )
                self.save(t, "Source updated; previous draft retired")
            self.db.put("events", e)
            if not t and not raw.get("authored"):
                # Every item lands in the backlog; an inspector decides whether it is promoted.
                # The "Activity read" entry below already opens its history.
                self.new_task(raw["title"], e["project"] or self.global_project, raw["body"], log=False, id=key,
                              event=key, status="backlog", source=raw.get("context", {}).get("google_service") or conn["kind"],
                              url=raw.get("url", ""), account=raw["account"], destination=raw["destination"])
            if not raw.get("authored"):
                self.retire_paused(e)
                for related in self.db.rows("events"):
                    if related["id"] == key or not self.same_thread(e, related):
                        continue
                    other = self.db.get("tasks", related["id"])
                    if (
                        other
                        and other["status"] in {"working", "reviewing", "review", "queued"}
                        and not other.get("milestones")
                    ):
                        other.update(status="queued", draft="", reason="New activity in the source thread")
                        self.save(other, "Rechecking ownership and remaining work")
            self.db.log(
                "Activity read",
                f"{conn['label']} · {raw['title']}\n{raw.get('url', '')}\n{raw['body']}",
                e["project"],
                key,
                conn["id"],
            )

    def sync(self, conn, window=None):
        if self.scope.connection(conn):
            return
        end = self.now()
        start = conn.get("cursor", end - 10800)
        start, end = window or (start, min(end, start + 10800))
        try:
            if conn.get("auth_method") == "slack_workspace":
                self.signins.refresh_workspace(conn)
                return
            if conn.get("auth_method") == "gh_account":
                self.sync_github_inventory(conn)
                return
            if conn.get("google_services"):
                self.sync_google(conn, window)
                return
            if conn["kind"] == "slack":
                threads = {
                    e["raw"].get("context", {}).get("thread")
                    for e in self.db.rows("events")
                    if e["connection"] == conn["id"]
                }
                conn = {**conn, "known_threads": sorted(t for t in threads if t)}
            for raw in connectors.poll(conn, start, end):
                if start <= raw["timestamp"] <= end:
                    self.ingest(conn, raw)
            if not window:
                self.connection_result(conn, "Connected", cursor=end)
            self.db.log(
                "Sync complete", f"{conn['label']} · {int(start)} – {int(end)}", connection=conn["id"]
            )
        except Exception as exc:
            self.connection_result(conn, "Needs attention: " + str(exc))
            if window:
                raise

    def read_gmail(self, conn, start, end):
        if conn.get("workspace_profile"):
            return workspace_bridge.poll(self.db.root, conn, "Gmail", start, end)
        return connectors.poll(conn, start, end)

    def sync_google(self, conn, window):
        now = self.now()
        errors = []
        for service in conn["google_services"]:
            key = digest(conn["id"], service)
            cursor = self.db.get("google_cursors", key) or {}
            start, end = window or (max(now - 10800, cursor.get("at", 0)), now)
            try:
                if service == "Gmail":
                    events = self.read_gmail(conn, start, end)
                elif conn.get("workspace_profile"):
                    events = workspace_bridge.poll(self.db.root, conn, service, start, end)
                else:
                    token = connectors._transport_secret(conn, connectors.validate("email", conn["config"]))
                    events = google_workspace.activity(service, conn["identity"], token, start, end)
                if service == "Gmail" and not window and not cursor:
                    # A quiet mailbox would leave a new user with nothing. See simpler-workspace.md#first-run.
                    for days in (1, 3):
                        if any(not raw.get("authored") for raw in events):
                            break
                        start = end - days * 86400
                        events = self.read_gmail(conn, start, end)
                for raw in events:
                    if start <= raw["timestamp"] <= end:
                        self.ingest(conn, raw)
                self.db.log("Sync complete", service, connection=conn["id"])
                if not window:
                    with self.db.atomic():
                        current = self.db.get("connections", conn["id"])
                        if current and current["revision"] == conn["revision"]:
                            self.db.put("google_cursors", dict(id=key, at=max(end, cursor.get("at", 0))))
            except Exception as exc:
                errors.append(f"{service}: {exc}")
        if errors:
            raise ValueError(" · ".join(errors))
        if not window:
            self.connection_result(conn, "Connected", cursor=now)

    def calendars(self):
        return {
            c["identity"]: c
            for c in self.db.rows("connections")
            if "Calendar" in c.get("google_services", [])
        }

    def connection_result(self, conn, status, cursor=None):
        with self.db.atomic():
            c = self.db.get("connections", conn["id"])
            if not c or c.get("revision") != conn.get("revision"):
                return
            if cursor is not None:
                c["cursor"] = max(c.get("cursor", 0), cursor)
            if c["status"] != status or status.startswith("Needs attention"):
                self.db.log("Connection", c["label"] + " · " + status, connection=c["id"])
            c.update(
                status=status,
                next=self.now() + (1 if cursor and cursor < self.now() - 65 else c.get("interval", 60)),
            )
            self.db.put("connections", c)
