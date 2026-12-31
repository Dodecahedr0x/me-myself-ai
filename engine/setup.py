"""Guided setup, paired instances and connected accounts."""

import os

import connectors
import github_signin
import sync as instances
import worker
import workspace_bridge
from store import uid

from .common import digest, required


class Setup:
    def setup_state(self, refresh=False):
        """Each setup step and whether it is ready, worked out from the workspace on every call."""
        inventory = self.agents.inventory(refresh)
        harness = {h["id"]: h for h in inventory["harnesses"]}
        settings = self.settings()
        provider = settings.get("provider")
        local = self.db.get("local", "setup") or {}
        connections = [c for c in self.db.rows("connections")
                       if not c.get("github_parent") and not c.get("slack_parent")]
        projects = [p for p in self.db.rows("projects") if p.get("repos")]
        agent = harness.get(provider, {})
        hermes = harness.get("hermes", {})
        # Who owns what, so the guide can say what runs where.
        owned = {}
        for record in self.db.rows("owners"):
            owned.setdefault(record["owner"], []).append(record["id"])
        peers = []
        for p in self.instances.peers():
            if p.get("trusted"):
                capacity = (p.get("info") or {}).get("capacity") or {}
                theirs = owned.get(p["id"], [])
                peers.append(dict(
                    name=p["name"], platform=p.get("platform", ""), address=p.get("address", ""),
                    state=p.get("state", ""), error=p.get("error", ""), last_seen=p.get("last_seen"),
                    online=bool(p.get("last_seen")) and self.now() - p["last_seen"] <= instances.FRESH_SECONDS,
                    agent_ready=bool(capacity.get("task_ready")), hermes_ready=bool(capacity.get("hermes_ready")),
                    slots=capacity.get("slots", 0), free=capacity.get("free", 0),
                    connections=sum(1 for i in theirs if i.startswith("connection:")),
                    tasks=sum(1 for i in theirs if i.startswith("task:")),
                    orchestrator=instances.ORCHESTRATOR in theirs))
        all_connections = self.db.rows("connections")
        placement = dict(
            here=sum(1 for c in all_connections if self.owns("connection:" + c["id"])),
            total=len(all_connections),
            # GitHub CLI and browser-profile logins live on this machine and don't sync.
            local_only=sum(1 for c in all_connections if not self.movable_connection(c)),
            orchestrator_here=self.owns(instances.ORCHESTRATOR),
        )
        steps = [
            dict(id="agent", required=True, ready=agent.get("state") == "ready", state=agent.get("state", "unknown"),
                 agent=provider, label=agent.get("label", provider), sign_in=agent.get("sign_in", ""),
                 detail=agent.get("detail", "")),
            dict(id="accounts", required=True, ready=bool(connections), count=len(connections),
                 github_login=None if any(c["kind"] == "github" for c in connections) else self.gh_login()),
            dict(id="projects", required=False, ready=bool(projects), count=len(projects),
                 skipped="projects" in local.get("skipped", [])),
            dict(id="orchestrator", required=False, ready=hermes.get("state") == "ready",
                 state=hermes.get("state", "unknown"), sign_in=hermes.get("sign_in", "")),
            dict(id="server", required=False, ready=bool(peers), peers=peers, placement=placement),
            dict(id="delivery", required=False, ready=True, dry=settings.get("dry", True)),
        ]
        missing = [s["id"] for s in steps if s["required"] and not s["ready"]]
        return dict(
            steps=steps,
            missing=missing,
            dismissed=bool(missing) and set(missing) <= set(local.get("dismissed", [])),
            first_run=not connections and not projects and not self.db.rows("tasks"),
            vps=self.vps.state(),
        )

    def remember_server(self, host):
        """The SSH host of the last server set up, so its agent sign-in works after a restart."""
        with self.db.atomic():
            local = self.db.get("local", "setup") or {"id": "setup", "dismissed": [], "skipped": []}
            local["server_host"] = host
            self.db.put("local", local)

    def setup_action(self, op, d):
        if op == "setup_connect_github":
            # Reuses the GitHub CLI's existing login. Connecting only reads, like any connection.
            login = github_signin.active_login()
            self.connect_github_account(login, None)
            self.wake.set()
            return {"account": login}
        if op in {"setup_dismiss", "setup_skip"}:
            with self.db.atomic():
                local = self.db.get("local", "setup") or {"id": "setup", "dismissed": [], "skipped": []}
                if op == "setup_dismiss":
                    local["dismissed"] = self.setup_state()["missing"]
                else:
                    step = required(d, "step", 20)
                    if step != "projects":
                        raise ValueError("Only the projects step can be skipped.")
                    local["skipped"] = sorted(set(local.get("skipped", [])) | {step})
                self.db.put("local", local)
            return
        if op == "vps_setup":
            self.vps.start(required(d, "host", 255))
            return
        if op == "vps_password":
            self.vps.password(d.get("password"))
            return
        if op == "vps_cancel":
            self.vps.cancel()
            return
        if op == "vps_sign_in":
            host = (self.db.get("local", "setup") or {}).get("server_host")
            if not host:
                address = next((p.get("address") for p in self.instances.peers() if p.get("trusted")), "")
                host = self.vps.host_for(address) if address else None
                if host:
                    self.remember_server(host)
            return self.vps.sign_in(host)
        raise ValueError("Unknown action")

    def instance_action(self, op, d):
        sync = self.instances
        if op == "instance_code":
            return {"code": sync.create_code(), "expires_in": instances.CODE_TTL}
        if op == "instance_join":
            info = sync.join(required(d, "address", 300), required(d, "code", 80))
            self.db.log("Instance paired", f"{info['name']} ({info['platform']}). Confirm on {info['name']}.")
            return {"peer": info["name"]}
        if op == "instance_remove":
            sync.remove(required(d, "peer", 64))
            self.db.log("Instance removed", "Workspace key rotated. Reconnect each account to revoke old logins.")
            return
        if op == "instance_checkout":
            path = os.path.expanduser(required(d, "path", 1000))
            origin = worker.checkout_origin(path) if os.path.isdir(path) else ""
            if not origin:
                raise ValueError("Enter the path of a Git checkout that has an origin remote.")
            with self.db.atomic():
                local = self.db.get("local", "checkouts") or {"id": "checkouts", "paths": []}
                local["paths"] = list(dict.fromkeys(local["paths"] + [os.path.realpath(path)]))
                self.db.put("local", local)
            self.origin_cache.clear()
            return {"origin": origin}
        if op == "instance_rename":
            sync.rename(required(d, "name", 60))
            return
        if op == "instance_dismiss_reconnect":
            with self.db.atomic():
                c = self.db.get("connections", required(d, "connection", 200))
                if c:
                    c.pop("reconnect_to_revoke", None)
                    self.db.put("connections", c)
            return
        if op == "move":
            to = required(d, "to", 64)
            items = d.get("items")
            if items == "connections":
                items = ["connection:" + c["id"] for c in self.db.rows("connections") if self.movable_connection(c)]
            elif items == "orchestrator":
                items = [instances.ORCHESTRATOR]
            elif not isinstance(items, list) or not all(isinstance(i, str) for i in items):
                raise ValueError("Choose what to move.")
            info = next((p["capacity"] for p in self.fresh_peers() if p["id"] == to), None)
            for item in items:
                t = self.db.get("tasks", item[5:]) if item.startswith("task:") else None
                if not t or not t.get("repository"):
                    continue
                origin = self.required_origin(t)
                if to == self.instances.id and origin and not self.find_checkout(origin):
                    raise ValueError(f"Add a checkout of {origin} here first, in Settings → Instances.")
                if to != self.instances.id and info is not None and not self.can_take(t, info):
                    raise ValueError(f"That instance has no checkout of {origin or 'this repository'}.")
            results = {item: sync.request_move(item, to) for item in items}
            sync.wake.set()
            return {"requested": sum(1 for r in results.values() if r == "requested")}
        raise ValueError("Unknown action")

    def connect_github_account(self, login, previous):
        with self.dispatch_lock, self.db.atomic():
            if previous:
                saved = self.db.get("connections", previous["id"])
                if not saved or saved.get("revision") != previous.get("revision"):
                    raise ValueError("Connection changed during sign-in. Start again.")
                if saved.get("identity", "").casefold() != login.casefold():
                    raise ValueError("Sign in to the original GitHub account.")
            ident = digest("github.com account", login.casefold())
            account = dict(
                id=ident,
                label="@" + login,
                identity=login,
                auth_method="gh_account",
                kind="github",
                config={},
                status="Discovering repositories",
                next=0,
                revision=uid(),
            )
            self.db.put("connections", account)
            self.db.log("GitHub account connected", account["label"], connection=ident)

    def release_shared_credential(self, conn):
        key = conn["credential_key"]
        if not any(
            c["id"] != conn["id"] and c.get("credential_key") == key for c in self.db.rows("connections")
        ):
            connectors.delete_secret(key)

    def connect(self, d, verified=None):
        kind = required(d, "kind", 20)
        label = required(d, "label", 180)
        config = connectors.validate(kind, d.get("config", {}))
        with self.dispatch_lock, self.db.atomic():
            previous = self.db.get("connections", d.get("id", ""))
            if previous and (
                previous.get("slack_parent") or previous.get("auth_method") == "slack_workspace"
            ):
                raise ValueError("Manage channels through the Slack workspace.")
            if previous and (previous.get("github_parent") or previous.get("auth_method") == "gh_account"):
                raise ValueError("Use GitHub CLI sign-in to reconnect this account.")
            if d.get("id") and not previous:
                raise ValueError("This connection was removed.")
            if previous and (previous["kind"] != kind or previous["config"] != config):
                raise ValueError("Create a separate connection for a different source.")
            c = previous or dict(id=uid(), kind=kind, config=config)
            secret = d.get("secret", "")
            shared = (verified or {}).get("credential_key")
            profile = (verified or {}).get("workspace_profile")
            if not previous and not secret and not shared and not profile:
                raise ValueError("A credential is required.")
            if shared or profile:
                c.update(verified)
            elif secret:
                if not verified and (
                    not isinstance(secret, str) or secret.startswith(connectors.OAUTH_PREFIX)
                ):
                    raise ValueError("Enter a manual credential or use browser sign-in.")
                connectors.store_secret(c["id"], secret)
                if c.get("credential_key"):
                    self.release_shared_credential(c)
                    del c["credential_key"]
                old_profile = c.pop("workspace_profile", None)
                if old_profile and not verified:
                    workspace_bridge.forget(self.db.root, old_profile)
                if verified:
                    c.update(verified)
                else:
                    c.pop("auth_method", None)
                    c.pop("identity", None)
                    c.pop("google_services", None)
            c.update(label=label, status="Connecting", next=0, revision=uid())
            self.db.put("connections", c)
            self.db.log("Connection configured", label, connection=c["id"])
