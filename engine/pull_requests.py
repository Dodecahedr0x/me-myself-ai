"""The user's GitHub issues and pull requests: inventory, open tasks and merges."""

import re

import connectors
import mergeflow
from store import uid

from .common import BUSY, TERMINAL, digest, own_open_pull_request, unpromoted


class PullRequests:
    # The reason an earlier build gave when it closed tasks on the user's own open pull requests.
    # Such tasks come back while the pull request is open. See "Your own pull requests" in task-workflow.md.
    LEGACY_OWN_PULL_REASON = ("Your own pull request needs no task. Its approval was opening it; the app proposes "
                              "the merge once GitHub reports it ready.")

    def sync_github_inventory(self, account):
        with self.event_locks[int(account["id"][:4], 16) % len(self.event_locks)]:
            repos = connectors.github_repositories(account)
            with self.db.atomic():
                current = self.db.get("connections", account["id"])
                if not current or current["revision"] != account["revision"]:
                    return
                known = self.known_repositories(account)
                for repo in repos:
                    self.link_repository(account, repo, known.pop(repo.casefold(), None), max(60, 5 * len(repos)))
                for child in known.values():
                    if child.get("github_parent") and not child.get("unavailable"):
                        child.update(unavailable=True, status="Repository access removed", revision=uid())
                        self.db.put("connections", child)
                self.db.log("Repository sync", f"{len(repos)} repositories", connection=account["id"])
                current.update(status="Connected", next=self.now() + 900)
                self.db.put("connections", current)
            self.backfill_open_issues(account)
            self.propose_merges(account)
            self.wake.set()

    def known_repositories(self, account):
        """This login's repository connections by owner/name. The account's own replace ones recorded separately."""
        sources = self.db.rows("connections")
        known = {
            c["config"]["repository"].casefold(): c
            for c in sources
            if c.get("auth_method") in {"github_cli", "gh_repository"}
            and c.get("identity", "").casefold() == account["identity"].casefold()
        }
        known.update(
            {
                c["config"]["repository"].casefold(): c
                for c in sources
                if c.get("github_parent") == account["id"]
            }
        )
        return known

    def link_repository(self, account, repo, child, interval):
        """Save a repository's connection under its account, new or found again."""
        if child is None:
            child = dict(
                id=digest(account["id"], repo.casefold()),
                label=repo,
                kind="github",
                config={"repository": repo},
                status="Connecting",
                next=0,
                revision=uid(),
            )
        if child.pop("unavailable", False) or not child.get("github_parent"):
            child.update(next=0, revision=uid())
        child.update(
            github_parent=account["id"],
            identity=account["identity"],
            interval=interval,
        )
        self.db.put("connections", child)

    def available_repositories(self, account):
        """The account's readable repository connections by owner/name."""
        return {
            c["config"]["repository"].casefold(): c
            for c in self.db.rows("connections")
            if c.get("github_parent") == account["id"] and not c.get("unavailable")
        }

    def backfill_open_issues(self, account):
        """Record open issues the account wrote or is assigned to that polling never saw.

        Polling reads only recent activity, so an issue untouched since before its repository
        was connected would otherwise never surface. See docs/specs/connectors.md."""
        try:
            issues = connectors.github_own_open_issues(account)
        except Exception as exc:
            self.db.log("Open issues unavailable", str(exc), connection=account["id"])
            return
        sources = self.available_repositories(account)
        added = 0
        for raw in issues:
            source = sources.get(raw["context"]["repository"].casefold())
            if source and not self.db.get("events", digest(source["id"], raw["key"])):
                self.ingest(source, raw)
                added += 1
        if added:
            self.db.log("Open issues recorded", f"{added} open issues", connection=account["id"])
        self.keep_own_pull_requests_open({c["id"] for c in sources.values()})

    def open_task_for(self, destination):
        return destination in self.open_destinations(self.db.rows("tasks"))

    @staticmethod
    def open_destinations(tasks):
        """Destinations of open tasks, with a pull request's web address also read as repo#number."""
        found = set()
        for t in tasks:
            if t["status"] in TERMINAL or unpromoted(t) or not t.get("destination"):
                continue
            found.add(t["destination"])
            match = re.fullmatch(r"https://github\.com/([^/]+/[^/]+)/pull/(\d+)", t["destination"])
            if match:
                found.add(f"{match[1]}#{match[2]}")
        return found

    def keep_own_pull_requests_open(self, connections):
        """Every own open pull request keeps an open task. See task-workflow.md (US-45)."""
        latest, own = self.own_pull_requests(connections)
        if not own:
            return
        covered = self.open_destinations(self.db.rows("tasks"))
        for d, e in own.items():
            if (latest[d].get("context") or {}).get("state") != "open" or d in covered or self.scope.matches(e):
                continue
            with self.db.atomic():
                self.reopen_pull_request_task(d, e)

    def own_pull_requests(self, connections):
        """By destination: the latest activity of every pull request, and the event of each one the user wrote."""
        latest, own = {}, {}
        for e in self.db.rows("events"):
            raw = e.get("raw") or {}
            if "is_pull_request" not in (raw.get("context") or {}) or not raw.get("destination"):
                continue
            d = raw["destination"]
            if d not in latest or raw["timestamp"] >= latest[d]["timestamp"]:
                latest[d] = raw
            if e.get("connection") in connections and own_open_pull_request(raw, check_state=False):
                own[d] = e
        return latest, own

    def reopen_pull_request_task(self, destination, e):
        """Bring back the finished task of an open pull request, or let discovery read its event again."""
        t = self.db.get("tasks", e["id"])
        if t is None:
            current = self.db.get("events", e["id"])
            if current and current["state"] in {"handled", "ignored"}:
                current.update(state="new", next=0)
                self.db.put("events", current)
            return
        legacy = t["status"] == "closed" and t.get("reason") == self.LEGACY_OWN_PULL_REASON
        if (t["status"] not in {"done", "skipped"} and not legacy) or not self.owns("task:" + t["id"]):
            return  # closed or dismissed by the user stays that way
        number = (e["raw"].get("context") or {}).get("number")
        t.update(
            status="question",
            question=f"Pull request #{number} is still open on GitHub. Merge or close it there, or tell me what is left to do.",
            question_context=t.get("result") or t.get("reason") or "",
            answer_choices=[],
            decision_kind=t.get("kind") or "pull_request",
            decision_id="",
            draft="",
            reason="Your pull request is still open on GitHub",
        )
        self.save(t, f"{destination} is still open on GitHub, so its task came back")

    def propose_merges(self, account):
        """Propose merging open pull requests the account can merge now, and keep pending
        proposals current. See docs/specs/merge-ready-pull-requests.md."""
        try:
            hits = connectors.github_merge_candidates(account)
        except Exception as exc:
            self.db.log("Pull requests unavailable", str(exc), connection=account["id"])
            return
        sources = self.available_repositories(account)
        targets = {}
        for hit in hits:
            source = sources.get(hit["repo"].casefold())
            if source and not self.scope.connection(source):
                targets[digest("merge", source["id"], hit["number"])] = (source, hit["number"])
        targets.update(self.pending_merges(account, targets))
        for key, (source, number) in targets.items():
            self.refresh_merge(key, source, number, account["identity"])

    def pending_merges(self, account, listed):
        """The repository and number of each pending merge proposal GitHub no longer lists, by task."""
        pending = {}
        for t in self.db.rows("tasks"):
            if (t.get("special") == "merge" and t["id"] not in listed
                    and t["status"] in {"review", "failed", "queued", "scheduled"}):
                source = self.db.get("connections", t.get("github", ""))
                if source and source.get("github_parent") == account["id"] and not source.get("unavailable"):
                    pending[t["id"]] = (source, t["payload"]["number"])
        return pending

    def refresh_merge(self, key, source, number, login):
        before = self.db.get("tasks", key)
        if before and (before["status"] in {"dismissed", "done", "working"} | BUSY
                       or (before["status"] == "closed" and not before.get("merge_retired"))):
            return
        try:
            verdict, detail = mergeflow.proposal(source, number, login, connectors.github_request)
        except Exception as exc:
            self.db.log("Pull request unavailable", f"{source['config']['repository']}#{number}: {exc}",
                        connection=source["id"])
            return
        if verdict == "wait":
            return
        with self.dispatch_lock, self.db.atomic():
            t = self.db.get("tasks", key)
            if (t or {}).get("version") != (before or {}).get("version"):
                return
            if verdict == "retire":
                self.retire_merge(t, detail)
                return
            if not self.save_merge_proposal(t, key, source, number, detail):
                return
        self.wake.set()

    def retire_merge(self, t, reason):
        if t and t["status"] != "closed":
            t.update(status="closed", draft="", question="", reason=reason, merge_retired=True)
            self.save(t, reason)

    def save_merge_proposal(self, t, key, source, number, detail):
        """Create or renew the merge task. False when its proposal is already current."""
        if t is None:
            repo = source["config"]["repository"]
            project = self.db.get("projects", repo.casefold())
            self.new_task(
                f"Merge {repo}#{number}: {detail['payload']['title']}",
                project["name"] if project else self.global_project,
                id=key, special="merge", source="github", github=source["id"], github_repository=repo,
                **detail,
            )
            return True
        if t["status"] == "review" and t.get("payload") == detail["payload"] and t["draft"] == detail["draft"]:
            return False
        t.pop("merge_retired", None)
        t.update(detail, question="", result="")
        self.save(t, detail["draft"])
        return True

    def prepare_merge(self, t):
        """Check a queued merge task again, for example after a retry. No agent runs."""
        conn = self.db.get("connections", t.get("github", ""))
        if not conn or conn.get("unavailable"):
            raise ValueError("Reconnect the GitHub repository before merging.")
        verdict, detail = mergeflow.proposal(conn, t["payload"]["number"], t["account"], connectors.github_request)
        if verdict == "wait":
            return dict(status="scheduled", due=self.now() + 60, reason=detail)
        if verdict == "retire":
            return dict(status="closed", draft="", reason=detail, merge_retired=True)
        return detail
