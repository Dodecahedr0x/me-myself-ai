"""Tasks on the same thread, and tasks that wait for or replace others.
See "Overlapping and dependent tasks" in docs/specs/task-workflow.md."""

from .common import BUSY, CODE_KINDS, TERMINAL, digest, unpromoted

NEWS_WAIT = 600  # seconds a task waits for a newer message on its thread to be read


class Overlaps:
    @staticmethod
    def thread_key(e):
        """The conversation or GitHub item an event belongs to, or "" when its source has none."""
        raw = e.get("raw") or {}
        context = raw.get("context") or {}
        if "is_pull_request" in context:
            return raw["destination"].casefold()  # the same item, whichever connection read it
        thread = context.get("thread") or context.get("message_id")
        return digest(e["connection"], thread) if thread else ""

    def thread_groups(self, tasks, events):
        """The started, unfinished tasks of each thread, by the time of their evidence."""
        groups = {}
        for t in tasks:
            e = events.get(t.get("event"))
            if (not e or t["status"] in TERMINAL | {"paused"} or unpromoted(t) or t.get("parent") or t.get("special")
                    or t["kind"] in {"commitment", "calendar"}):
                continue
            key = self.thread_key(e)
            if key:
                groups.setdefault(key, []).append(t)
        for group in groups.values():
            group.sort(key=lambda t: (events[t["event"]]["raw"]["timestamp"], t["created"]))
        return groups

    def in_flight(self, t):
        """An agent or a send works on it, or its approved version is about to go out."""
        return (t["status"] in BUSY | {"working", "reviewing"}
                or "task:" + t["id"] in self.jobs or "send:" + t["id"] in self.jobs
                or t["status"] == "review" and t.get("approved_version") == t["version"])

    @staticmethod
    def has_begun(t):
        """It holds edits or published milestones that another task cannot take over."""
        return bool(t.get("milestones") or t.get("changes") and t["status"] not in {"failed", "question"})

    @staticmethod
    def is_reply(t, e):
        """Only answers on a thread replace each other. Code work and the task of a GitHub item itself stay."""
        return t["kind"].lower() not in CODE_KINDS and not e["raw"]["key"].startswith("issue:")

    def replacements(self, tasks, groups, events):
        """(older task, newer task) for each task that a newer one makes obsolete."""
        for group in groups.values():
            replies = [t for t in group if self.is_reply(t, events[t["event"]])]
            yield from ((old, replies[-1]) for old in replies[:-1])
        by_id = {t["id"]: t for t in tasks}
        for t in tasks:
            if t["status"] not in TERMINAL:
                yield from ((by_id[i], t) for i in t.get("replaces") or [] if i in by_id and i != t["id"])

    def settle_overlaps(self, tasks, events, now):
        """Close replaced tasks. Returns why each task that must not start yet waits, by its id."""
        by_event = {e["id"]: e for e in events}
        groups = self.thread_groups(tasks, by_event)
        closed, waits = set(), {}
        for old, new in self.replacements(tasks, groups, by_event):
            if old["status"] in TERMINAL or old["id"] in closed or new["id"] in closed:
                continue
            if self.in_flight(old) or self.has_begun(old) or not self.replace(old, new):
                waits[new["id"]] = self.waiting_for(old)
            else:
                closed.add(old["id"])
        by_id = {t["id"]: t for t in tasks}
        for t in tasks:
            if t["status"] in {"queued", "scheduled"} and t.get("after"):
                left = [by_id[i] for i in t["after"] if i in by_id and by_id[i]["status"] not in TERMINAL and i not in closed]
                if left:
                    waits.setdefault(t["id"], self.waiting_for(left[0]))
        for key, group in groups.items():
            waits.update(self.turns([t for t in group if t["id"] not in closed], waits, now))
        self.wait_for_news(groups, by_event, waits, now)
        self.show_waits(by_id, waits)
        return waits

    @staticmethod
    def waiting_for(t):
        return f"Waiting for {t['title']} to finish first"

    def turns(self, group, waits, now):
        """One agent at a time on a thread: the waits of the others."""
        found = {}
        ready = [t for t in group if t["status"] in {"queued", "scheduled"} and t.get("due", 0) <= now
                 and t["id"] not in waits]
        # Work that has begun goes first, so two tasks can never wait for each other. Then the older message.
        ready.sort(key=self.has_begun, reverse=True)
        for t in ready:
            blocker = next((o for o in group if o is not t and (
                self.in_flight(o) or self.has_begun(o) and not self.has_begun(t))), None)
            blocker = blocker or (ready[0] if t is not ready[0] else None)
            if blocker:
                found[t["id"]] = self.waiting_for(blocker)
        return found

    def wait_for_news(self, groups, events, waits, now):
        """A newer message that is not read yet can bring a task that replaces this one."""
        news = {}
        for e in events.values():
            raw = e.get("raw") or {}
            if (e["state"] in {"new", "working"} and not raw.get("authored") and now - raw["timestamp"] < NEWS_WAIT
                    and not self.scope.matches(e)):
                key = self.thread_key(e)
                news[key] = max(news.get(key, 0), raw["timestamp"])
        for key in news.keys() & groups.keys():
            for t in groups[key]:
                if events[t["event"]]["raw"]["timestamp"] < news[key] and not self.has_begun(t):
                    waits.setdefault(t["id"], "Waiting for new activity on this thread to be read")

    def show_waits(self, by_id, waits):
        """Tell the user why a queued task does not start."""
        for ident, reason in waits.items():
            t = by_id[ident]
            if t["status"] not in {"queued", "scheduled"} or t["reason"] == reason or not self.owns("task:" + ident):
                continue
            with self.db.atomic():
                current = self.db.get("tasks", ident)
                if current["version"] == t["version"]:
                    current.setdefault("reason_before_wait", current["reason"])
                    current["reason"] = reason
                    self.save(current, reason)

    @staticmethod
    def end_wait(t):
        """Restore the reason that a wait covered, when the task starts."""
        if "reason_before_wait" in t:
            t["reason"] = t.pop("reason_before_wait")

    def replace(self, old, new):
        """Close an idle task in favour of a newer one, with its open steps. False if another instance owns it
        or it changed meanwhile."""
        if not self.owns("task:" + old["id"]):
            return False
        reason = "Replaced by a newer task: " + new["title"]
        with self.db.atomic():
            current = self.db.get("tasks", old["id"])
            if current["version"] != old["version"]:
                return False
            current.update(status="closed", superseded_by=new["id"], reason=reason, question="", decision_id="",
                           retired_draft=current["draft"] or current.get("retired_draft", ""), draft="")
            self.save(current, reason)
            for step in self.db.rows("tasks"):
                if step.get("parent") == old["id"] and step.get("depth") and step["status"] not in TERMINAL:
                    step.update(status="closed", draft="", question="", decision_id="", reason=reason)
                    self.save(step, reason)
        return True

    def add_related_tasks(self, t, context):
        """Give the agent what the tasks it replaces had prepared, and what the tasks it waited for found."""
        tasks = {row["id"]: row for row in self.db.rows("tasks")}
        replaced, newer = [], {t["id"]}
        while newer:
            found = [row for row in tasks.values() if row.get("superseded_by") in newer]
            replaced += found
            newer = {row["id"] for row in found} - {t["id"]}
        if replaced:
            context["replaced_tasks"] = [
                dict(title=x["title"], body=x["body"][:3000], draft=x.get("retired_draft", "")[:3000],
                     result=x["result"][:3000], answers=x["feedback"][-3:],
                     delivered=[r["text"][:1500] for r in x["receipts"]])
                for x in replaced[:6]]
        prerequisites = [tasks[i] for i in t.get("after") or [] if i in tasks]
        if prerequisites:
            context["prerequisites"] = [dict(title=x["title"], status=x["status"], result=x["result"][:3000])
                                        for x in prerequisites]
