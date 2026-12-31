"""Which instance does the work: ownership, slots, balancing and takeover."""

import os
import re
import shutil
import subprocess
import time

import sync as instances

from .common import TAKEOVER_SECONDS, TERMINAL, has_synced_login


class Capacity:
    def owns(self, item):
        return self.instances.owns(item)

    def idle(self, item):
        """An item can be handed over only while nothing runs or sends for it."""
        kind, _, key = item.partition(":")
        if kind == "task":
            t = self.db.get("tasks", key)
            return not ({"task:" + key, "send:" + key} & set(self.jobs)) and (
                not t or t["status"] not in {"working", "sending"})
        if kind == "connection":
            return "sync:" + key not in self.jobs
        return "orchestrator" not in self.jobs

    def slots(self):
        configured = self.settings().get("slots")
        if configured:
            return int(configured)
        return 2 if os.uname().sysname == "Darwin" else max(1, (os.cpu_count() or 2) - 1)

    def running_tasks(self):
        return sum(1 for key, job in self.jobs.items() if key.startswith("task:") and not job.done())

    def agent_states(self):
        try:
            return {row["id"]: row["state"] for row in self.agents.inventory()["harnesses"]}
        except Exception:
            return {}

    def on_battery(self):
        """Mac only, checked at most once a minute."""
        if os.uname().sysname != "Darwin":
            return False
        cached = getattr(self, "_battery", None)
        if cached and time.monotonic() - cached[0] < 60:
            return cached[1]
        try:
            out = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=5).stdout
            value = "Battery Power" in out
        except Exception:
            value = False
        self._battery = (time.monotonic(), value)
        return value

    def absent(self):
        """Preparing for sleep or stop. Expires on its own, so waking from sleep resumes work."""
        return self.absence and self.absence[1] > self.now()

    def capacity(self):
        """Advertised to peers on every exchange. See "Phase 3 design" in instances-and-sync.md."""
        settings = self.settings()
        slots = self.slots()
        states = self.agent_states()
        return dict(
            slots=slots, free=max(0, slots - self.running_tasks()),
            preference=settings.get("preference", "first"),
            state=self.absence[0] if self.absent() else "active",
            battery=self.on_battery(),
            task_ready=states.get(settings.get("provider", "")) == "ready",
            hermes_ready=states.get("hermes") == "ready",
            origins=self.local_origins(),
            can_clone=bool(shutil.which("git")),
            trust=True,  # respects held_proposal and auto_repository
            platform=self.instances.me()["platform"],
        )

    @staticmethod
    def eligible(info):
        return bool(info) and info.get("preference") != "never" and info.get("task_ready") \
            and info.get("state", "active") == "active"

    @staticmethod
    def rank(peer):
        info = peer["capacity"]
        return (info.get("preference") != "first", bool(info.get("battery")), -info.get("free", 0), peer["id"])

    def fresh_peers(self):
        now = self.now()
        found = []
        for p in self.instances.peers():
            info = (p.get("info") or {}).get("capacity")
            if p.get("trusted") and info and now - p.get("last_seen", 0) <= instances.FRESH_SECONDS:
                found.append(dict(id=p["id"], name=p["name"], capacity=dict(info),
                                  platform=(p.get("info") or {}).get("platform", "")))
        return found

    def pinned(self, t):
        """Tasks that stay with their owner: local evidence, desktop sources, app checks, and code work whose
        repository is not chosen yet. Code work with a repository moves to instances with that origin."""
        if any("connection" not in e for e in t.get("evidence") or []):
            return True
        if t.get("special") in {"self_check", "app_finding"}:
            return True
        if t.get("kind") in {"bug", "bugfix", "coding", "code"} and not t.get("repository"):
            return True
        e = self.db.get("events", t.get("event", "")) if t.get("event") else None
        c = self.db.get("connections", e["connection"]) if e else None
        return bool(c and c.get("workspace_profile"))

    def required_origin(self, t):
        if not t.get("repository"):
            return ""
        if t.get("repository_origin"):
            return t["repository_origin"]
        return self.origin_of(t["repository"]) if self.owns("task:" + t["id"]) else ""

    # Questions about state the app records or can look up. See "State the app can look up" in task-execution.md.
    STATE_QUESTION = re.compile(
        r"\b(?:which|what)\s+(?:pr|pull request|branch|instance|machine|commit)\b"
        r"|\b(?:is|was|has|have)\s+(?:it|they|this|that|the\s+(?:pr|pull request|branch|fix))\s+(?:been\s+)?merged\b"
        r"|\bonly\s+on\s+\S+\?"
        r"|\b(?:pr|pull request)\s+(?:is\s+)?(?:open|linked|merged)\b.*\?", re.I)

    # Agent names for the machine kinds a check can need, and how instances report them.
    PLATFORMS = {"macos": "darwin", "linux": "linux"}

    PLATFORM_NAMES = {"darwin": "Mac", "linux": "Linux"}

    PLATFORM_WAIT = 1800

    REFRESH_INTERVAL = 600  # seconds between default branch checks for an unpublished fix

    @staticmethod
    def platform_fits(t, info):
        need = t.get("needs_platform")
        return not need or info.get("platform") == need

    def platform_peer(self, t):
        """A reachable paired instance of the machine kind this task's check needs."""
        return next((p for p in sorted(self.fresh_peers(), key=self.rank)
                     if self.eligible(p["capacity"]) and self.can_take(t, p["capacity"])), None)

    def waiting_for_platform(self, t):
        """Hold a task here only while a fitting instance can take it, for at most PLATFORM_WAIT.
        See "Checks this machine cannot run" in task-execution.md."""
        if self.platform_fits(t, {"platform": self.instances.me()["platform"]}):
            return False
        return self.now() - t.get("platform_since", 0) < self.PLATFORM_WAIT and bool(self.platform_peer(t))

    def can_take(self, t, info):
        if not self.platform_fits(t, info):
            return False
        origin = self.required_origin(t)
        if t.get("repository") and not origin:
            return False
        return not origin or origin in (info.get("origins") or []) or bool(info.get("can_clone"))

    def takeover_rank(self, instance_id, info, platform):
        return (info.get("state", "active") != "active", platform == "darwin", bool(info.get("battery")), instance_id)

    def lost_peers(self):
        """Instances the user removed, and paired ones silent for TAKEOVER_SECONDS."""
        now = self.now()
        return [p for p in self.db.rows("peers") if p.get("removed") or (
            p.get("trusted") and now - p.get("last_seen", p.get("paired_at", now)) > TAKEOVER_SECONDS)]

    def auto_takeover(self):
        """Take over from instances silent for TAKEOVER_SECONDS, or removed, without asking the user.
        Only the best-ranked live instance does it. See "Automatic takeover" in instances-and-sync.md."""
        lost = self.lost_peers()
        if not lost:
            return 0
        me = self.capacity()
        mine = self.takeover_rank(self.instances.id, me, self.instances.me()["platform"])
        if any(self.takeover_rank(p["id"], p["capacity"], p["platform"]) < mine for p in self.fresh_peers()):
            return 0
        taken = 0
        for peer in lost:
            items = [r["id"] for r in self.db.rows("owners") if r["owner"] == peer["id"] and self.can_serve(r["id"], me)]
            if items:
                taken += self.take_items(peer, items)
        return taken

    def can_serve(self, item, me):
        kind, _, key = item.partition(":")
        if kind == "connection":
            c = self.db.get("connections", key)
            return bool(c and self.movable_connection(c))
        if kind == "task":
            return self.can_serve_task(self.db.get("tasks", key))
        return item == instances.ORCHESTRATOR and me.get("hermes_ready")

    def can_serve_task(self, t):
        if not t or t["status"] in TERMINAL or self.pinned(t):
            return False
        return not t.get("repository") or bool(t.get("repository_origin") and (
            self.find_checkout(t["repository_origin"]) or t.get("repository_remote")))

    def take_items(self, peer, items):
        # Prepare repository checkouts first, outside the database transaction.
        items, checkouts = self.prepare_takeover(items)
        taken = self.instances.takeover(peer["id"], items)
        with self.db.atomic():
            for item in taken:
                kind, _, key = item.partition(":")
                t = self.db.get("tasks", key) if kind == "task" else None
                if t:
                    self.restart_taken_task(t, peer, checkouts.get(item))
            self.db.log("Taken over", f"{len(taken)} items from {peer['name']}, silent or removed")
        self.wake.set()
        return len(taken)

    def prepare_takeover(self, items):
        """Get a checkout here for each repository task. Returns the items to take, without the tasks whose
        checkout failed, and the checkouts by item."""
        checkouts = {}
        for item in items:
            t = self.db.get("tasks", item[5:]) if item.startswith("task:") else None
            if t and t.get("repository"):
                try:
                    checkouts[item] = self.checkout_for(t["repository_origin"], t.get("repository_remote", ""))
                except Exception as exc:
                    self.db.log("Not taken over", f"{item}: {exc}", task=item[5:])
        return [i for i in items if not i.startswith("task:") or i in checkouts
                or not (self.db.get("tasks", i[5:]) or {}).get("repository")], checkouts

    def restart_taken_task(self, t, peer, checkout):
        """Continue a task without its worktree, which stayed on the instance that went silent."""
        note = f"Taken over from {peer['name']}, which went silent"
        if checkout is not None:
            t["repository"] = checkout
        if t["status"] == "sending" or (t["status"] == "uncertain" and t.get("worktree")):
            # The provider may have the write. Only the user can say so, with or without a worktree.
            t.update(worktree="", status="uncertain", result=note + " during a send. Check whether it was "
                     "delivered before sending again.")
        elif t.get("worktree") and t["status"] == "question":
            # Keep the question: running again would only ask it again. Answering starts a fresh worktree.
            t.update(worktree="", reason=f"Waiting for your answer. The worktree on {peer['name']} could "
                     "not be reached, so this task restarts from a fresh one once answered")
        elif t.get("worktree"):
            t.update(worktree="", status="queued", draft="",
                     reason=f"Restarted here: the worktree on {peer['name']} could not be reached")
        elif t["status"] in {"working", "reviewing"}:
            t["status"] = "queued"
        if t["status"] == "review":
            t["takeover_version"] = t["version"] + 1  # save() moves the version to this value
        self.save(t, note)

    @staticmethod
    def always_on_peer(peers):
        servers = [p for p in peers if p["platform"] != "darwin" and p["capacity"].get("state", "active") == "active"]
        return min(servers, key=lambda p: p["id"], default=None)

    def prefer_always_on(self, peers):
        """On a Mac, offer connections and the orchestrator to an active non-Mac peer."""
        if self.instances.me()["platform"] != "darwin" or self.absent():
            return
        target = self.always_on_peer(peers)
        if not target:
            return
        now = self.now()
        items = ["connection:" + c["id"] for c in self.db.rows("connections") if self.movable_connection(c)]
        if target["capacity"].get("hermes_ready"):
            items.append(instances.ORCHESTRATOR)
        for item in items:
            if self.owns(item) and item not in self.recent_offers:
                self.offer_to(target, item, now)

    def offer_to(self, peer, item, now):
        """Offer an item and remember it, so it is not offered again for a minute. Returns whether it was offered."""
        offered = self.instances.offer(item, peer["id"], self.idle)
        if offered:
            self.recent_offers[item] = now
        return offered

    movable_connection = staticmethod(has_synced_login)  # A peer can poll it with the synced login.

    def balance(self):
        """Offer queued work to peers with capacity, and ask for work when idle."""
        peers = self.fresh_peers()
        if not peers:
            return
        self.share_github_logins()
        now = self.now()
        me = self.capacity()
        free = me["free"] if self.eligible(me) else 0
        for key in [k for k, at in self.recent_offers.items() if now - at > 60]:
            del self.recent_offers[key]
        mine, theirs = self.waiting_tasks(me, now)
        self.prefer_always_on(peers)
        self.record_origins()
        free = self.offer_waiting(mine, peers, me, free, now)
        if free > 0 and not self.absent():
            self.request_waiting(theirs, peers, free, now)

    def waiting_tasks(self, me, now):
        """Due tasks that can move, oldest first: those owned here, and items of others that could run here."""
        mine, theirs = [], []
        for t in sorted(self.db.rows("tasks"), key=lambda t: t.get("created", 0)):
            if t["status"] not in {"queued", "scheduled"} or t.get("due", 0) > now or self.pinned(t):
                continue
            item = "task:" + t["id"]
            if self.owns(item):
                if item not in self.jobs:
                    mine.append(t)
            elif self.can_take(t, me):
                theirs.append(item)
        return mine, theirs

    def best_taker(self, t, peers):
        """The peer to offer a task to, if one has a free slot and did not decline it recently."""
        takers = [p for p in peers if self.eligible(p["capacity"]) and p["capacity"].get("free", 0) > 0
                  and self.can_take(t, p["capacity"])
                  and not self.instances.declined_recently("task:" + t["id"], p["id"])]
        return min(takers, key=self.rank, default=None)

    def offer_waiting(self, tasks, peers, me, free, now):
        """Keep tasks for the free slots here and offer the others. Returns the slots still free."""
        first = me["preference"] == "first"
        for t in tasks:
            item = "task:" + t["id"]
            t = self.db.get("tasks", t["id"]) or t
            best = self.best_taker(t, peers)
            peer_goes_first = not first and best and best["capacity"].get("preference") == "first"
            if free > 0 and self.platform_fits(t, me) and not peer_goes_first:
                free -= 1
            elif best and item not in self.recent_offers and self.offer_to(best, item, now):
                best["capacity"]["free"] -= 1
                self.db.log("Handing over", f"{item} to {best['name']}: "
                            + ("no free slot here" if self.eligible(me) else "not eligible here"), task=t["id"])
        return free

    def request_waiting(self, items, peers, free, now):
        """Ask for tasks whose owner has no slot for them, up to the free slots here."""
        owners = {p["id"]: p for p in peers}
        for item in items:
            if free <= 0:
                return
            record = self.instances.owner(item)
            owner = owners.get(record["owner"]) if record else None
            if not owner or item in self.recent_offers:
                continue
            info = owner["capacity"]
            if info.get("free", 0) <= 0 or not self.eligible(info):
                self.instances.request_move(item, self.instances.id)
                self.recent_offers[item] = now
                free -= 1

    def prepare_absence(self, reason="sleeping", timeout=20, exchange=None):
        """Hand idle items to the best fresh peer before sleep or stop. Returns (handed, kept)."""
        deadline = self.now() + timeout
        self.absence = (reason, deadline + 60)
        exchange = exchange or self.instances.exchange_all
        # Background sync keeps peer freshness current; a peer silent for a minute is not worth a wait.
        if self.fresh_peers():
            exchange(self.capacity)
        peers = sorted(self.fresh_peers(), key=self.rank)
        if not peers:
            self.db.log("Absence", f"{reason.title()} with no reachable instance; work stays here.")
            return 0, 0
        wanted = self.absence_targets(peers)
        handed = self.hand_over(wanted, exchange, deadline)
        kept = len(wanted) - handed
        self.db.log("Absence", f"{reason.title()}: handed {handed} items to {peers[0]['name']}"
                    + (f"; {kept} stayed here" if kept else ""))
        return handed, kept

    def absence_targets(self, peers):
        """Which of these ranked peers should get each item owned here."""
        wanted = {}
        for t in self.db.rows("tasks"):
            if t["status"] in TERMINAL or self.pinned(t) or not self.owns("task:" + t["id"]):
                continue
            target = self.absence_peer(t, peers)
            if target:
                wanted["task:" + t["id"]] = target
        for c in self.db.rows("connections"):
            if self.movable_connection(c) and self.owns("connection:" + c["id"]):
                wanted["connection:" + c["id"]] = peers[0]
        hermes_peer = next((p for p in peers if p["capacity"].get("hermes_ready")), None)
        if hermes_peer and self.owns(instances.ORCHESTRATOR):
            wanted[instances.ORCHESTRATOR] = hermes_peer
        return wanted

    def absence_peer(self, t, peers):
        if t["status"] == "backlog":
            # Inspected by whoever reads the account, so it goes where its connection goes.
            e = self.db.get("events", t.get("event", ""))
            c = self.db.get("connections", e["connection"]) if e else None
            return peers[0] if c and self.movable_connection(c) and self.owns("connection:" + c["id"]) else None
        return next((p for p in peers if p["capacity"].get("preference") != "never" and p["capacity"].get("task_ready")
                     and self.can_take(t, p["capacity"])), None)

    def hand_over(self, wanted, exchange, deadline):
        """Offer the items until their peers have confirmed all of them or time is up. Returns how many moved."""
        offered = set()
        while True:
            for item, peer in wanted.items():
                if item not in offered and self.instances.offer(item, peer["id"], self.idle):
                    offered.add(item)
            self.instances.wake.set()
            exchange(self.capacity)
            handed = sum((self.instances.owner(i) or {}).get("owner") != self.instances.id for i in offered)
            if handed == len(wanted) or self.now() >= deadline:
                return handed
            time.sleep(0.3)
