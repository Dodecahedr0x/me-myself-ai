"""The evidence a task agent receives: related work, linked GitHub activity, documents and checkout state."""

import json
import re

import bugflow
import connectors
import google_workspace
import workspace_bridge


class Evidence:
    def task_context(self, run):
        """Everything the task agent is told about the task."""
        t, e, parent = run.t, run.e, run.parent
        self.find_related_work(run)
        platform = self.instances.me()["platform"]
        context = dict(
            task=t,
            event=e["raw"] if e else {},
            files=run.files,
            omitted_files=run.omissions,
            available_paths=run.available,
            google_calendars=list(self.calendars()),
            now=self.now(),
            platform={"darwin": "macos"}.get(platform, platform),
            thread=self.thread_context(e) if e else [],
            children=[
                dict(title=x["title"], result=x["result"][:3000], status=x["status"])
                for x in run.children
            ],
        )
        if t.get("verification_unavailable"):
            context["verification_unavailable"] = (
                f"No {self.PLATFORM_NAMES.get(t['verification_unavailable'], t['verification_unavailable'])} "
                "instance is reachable to run the checks that need one.")
        if parent:
            context["parent_task"] = dict(id=parent["id"], title=parent["title"], body=parent["body"][:12000],
                                          answers=run.related["parent_answers"], result=run.related["parent_result"])
            context["completed_siblings"] = run.related["siblings"]
        if not run.location and not e:
            self.add_registered_checkout(t, context)
        if e:
            self.add_document_excerpt(e, run.conn, context)
            self.add_linked_activity(t, e, context)
        fixes = self.issue_fixes(t, e, context)
        if fixes:
            context["issue_fixes"] = fixes
        if t.get("base_moved"):
            context["base_moved"] = self.base_moved_note(t["base_moved"])
        return context

    def find_related_work(self, run):
        """Note on the run the task's own steps and what they, its original task and its siblings found."""
        t, parent = run.t, run.parent
        family = [row for row in self.db.rows("tasks") if row["project"] == t["project"]]
        run.children = [row for row in family if row.get("parent") == t["id"]]
        siblings = [row for row in family if row.get("parent") == parent["id"]] if parent else []
        run.related = self.related_evidence(t, parent, run.children, siblings)

    def add_registered_checkout(self, t, context):
        if t["project"] == self.global_project:
            return
        candidate = self.match_repository(t, None, self.repository_candidates(t, None))
        if candidate:
            context["registered_checkout"] = dict(path=candidate, github_repository=bugflow.checkout_repository(candidate))

    def add_document_excerpt(self, e, conn, context):
        document = e["raw"].get("context", {})
        if document.get("google_service") != "Drive" or "Drive" not in conn.get("google_services", []):
            return
        if conn.get("workspace_profile"):
            context["document_excerpt"] = workspace_bridge.excerpt(self.db.root, conn, document)
        else:
            token = connectors._transport_secret(conn, connectors.validate("email", conn["config"]))
            context["document_excerpt"] = google_workspace.document_excerpt(document, token)

    @staticmethod
    def base_moved_note(moved):
        return dict(
            moved,
            instruction="The default branch moved on after this fix was prepared, so the app moved the task's "
            "edits onto its new head. " + (
                "These files hold Git conflict markers where your earlier edit overlaps newer commits: "
                + ", ".join(moved["conflicts"]) + ". Return each one's full resolved content without markers. "
                if moved["conflicts"] else "")
            + "Re-run the relevant checks on the new base before finishing.")

    def github_sources(self):
        """Each connected GitHub repository the app may read, with its owner/name."""
        for source in self.db.rows("connections"):
            if (source["kind"] == "github" and source["config"].get("repository")
                    and not source.get("unavailable") and not self.scope.connection(source)):
                yield source, source["config"]["repository"]

    def evidence_unavailable(self, t, context, title, label, exc):
        """A failed lookup is stated to the agent, so it is never read as "nothing found"."""
        self.db.log(title, str(exc), t["project"], t["id"])
        context.setdefault("missing_context", []).append(f"{label}: {exc}")

    def add_linked_activity(self, t, e, context):
        # Include only activity from the same project referenced by this thread.
        body = e["raw"]["body"]
        context["linked_activity"] = [
            x["raw"]
            for x in self.db.rows("events")
            if x["project"] == t["project"]
            and not self.scope.matches(x)
            and x["id"] != e["id"]
            and x["raw"].get("url")
            and x["raw"]["url"] in body
        ][:12]
        for source, repo in self.github_sources():
            pattern = (
                r"https://github\.com/" + re.escape(repo) + r"/(issues|pull)/([1-9]\d*)(?=[/?#>\s|),.]|$)"
            )
            for kind, number in list(dict.fromkeys(re.findall(pattern, body, re.IGNORECASE)))[:4]:
                try:
                    linked = self.linked_github_item(source, kind, number)
                    context["linked_activity"].append(linked)
                    self.db.log("Linked activity read", json.dumps(linked, ensure_ascii=False), t["project"], t["id"])
                except Exception as exc:
                    self.evidence_unavailable(t, context, "Linked activity unavailable", f"{repo}#{number}", exc)

    @staticmethod
    def linked_github_item(source, kind, number):
        """A linked issue or pull request with its latest comments."""
        endpoint = ("issues/" if kind.lower() == "issues" else "pulls/") + number
        item = connectors.github_request(source, "GET", endpoint)
        linked = {
            k: item.get(k)
            for k in ("title", "state", "body", "html_url", "updated_at", "mergeable")
        }
        count = item.get("comments", 0)
        if count:
            comments = connectors.github_request(
                source,
                "GET",
                f"issues/{number}/comments",
                {"per_page": 3, "page": (count + 2) // 3},
            )
            linked["recent_comments"] = [c.get("body", "")[:2500] for c in comments]
        return linked

    def issue_fixes(self, t, e, context):
        """For each GitHub issue the task names, the pull requests GitHub links to it and the app's own
        tasks for it on every instance. Failed lookups go to missing_context."""
        text = " ".join((t["title"], t["body"], e["raw"].get("body", "") if e else "", e["raw"].get("url", "") if e else ""))
        found = []
        for source, repo in self.github_sources():
            for number in self.named_issues(source, repo, text, e):
                url = f"https://github.com/{repo}/issues/{number}".casefold()
                entry = dict(issue=f"{repo}#{number}", app_tasks=self.app_tasks_for_issue(t, repo, number, url))
                try:
                    issue = next((x for x in context.get("linked_activity", [])
                                  if str(x.get("html_url", "")).casefold().rstrip("/") == url), None)
                    entry["state"] = (issue or connectors.github_request(source, "GET", f"issues/{number}")).get("state")
                    entry["pull_requests"] = self.pull_requests_for_issue(source, number)
                except Exception as exc:
                    self.evidence_unavailable(t, context, "Issue fixes unavailable", f"{repo}#{number} pull requests", exc)
                found.append(entry)
        return found

    @staticmethod
    def named_issues(source, repo, text, e):
        """At most four issue numbers of this repository: the source event's own, then those in the text."""
        numbers = [int(n) for n in re.findall(
            r"(?:https://github\.com/" + re.escape(repo) + r"/issues/|(?<![\w/])" + re.escape(repo) + r"#)([1-9]\d*)\b",
            text, re.I)]
        own = bugflow.issue_number(e, source) if e and e["connection"] == source["id"] else None
        if own:
            numbers.insert(0, own)
        return list(dict.fromkeys(numbers))[:4]

    def app_tasks_for_issue(self, t, repo, number, url):
        """The app's other tasks for an issue, linked by their milestones or their source event."""
        tasks = []
        for other in self.db.rows("tasks"):
            if other["id"] == t["id"]:
                continue
            m = other.get("milestones") or {}
            source_event = self.db.get("events", other.get("event", "")) if other.get("event") else None
            linked = (m.get("issue") == number and m.get("repository", repo).casefold() == repo.casefold()) or (
                source_event and source_event["raw"].get("url", "").casefold().rstrip("/") == url)
            if linked:
                tasks.append(dict(
                    title=other["title"], status=other["status"],
                    instance=self.instances.owner_name("task:" + other["id"]),
                    branch=m.get("branch", ""), pull_request=m.get("url", ""),
                    unpublished_changes=[c["path"] for c in other.get("changes", [])][:20] if not m.get("branch") else [],
                    result=other.get("result", "")[:1500]))
        return tasks

    @staticmethod
    def pull_requests_for_issue(source, number):
        """The pull requests GitHub's timeline cross-references from an issue."""
        timeline = connectors.github_request(source, "GET", f"issues/{number}/timeline", {"per_page": 100})
        pulls = {}
        for item in timeline if isinstance(timeline, list) else []:
            ref = (item.get("source") or {}).get("issue") or {}
            if item.get("event") == "cross-referenced" and ref.get("pull_request"):
                pulls[ref.get("html_url")] = dict(
                    title=ref.get("title"), url=ref.get("html_url"), state=ref.get("state"),
                    merged=bool(ref["pull_request"].get("merged_at")))
        return list(pulls.values())[:10]
