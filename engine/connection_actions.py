"""What the user can do to connected accounts and GitHub items from the dashboard."""

import connectors
import github_signin
import selfcheck
import workspace_bridge
from store import uid

from .common import digest, unpromoted


class ConnectionActions:
    def connect_app_repository(self, d):
        login = github_signin.active_login()
        account = digest("github.com account", login.casefold())
        repo = selfcheck.REPOSITORY
        source = dict(id=digest(account, repo.casefold()), kind="github", label=repo,
                      config={"repository": repo}, identity=login, auth_method="gh_repository",
                      status="Connected", next=0, revision=uid())
        info = connectors.github_request(source, "GET", "")
        if info.get("full_name", "").casefold() != repo.casefold():
            raise ValueError("Could not verify the app repository.")
        with self.dispatch_lock, self.db.atomic():
            if not any(c["kind"] == "github" and not c.get("unavailable")
                       and c["config"].get("repository", "").casefold() == repo.casefold()
                       for c in self.db.rows("connections")):
                self.db.put("connections", source)
                self.db.log("Repository connected", repo, connection=source["id"])
        self.wake.set()

    def github_cli_account(self, key):
        account = self.db.get("connections", key)
        if not account or account.get("auth_method") != "gh_account":
            raise ValueError("Connect the GitHub CLI account first.")
        return account

    def browse_github(self, d):
        account = self.github_cli_account(d.get("id", ""))
        return connectors.github_open_work(account, d.get("view"), d.get("page", 1))

    def review_github_item(self, d):
        """Inspect the issue or pull request the user picked from the account's open work."""
        source = self.inventory_repository(self.github_cli_account(d.get("id", "")), str(d.get("repo", "")))
        raw = connectors.github_selected_issue(source, d.get("number"))
        event_id = digest(source["id"], raw["key"])
        with self.db.atomic():
            current = self.db.get("connections", source["id"])
            if not current or current.get("unavailable") or current.get("revision") != source.get("revision"):
                raise ValueError("The source changed. Refresh the account first.")
            self.ingest(source, raw)
            self.request_inspection(event_id)
            self.wake.set()
        return {"event": event_id}

    def inventory_repository(self, account, repository):
        source = next((c for c in self.db.rows("connections")
                       if c.get("github_parent") == account["id"] and not c.get("unavailable")
                       and c["config"]["repository"].casefold() == repository.casefold()), None)
        if not source:
            raise ValueError("This repository is outside the connected inventory. Sync the account first.")
        if self.scope.connection(source):
            raise ValueError("This repository is ignored.")
        return source

    def request_inspection(self, event_id):
        """Queue the event for discovery again, unless its ticket has already left the backlog."""
        event = self.db.get("events", event_id)
        if not event or self.scope.matches(event):
            raise ValueError("This item belongs to an ignored scope.")
        ticket = self.db.get("tasks", event_id)
        if ticket and ticket["status"] == "skipped" and unpromoted(ticket):
            ticket.update(status="backlog", declined=False, reason="You asked for another look")
            self.save(ticket, ticket["reason"])
        if not ticket or unpromoted(ticket):
            event.update(state="new", user_requested=True, generation=event["generation"] + 1)
            self.db.put("events", event)

    def sync_everything(self, d):
        for c in self.db.rows("connections"):
            c["next"] = 0
            self.db.put("connections", c)
        for e in self.db.rows("events"):
            if e["state"] == "ignored":
                e["next"] = 0
                self.db.put("events", e)

    def disconnect(self, d):
        key = d.get("id", "")
        saved = self.db.get("connections", key)
        if not saved:
            raise ValueError("Connection has already been removed.")
        self.forget_login(saved)
        self.db.delete("connections", key)
        self.db.log("Disconnected", saved["label"], connection=key)
        self.close_uninspected_tickets()

    def forget_login(self, saved):
        """Remove what the app stored to use this connection, and the sources that depend on it."""
        method = saved.get("auth_method")
        if saved.get("workspace_profile"):
            workspace_bridge.forget(self.db.root, saved["workspace_profile"])
        elif method == "slack_workspace":
            self.forget_slack_workspace(saved)
        elif saved.get("slack_parent"):
            raise ValueError("Manage channels through their Slack workspace.")
        elif method == "gh_account":
            self.forget_github_repositories(saved)
        elif saved.get("github_parent"):
            raise ValueError("Manage this repository through its GitHub account.")
        elif saved.get("credential_key"):
            self.release_shared_credential(saved)
        elif method != "gh_repository":
            connectors.delete_secret(saved["id"])

    def forget_slack_workspace(self, workspace):
        keys = {workspace["credential_key"]}
        for child in self.db.rows("connections"):
            if child.get("slack_parent") == workspace["id"] or (
                child.get("auth_method") == "slack" and child.get("identity") == workspace["identity"]
            ):
                keys.add(child.get("credential_key", child["id"]))
                self.db.delete("connections", child["id"])
        for cred in keys:
            connectors.delete_secret(cred)

    def forget_github_repositories(self, account):
        for child in self.db.rows("connections"):
            if child.get("github_parent") == account["id"]:
                if child.get("auth_method") == "github_cli":
                    connectors.delete_secret(child["id"])
                self.db.delete("connections", child["id"])

    def close_uninspected_tickets(self):
        """Backlog tickets whose account is gone can no longer be inspected."""
        for t in self.db.rows("tasks"):
            e = self.db.get("events", t.get("event", "")) if t["status"] == "backlog" else None
            if e and not self.db.get("connections", e["connection"]):
                t.update(status="closed", reason="Its account was disconnected before inspection.")
                self.save(t, t["reason"])

    # Operation -> handler(engine, request), run inside the transaction Actions.action opens.
    CONNECTION_CHANGES = {
        "sync": sync_everything,
        "disconnect": disconnect,
    }
