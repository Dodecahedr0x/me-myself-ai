"""Checkouts and GitHub logins shared between instances: clones, and the packages of handed-over tasks."""

import re

import connectors
import github_signin
import worker

from .common import GITHUB_CLI_LOGIN, SyncedSecrets


class Checkouts:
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
        """A synced GitHub login for github.com/owner/repo, if there is one."""
        if not origin or not origin.startswith("github.com/"):
            return None
        account = self.github_account_for(origin.split("/", 1)[1].casefold())
        if not account:
            return None
        try:
            return connectors._secret(GITHUB_CLI_LOGIN + account["identity"].casefold()) or None
        except Exception:
            return None

    def github_account_for(self, slug):
        """The account that connected a repository, else the only connected account."""
        connections = self.db.rows("connections")
        accounts = {c["id"]: c for c in connections if c.get("auth_method") == "gh_account" and c.get("identity")}
        for c in connections:
            if (c.get("kind") == "github" and c.get("config", {}).get("repository", "").casefold() == slug
                    and c.get("github_parent") in accounts):
                return accounts[c["github_parent"]]
        return next(iter(accounts.values())) if len(accounts) == 1 else None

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
