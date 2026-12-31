"""Which instance does the work: ownership, slots, checkouts for handed-over tasks, and balancing."""

import os
import re
import shutil
import subprocess
import time

import connectors
import github_signin
import sync as instances
import worker

from .common import GITHUB_CLI_LOGIN, SyncedSecrets, TAKEOVER_SECONDS, TERMINAL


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

    def checkout_for(self, origin, remote):
        """This instance's checkout of an origin, cloned into the data directory when missing."""
        path = self.find_checkout(origin)
        if path:
            return path
        if not remote:
            raise ValueError(f"No checkout of {origin} here and no address to clone it from.")
        with self.clone_lock:
            return self.clone_for(origin, remote)

    def share_github_logins(self):
        """Copy each GitHub CLI login that exists here into the synced store, so peers can read the same
        repositories. Checked every ten minutes. See "Logins" in instances-and-sync.md."""
        if self.now() < self.next_github_share:
            return
        self.next_github_share = self.now() + 600
        for c in self.db.rows("connections"):
            if c.get("auth_method") != "gh_account" or not c.get("identity"):
                continue
            try:
                token = github_signin.token_for(c["identity"])
            except (RuntimeError, OSError):
                continue  # No GitHub CLI login for this account on this instance.
            key = GITHUB_CLI_LOGIN + c["identity"].casefold()
            try:
                current = connectors._secret(key)
            except Exception:
                current = None
            if current != token:
                SyncedSecrets.store(key, token)
                self.instances.record_secret(key, token)

    def github_token(self, origin):
        """A synced GitHub login for github.com/owner/repo: the account that connected that repository, else
        the only connected account."""
        if not origin or not origin.startswith("github.com/"):
            return None
        slug = origin.split("/", 1)[1].casefold()
        connections = self.db.rows("connections")
        accounts = {c["id"]: c for c in connections if c.get("auth_method") == "gh_account" and c.get("identity")}
        owner = next((accounts.get(c.get("github_parent")) for c in connections
                      if c.get("kind") == "github" and c.get("config", {}).get("repository", "").casefold() == slug
                      and c.get("github_parent") in accounts), None)
        if not owner and len(accounts) == 1:
            owner = next(iter(accounts.values()))
        if not owner:
            return None
        try:
            return connectors._secret(GITHUB_CLI_LOGIN + owner["identity"].casefold()) or None
        except Exception:
            return None

    def clone_missing(self, slug):
        """A GitHub task's repository with no copy on this machine is cloned rather than asked about. A failure
        is logged once and not retried for an hour. See "Global work and project repositories" in
        task-execution.md."""
        origin = "github.com/" + slug
        if self.clone_failures.get(origin, 0) > self.now():
            return None
        try:
            with self.clone_lock:
                return self.clone_for(origin, "https://" + origin, "for a task whose repository was not on this machine")
        except (ValueError, OSError, worker.WorkerError) as exc:
            self.clone_failures[origin] = self.now() + 3600
            self.db.log("Repository not cloned", f"{origin}: {exc}")
            return None

    def clone_for(self, origin, remote, purpose="for a task handed to this instance"):
        self.origin_cache.clear()
        path = self.find_checkout(origin)
        if path:
            return path
        target = self.db.root / "checkouts" / re.sub(r"[^\w.-]+", "_", origin).strip("_")
        token = self.github_token(origin)
        if token and origin.startswith("github.com/"):
            remote = "https://" + origin  # The synced login works over HTTPS, whatever protocol the Mac uses.
        path = str(worker.clone_checkout(remote, target, token=token))
        if worker.checkout_origin(path) != origin:
            raise ValueError(f"The clone of {remote} has a different origin.")
        with self.db.atomic():
            local = self.db.get("local", "checkouts") or {"id": "checkouts", "paths": []}
            local["paths"] = list(dict.fromkeys(local["paths"] + [path]))
            self.db.put("local", local)
        self.origin_cache.clear()
        self.db.log("Repository cloned", f"{origin} into {path} {purpose}")
        return path

    def package(self, item, to):
        """Runs before an offer: a task's repository origin, and its worktree as a bundle."""
        kind, _, key = item.partition(":")
        t = self.db.get("tasks", key) if kind == "task" else None
        if not t or not t.get("repository"):
            return None
        origin = self.origin_of(t["repository"])
        if not origin:
            raise ValueError("The task's checkout has no origin remote, so no other instance can take it.")
        package = dict(origin=origin, remote=worker.checkout_remote(t["repository"]), task=key)
        if t.get("worktree"):
            package.update(worker.export_worktree(t["worktree"], key))
        return package

    def accept(self, offer, package):
        """Runs before confirming an offer: recreate a task's worktree in this instance's checkout."""
        kind, _, key = offer["item"].partition(":")
        if kind != "task" or not package:
            return {}
        path = self.checkout_for(package["origin"], package.get("remote", ""))
        fields = dict(repository=path, repository_origin=package["origin"],
                      repository_remote=package.get("remote", ""))
        if package.get("bundle"):
            fields["worktree"] = str(worker.import_worktree(path, self.db.root / "worktrees", key, package,
                                                            token=self.github_token(package["origin"])))
        self.db.log("Task received", f"{key} with {'its worktree' if package.get('bundle') else 'its repository'}"
                    f" in {path}", task=key)
        return fields

    def takeover_rank(self, instance_id, info, platform):
        return (info.get("state", "active") != "active", platform == "darwin", bool(info.get("battery")), instance_id)

    def auto_takeover(self):
        """Take over from instances silent for TAKEOVER_SECONDS, or removed, without asking the user.
        Only the best-ranked live instance does it. See "Automatic takeover" in instances-and-sync.md."""
        now = self.now()
        gone = [p for p in self.db.rows("peers") if p.get("removed") or (
            p.get("trusted") and now - p.get("last_seen", p.get("paired_at", now)) > TAKEOVER_SECONDS)]
        if not gone:
            return 0
        me = self.capacity()
        mine = self.takeover_rank(self.instances.id, me, self.instances.me()["platform"])
        if any(self.takeover_rank(p["id"], p["capacity"], p["platform"]) < mine for p in self.fresh_peers()):
            return 0
        taken = 0
        for peer in gone:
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
            t = self.db.get("tasks", key)
            if not t or t["status"] in TERMINAL or self.pinned(t):
                return False
            return not t.get("repository") or bool(t.get("repository_origin") and (
                self.find_checkout(t["repository_origin"]) or t.get("repository_remote")))
        return item == instances.ORCHESTRATOR and me.get("hermes_ready")

    def take_items(self, peer, items):
        # Prepare repository checkouts first, outside the database transaction.
        checkouts = {}
        for item in items:
            t = self.db.get("tasks", item[5:]) if item.startswith("task:") else None
            if t and t.get("repository"):
                try:
                    checkouts[item] = self.checkout_for(t["repository_origin"], t.get("repository_remote", ""))
                except Exception as exc:
                    self.db.log("Not taken over", f"{item}: {exc}", task=item[5:])
        items = [i for i in items if not i.startswith("task:") or i in checkouts
                 or not (self.db.get("tasks", i[5:]) or {}).get("repository")]
        taken = self.instances.takeover(peer["id"], items)
        with self.db.atomic():
            for item in taken:
                kind, _, key = item.partition(":")
                t = self.db.get("tasks", key) if kind == "task" else None
                if not t:
                    continue
                note = f"Taken over from {peer['name']}, which went silent"
                if item in checkouts:
                    t["repository"] = checkouts[item]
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
            self.db.log("Taken over", f"{len(taken)} items from {peer['name']}, silent or removed")
        self.wake.set()
        return len(taken)

    def prefer_always_on(self, peers):
        """On a Mac, offer connections and the orchestrator to an active non-Mac peer."""
        if self.instances.me()["platform"] != "darwin" or self.absent():
            return
        servers = [p for p in peers if p["platform"] != "darwin" and p["capacity"].get("state", "active") == "active"]
        if not servers:
            return
        target = min(servers, key=lambda p: p["id"])
        now = self.now()
        items = ["connection:" + c["id"] for c in self.db.rows("connections") if self.movable_connection(c)]
        if target["capacity"].get("hermes_ready"):
            items.append(instances.ORCHESTRATOR)
        for item in items:
            if self.owns(item) and item not in self.recent_offers and self.instances.offer(item, target["id"], self.idle):
                self.recent_offers[item] = now

    @staticmethod
    def movable_connection(c):
        """Connections a peer can poll with synced logins."""
        return not (c.get("workspace_profile") or c.get("github_parent")
                    or c.get("auth_method") in {"gh_account", "gh_repository"})

    def balance(self):
        """Offer queued work to peers with capacity, and ask for work when idle."""
        peers = self.fresh_peers()
        if not peers:
            return
        self.share_github_logins()
        now = self.now()
        me = self.capacity()
        free = me["free"] if self.eligible(me) else 0
        first = me["preference"] == "first"
        offered = self.recent_offers
        for key in [k for k, at in offered.items() if now - at > 60]:
            del offered[key]
        mine, theirs = [], []
        for t in sorted(self.db.rows("tasks"), key=lambda t: t.get("created", 0)):
            if t["status"] not in {"queued", "scheduled"} or t.get("due", 0) > now or self.pinned(t):
                continue
            item = "task:" + t["id"]
            if self.owns(item):
                if "task:" + t["id"] not in self.jobs:
                    mine.append((item, t))
            elif self.can_take(t, me):
                theirs.append(item)
        self.prefer_always_on(peers)
        self.record_origins()
        for item, t in mine:
            t = self.db.get("tasks", t["id"]) or t
            ranked = sorted((p for p in peers if self.eligible(p["capacity"]) and p["capacity"].get("free", 0) > 0
                             and self.can_take(t, p["capacity"])
                             and not self.instances.declined_recently(item, p["id"])), key=self.rank)
            best = ranked[0] if ranked else None
            stay = free > 0 and self.platform_fits(t, me) and not (
                not first and best and best["capacity"].get("preference") == "first")
            if stay:
                free -= 1
            elif best and item not in offered:
                if self.instances.offer(item, best["id"], self.idle):
                    offered[item] = now
                    best["capacity"]["free"] -= 1
                    self.db.log("Handing over", f"{item} to {best['name']}: "
                                + ("no free slot here" if self.eligible(me) else "not eligible here"),
                                task=item[5:] if item.startswith("task:") else "")
        if free <= 0 or self.absent():
            return
        owners = {p["id"]: p for p in peers}
        for item in theirs:
            record = self.instances.owner(item)
            owner = owners.get(record["owner"]) if record else None
            if not owner or item in offered or free <= 0:
                continue
            info = owner["capacity"]
            if info.get("free", 0) <= 0 or not self.eligible(info):
                self.instances.request_move(item, self.instances.id)
                offered[item] = now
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
        task_peers = [p for p in peers if p["capacity"].get("preference") != "never"
                      and p["capacity"].get("task_ready")] or []
        hermes_peers = [p for p in peers if p["capacity"].get("hermes_ready")]
        wanted = {}
        for t in self.db.rows("tasks"):
            if t["status"] in TERMINAL or self.pinned(t) or not self.owns("task:" + t["id"]):
                continue
            target = next((p for p in task_peers if self.can_take(t, p["capacity"])), None)
            if t["status"] == "backlog":
                # Inspected by whoever reads the account, so it goes where its connection goes.
                e = self.db.get("events", t.get("event", ""))
                c = self.db.get("connections", e["connection"]) if e else None
                target = peers[0] if c and self.movable_connection(c) and self.owns("connection:" + c["id"]) else None
            if target:
                wanted["task:" + t["id"]] = target
        for c in self.db.rows("connections"):
            if self.movable_connection(c) and self.owns("connection:" + c["id"]):
                wanted["connection:" + c["id"]] = peers[0]
        if hermes_peers and self.owns(instances.ORCHESTRATOR):
            wanted[instances.ORCHESTRATOR] = hermes_peers[0]
        offered = set()
        while True:
            for item, peer in wanted.items():
                if item not in offered and self.instances.offer(item, peer["id"], self.idle):
                    offered.add(item)
            self.instances.wake.set()
            exchange(self.capacity)
            handed = [i for i in offered if (self.instances.owner(i) or {}).get("owner") != self.instances.id]
            if len(handed) == len(wanted) or self.now() >= deadline:
                break
            time.sleep(0.3)
        kept = len(wanted) - len(handed)
        self.db.log("Absence", f"{reason.title()}: handed {len(handed)} items to {peers[0]['name']}"
                    + (f"; {kept} stayed here" if kept else ""))
        return len(handed), kept
