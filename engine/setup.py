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
        peers = self.paired_peers()
        placement = self.connection_placement()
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

    def paired_peers(self):
        """Each trusted instance, what it can run and how much of the work it owns."""
        # Who owns what, so the guide can say what runs where.
        owned = {}
        for record in self.db.rows("owners"):
            owned.setdefault(record["owner"], []).append(record["id"])
        return [self.peer_summary(p, owned.get(p["id"], [])) for p in self.instances.peers() if p.get("trusted")]

    def peer_summary(self, p, owned):
        capacity = (p.get("info") or {}).get("capacity") or {}
        return dict(
            name=p["name"], platform=p.get("platform", ""), address=p.get("address", ""),
            state=p.get("state", ""), error=p.get("error", ""), last_seen=p.get("last_seen"),
            online=bool(p.get("last_seen")) and self.now() - p["last_seen"] <= instances.FRESH_SECONDS,
            agent_ready=bool(capacity.get("task_ready")), hermes_ready=bool(capacity.get("hermes_ready")),
            slots=capacity.get("slots", 0), free=capacity.get("free", 0),
            connections=sum(1 for i in owned if i.startswith("connection:")),
            tasks=sum(1 for i in owned if i.startswith("task:")),
            orchestrator=instances.ORCHESTRATOR in owned)

    def connection_placement(self):
        connections = self.db.rows("connections")
        return dict(
            here=sum(1 for c in connections if self.owns("connection:" + c["id"])),
            total=len(connections),
            # GitHub CLI and browser-profile logins live on this machine and don't sync.
            local_only=sum(1 for c in connections if not self.movable_connection(c)),
            orchestrator_here=self.owns(instances.ORCHESTRATOR),
        )

    def local_setup(self):
        return self.db.get("local", "setup") or {"id": "setup", "dismissed": [], "skipped": []}

    def remember_server(self, host):
        """The SSH host of the last server set up, so its agent sign-in works after a restart."""
        with self.db.atomic():
            local = self.local_setup()
            local["server_host"] = host
            self.db.put("local", local)

    def setup_action(self, op, d):
        if op not in self.SETUP_OPS:
            raise ValueError("Unknown action")
        return self.SETUP_OPS[op](self, d)

    def setup_connect_github(self, d):
        # Reuses the GitHub CLI's existing login. Connecting only reads, like any connection.
        login = github_signin.active_login()
        self.connect_github_account(login, None)
        self.wake.set()
        return {"account": login}

    def dismiss_setup(self, d):
        with self.db.atomic():
            local = self.local_setup()
            local["dismissed"] = self.setup_state()["missing"]
            self.db.put("local", local)

    def skip_setup_step(self, d):
        with self.db.atomic():
            local = self.local_setup()
            step = required(d, "step", 20)
            if step != "projects":
                raise ValueError("Only the projects step can be skipped.")
            local["skipped"] = sorted(set(local.get("skipped", [])) | {step})
            self.db.put("local", local)

    def start_server_setup(self, d):
        self.vps.start(required(d, "host", 255))

    def send_server_password(self, d):
        self.vps.password(d.get("password"))

    def cancel_server_setup(self, d):
        self.vps.cancel()

    def sign_in_on_server(self, d):
        host = (self.db.get("local", "setup") or {}).get("server_host")
        if not host:
            address = next((p.get("address") for p in self.instances.peers() if p.get("trusted")), "")
            host = self.vps.host_for(address) if address else None
            if host:
                self.remember_server(host)
        return self.vps.sign_in(host)

    # Operation -> handler(engine, request).
    SETUP_OPS = {
        "setup_connect_github": setup_connect_github,
        "setup_dismiss": dismiss_setup,
        "setup_skip": skip_setup_step,
        "vps_setup": start_server_setup,
        "vps_password": send_server_password,
        "vps_cancel": cancel_server_setup,
        "vps_sign_in": sign_in_on_server,
    }

    def instance_action(self, op, d):
        if op not in self.INSTANCE_OPS:
            raise ValueError("Unknown action")
        return self.INSTANCE_OPS[op](self, d)

    def create_pairing_code(self, d):
        return {"code": self.instances.create_code(), "expires_in": instances.CODE_TTL}

    def join_instance(self, d):
        info = self.instances.join(required(d, "address", 300), required(d, "code", 80))
        self.db.log("Instance paired", f"{info['name']} ({info['platform']}). Confirm on {info['name']}.")
        return {"peer": info["name"]}

    def remove_instance(self, d):
        self.instances.remove(required(d, "peer", 64))
        self.db.log("Instance removed", "Workspace key rotated. Reconnect each account to revoke old logins.")

    def register_checkout(self, d):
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

    def rename_instance(self, d):
        self.instances.rename(required(d, "name", 60))

    def dismiss_reconnect(self, d):
        with self.db.atomic():
            c = self.db.get("connections", required(d, "connection", 200))
            if c:
                c.pop("reconnect_to_revoke", None)
                self.db.put("connections", c)

    def move_items(self, d):
        to = required(d, "to", 64)
        items = self.items_to_move(d.get("items"))
        info = next((p["capacity"] for p in self.fresh_peers() if p["id"] == to), None)
        for item in items:
            t = self.db.get("tasks", item[5:]) if item.startswith("task:") else None
            if t and t.get("repository"):
                self.require_checkout_on(to, info, t)
        results = {item: self.instances.request_move(item, to) for item in items}
        self.instances.wake.set()
        return {"requested": sum(1 for r in results.values() if r == "requested")}

    def items_to_move(self, items):
        """The item ids the user chose. The page can also name every connection or the orchestrator."""
        if items == "connections":
            return ["connection:" + c["id"] for c in self.db.rows("connections") if self.movable_connection(c)]
        if items == "orchestrator":
            return [instances.ORCHESTRATOR]
        if not isinstance(items, list) or not all(isinstance(i, str) for i in items):
            raise ValueError("Choose what to move.")
        return items

    def require_checkout_on(self, to, info, t):
        """A coding task only moves to an instance that has its repository. info is a peer's capacity, if known."""
        origin = self.required_origin(t)
        if to == self.instances.id:
            if origin and not self.find_checkout(origin):
                raise ValueError(f"Add a checkout of {origin} here first, in Settings → Instances.")
        elif info is not None and not self.can_take(t, info):
            raise ValueError(f"That instance has no checkout of {origin or 'this repository'}.")

    # Operation -> handler(engine, request).
    INSTANCE_OPS = {
        "instance_code": create_pairing_code,
        "instance_join": join_instance,
        "instance_remove": remove_instance,
        "instance_checkout": register_checkout,
        "instance_rename": rename_instance,
        "instance_dismiss_reconnect": dismiss_reconnect,
        "move": move_items,
    }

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
            self.require_connectable(d, previous, kind, config)
            c = previous or dict(id=uid(), kind=kind, config=config)
            secret = d.get("secret", "")
            signed_in = verified and (verified.get("credential_key") or verified.get("workspace_profile"))
            if not previous and not secret and not signed_in:
                raise ValueError("A credential is required.")
            if signed_in:
                c.update(verified)
            elif secret:
                self.replace_credential(c, secret, verified)
            c.update(label=label, status="Connecting", next=0, revision=uid())
            self.db.put("connections", c)
            self.db.log("Connection configured", label, connection=c["id"])

    @staticmethod
    def require_connectable(d, previous, kind, config):
        """Reconnecting keeps the same source, and only where the connection itself holds the login."""
        if not previous:
            if d.get("id"):
                raise ValueError("This connection was removed.")
            return
        if previous.get("slack_parent") or previous.get("auth_method") == "slack_workspace":
            raise ValueError("Manage channels through the Slack workspace.")
        if previous.get("github_parent") or previous.get("auth_method") == "gh_account":
            raise ValueError("Use GitHub CLI sign-in to reconnect this account.")
        if previous["kind"] != kind or previous["config"] != config:
            raise ValueError("Create a separate connection for a different source.")

    def replace_credential(self, c, secret, verified):
        """Store a new secret for the connection and drop the login it used before."""
        if not verified and (not isinstance(secret, str) or secret.startswith(connectors.OAUTH_PREFIX)):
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
            for field in ("auth_method", "identity", "google_services"):
                c.pop(field, None)
