"""Preparing a task: gathering its evidence, running its agent and storing the proposal."""

import json
import re

import bugflow
import connectors
import google_workspace
import worker
import workspace_bridge

from .common import digest, required


class Preparation:
    def issue_fixes(self, t, e, context):
        """For each GitHub issue the task names, the pull requests GitHub links to it and the app's own
        tasks for it on every instance. Failed lookups go to missing_context."""
        text = " ".join((t["title"], t["body"], e["raw"].get("body", "") if e else "", e["raw"].get("url", "") if e else ""))
        found = []
        for source in self.db.rows("connections"):
            if (source["kind"] != "github" or not source["config"].get("repository")
                    or source.get("unavailable") or self.scope.connection(source)):
                continue
            repo = source["config"]["repository"]
            numbers = [int(n) for n in re.findall(
                r"(?:https://github\.com/" + re.escape(repo) + r"/issues/|(?<![\w/])" + re.escape(repo) + r"#)([1-9]\d*)\b",
                text, re.I)]
            own = bugflow.issue_number(e, source) if e and e["connection"] == source["id"] else None
            if own:
                numbers.insert(0, own)
            for number in list(dict.fromkeys(numbers))[:4]:
                url = f"https://github.com/{repo}/issues/{number}".casefold()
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
                entry = dict(issue=f"{repo}#{number}", app_tasks=tasks)
                try:
                    issue = next((x for x in context.get("linked_activity", [])
                                  if str(x.get("html_url", "")).casefold().rstrip("/") == url), None)
                    entry["state"] = (issue or connectors.github_request(source, "GET", f"issues/{number}")).get("state")
                    timeline = connectors.github_request(source, "GET", f"issues/{number}/timeline", {"per_page": 100})
                    pulls = {}
                    for item in timeline if isinstance(timeline, list) else []:
                        ref = (item.get("source") or {}).get("issue") or {}
                        if item.get("event") == "cross-referenced" and ref.get("pull_request"):
                            pulls[ref.get("html_url")] = dict(
                                title=ref.get("title"), url=ref.get("html_url"), state=ref.get("state"),
                                merged=bool(ref["pull_request"].get("merged_at")))
                    entry["pull_requests"] = list(pulls.values())[:10]
                except Exception as exc:
                    self.db.log("Issue fixes unavailable", str(exc), t["project"], t["id"])
                    context.setdefault("missing_context", []).append(f"{repo}#{number} pull requests: {exc}")
                found.append(entry)
        return found

    def save_prepared_files(self, task, edits, originals, *, partial):
        with self.db.atomic():
            latest = self.require_current_task(task)
            if self.scope.checkout(task["worktree"]):
                raise ValueError("This checkout belongs to an ignored repository.")
            worker._validate_files(edits)
            changes = {edit["path"]: edit for edit in latest.get("changes", [])}
            # Saved changes hold each file's full resulting text, which may be
            # larger than one agent response may carry.
            applied = worker.apply_worktree_edits(task["worktree"], edits, originals)
            changes.update((edit["path"], edit) for edit in applied)
            saved = list(changes.values())
            worker._validate_files(saved, saved=True)
            paths = [edit["path"] for edit in applied]
            recorded = dict(changes=saved, partial_changes=partial)
            if not latest.get("changes"):
                recorded["changes_base"] = worker.worktree_head(task["worktree"])
            moved = latest.get("base_moved")
            if moved and moved.get("conflicts"):
                left = [p for p in moved["conflicts"] if p not in paths
                        or bugflow.CONFLICT_MARKER.search(changes[p]["content"])]
                recorded["base_moved"] = dict(moved, conflicts=left)
            latest.update(recorded)
            self.db.put("tasks", latest)
            self.db.log("Files edited", "\n".join(paths), task["project"], task["id"])
            task.update(recorded)

    def prepare(self, t):
        e = self.db.get("events", t.get("event", ""))
        conn = self.db.get("connections", e["connection"]) if e else None
        if e and (not conn or conn.get("unavailable")):
            raise ValueError("The source account is disconnected.")
        if t.get("sample"):
            return self.sample_prepare(t)
        if t.get("calendar_details") and not t.get("new_feedback"):
            return self.calendar_preview(t, e, t["calendar_details"])
        if self.rule(t["project"], t["kind"]) == "user" and not t["feedback"]:
            return self.decision(
                t, "Your project rule leaves this decision to you. How should this task be handled?"
            )
        if t.get("new_feedback"):
            preference = self.infer(
                "style", {"feedback": t["new_feedback"], "task": t["title"]}, t["project"], t["id"]
            )
            with self.db.atomic():
                self.require_current_task(t)
                self.skill("style", preference.get("body", ""), False, t["new_feedback"])
                if preference.get("question"):
                    ident = digest(t["id"], t["new_feedback"], "style clarification")
                    if not self.db.get("tasks", ident):
                        self.new_task(
                            "Clarify writing preference",
                            t["project"],
                            t["new_feedback"],
                            special="style",
                            parent=t["id"],
                            id=ident,
                            kind="style",
                        )
        files = {}
        location = t["worktree"]
        repository = t.get("repository", "")
        coding = t["kind"].lower() in {"coding", "bug", "code", "bugfix"}
        parent = self.step_parent(t)
        repo_source = self.step_source(t) if parent else conn
        github_issue = (conn and conn["kind"] == "github"
                        and e["raw"].get("context", {}).get("is_pull_request") is False)
        # A pull request also gets its repository's checkout, starting at the PR's head, so a review can
        # run the PR's tests. See "Global work and project repositories" in task-execution.md.
        github_pull = (conn and conn["kind"] == "github"
                       and e["raw"].get("context", {}).get("is_pull_request") is True)
        github_item = github_issue or github_pull
        candidates = None
        if (github_item or parent) and not location:
            candidates = self.with_verified_checkout(t, self.repository_candidates(t, repo_source, clone=True))
            if parent and not repository:
                repository = parent.get("repository", "")
            if repository not in candidates:
                repository = self.match_repository(t, repo_source, candidates)
        omissions = {}
        available = []
        hints = "\n".join((t.get("question", ""), t.get("result", ""), t["title"], t["body"],
                           parent["body"] if parent else "", e["raw"]["body"] if e else ""))
        if coding or location or ((github_item or parent) and repository):
            if self.scope.checkout(repository or location):
                raise ValueError("This checkout belongs to an ignored repository.")
            if location and not repository:
                # Older tasks stored only the verified task worktree.
                location = str(worker.resume_worktree(location, self.db.root / "worktrees", t["id"]))
            elif location:
                location = str(worker.prepare_worktree(repository, self.db.root / "worktrees", t["id"],
                                                       base="remote", pull=self.pull_request_number(t),
                                                       token=self.github_token(self.origin_of(repository))))
            else:
                if candidates is None:
                    candidates = self.with_verified_checkout(t, self.repository_candidates(t, repo_source, clone=True))
                if repository not in candidates:
                    repository = self.match_repository(t, repo_source, candidates)
                if not repository:
                    question = (
                        "Which repository should this task use?"
                        if candidates
                        else "Where is this task’s local checkout?"
                    )
                    decision = self.decision(
                        t, question + ("\n" + "\n".join(candidates) if candidates else "")
                    )
                    if decision["status"] == "queued":
                        answer = decision["feedback"][-1]["answer"]
                        if answer in candidates:
                            return {**decision, "repository": answer}
                    return {
                        **decision,
                        "status": "question",
                        "question": decision.get("question") or question,
                        "repository_question": True,
                        "answer_choices": self.repository_answers(candidates),
                        "repository_options": candidates,
                        "decision_id": digest(t["id"], "repository"),
                    }
                with self.db.atomic():
                    latest = self.require_current_task(t)
                    latest["repository"] = repository
                    if self.scope.task(latest):
                        self.save(latest, "Selected repository is ignored")
                        return {}
                    self.db.put("tasks", latest)
                location = str(worker.prepare_worktree(repository, self.db.root / "worktrees", t["id"],
                                                       base="remote", pull=self.pull_request_number(t),
                                                       token=self.github_token(self.origin_of(repository))))
            t = dict(t, repository=repository, worktree=location,
                     github_repository=bugflow.checkout_repository(location))
            with self.db.atomic():
                latest = self.require_current_task(t)
                latest.update(repository=repository, worktree=location, github_repository=t["github_repository"])
                self.db.put("tasks", latest)
            if t.get("changes") and not t.get("changes_base"):
                # Edits saved by an earlier build: record the base they sit on before anything moves.
                with self.db.atomic():
                    latest = self.require_current_task(t)
                    latest["changes_base"] = worker.worktree_head(location)
                    self.db.put("tasks", latest)
                t = dict(t, changes_base=latest["changes_base"])
            if (repository and t.get("changes") and not (t.get("milestones") or {}).get("branch")
                    and (github_issue or t["kind"].lower() in {"bug", "bugfix"})
                    and not self.pull_request_number(t)):
                # An unpublished fix follows the default branch. See "Resuming after the default branch
                # advances" in task-execution.md. The fetch waits while overlaps are unresolved and runs at
                # most every REFRESH_INTERVAL unless approval found the base moved; an interrupted refresh
                # is redone from the saved edits and their recorded base either way.
                unresolved = list((t.get("base_moved") or {}).get("conflicts") or [])
                fetch = not unresolved and (t.get("base_stale")
                                            or self.now() - t.get("base_checked", 0) >= self.REFRESH_INTERVAL)
                moved = worker.refresh_worktree(location, repository, t["changes"], base=t.get("changes_base"),
                                                token=self.github_token(self.origin_of(repository)), fetch=fetch)
                refreshed = dict(base_checked=self.now()) if fetch else {}
                if moved:
                    conflicts = sorted(set(unresolved) | set(moved["conflicts"]))
                    refreshed.update(changes=moved["changes"], changes_base=moved["start"], base_stale=False,
                                     partial_changes=bool(conflicts), verification=[],
                                     base_moved=dict(start=moved["start"], previous=moved["previous"],
                                                     conflicts=conflicts))
                if refreshed:
                    with self.db.atomic():
                        latest = self.require_current_task(t)
                        latest.update(refreshed)
                        self.db.put("tasks", latest)
                    t = dict(t, **refreshed)
                if moved:
                    self.db.log("Moved to the new default branch",
                                f"{moved['previous'][:12]} -> {moved['start'][:12]}"
                                + ("; overlapping edits to resolve: " + ", ".join(conflicts) if conflicts else ""),
                                t["project"], t["id"])
            files = worker.worktree_context(location, hints, omissions, available)
        family = [row for row in self.db.rows("tasks") if row["project"] == t["project"]]
        children = [row for row in family if row.get("parent") == t["id"]]
        siblings = [row for row in family if row.get("parent") == parent["id"]] if parent else []
        related = self.related_evidence(t, parent, children, siblings)
        context = dict(
            task=t,
            event=e["raw"] if e else {},
            files=files,
            omitted_files=omissions,
            available_paths=available,
            google_calendars=list(self.calendars()),
            now=self.now(),
            platform={"darwin": "macos"}.get(self.instances.me()["platform"], self.instances.me()["platform"]),
            thread=self.thread_context(e) if e else [],
            children=[
                dict(title=x["title"], result=x["result"][:3000], status=x["status"])
                for x in children
            ],
        )
        if t.get("verification_unavailable"):
            context["verification_unavailable"] = (
                f"No {self.PLATFORM_NAMES.get(t['verification_unavailable'], t['verification_unavailable'])} "
                "instance is reachable to run the checks that need one.")
        if parent:
            context["parent_task"] = dict(id=parent["id"], title=parent["title"], body=parent["body"][:12000],
                                          answers=related["parent_answers"], result=related["parent_result"])
            context["completed_siblings"] = related["siblings"]
        if not location and not e and t["project"] != self.global_project:
            paths = self.repository_candidates(t, None)
            candidate = self.match_repository(t, None, paths)
            if candidate:
                context["registered_checkout"] = dict(path=candidate, github_repository=bugflow.checkout_repository(candidate))
        if (
            e
            and e["raw"].get("context", {}).get("google_service") == "Drive"
            and "Drive" in conn.get("google_services", [])
        ):
            if conn.get("workspace_profile"):
                context["document_excerpt"] = workspace_bridge.excerpt(
                    self.db.root, conn, e["raw"]["context"]
                )
            else:
                token = connectors._transport_secret(conn, connectors.validate("email", conn["config"]))
                context["document_excerpt"] = google_workspace.document_excerpt(e["raw"]["context"], token)
        if e:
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
            for source in self.db.rows("connections"):
                if (
                    source["kind"] != "github"
                    or not source["config"].get("repository")
                    or source.get("unavailable")
                    or self.scope.connection(source)
                ):
                    continue
                repo = source["config"]["repository"]
                pattern = (
                    r"https://github\.com/" + re.escape(repo) + r"/(issues|pull)/([1-9]\d*)(?=[/?#>\s|),.]|$)"
                )
                for kind, number in list(dict.fromkeys(re.findall(pattern, body, re.IGNORECASE)))[:4]:
                    endpoint = ("issues/" if kind.lower() == "issues" else "pulls/") + number
                    try:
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
                        context["linked_activity"].append(linked)
                        self.db.log(
                            "Linked activity read",
                            json.dumps(linked, ensure_ascii=False),
                            t["project"],
                            t["id"],
                        )
                    except Exception as exc:
                        self.db.log("Linked activity unavailable", str(exc), t["project"], t["id"])
                        context.setdefault("missing_context", []).append(f"{repo}#{number}: {exc}")
        fixes = self.issue_fixes(t, e, context)
        if fixes:
            context["issue_fixes"] = fixes
        bug = t["kind"].lower() in {"bug", "bugfix"}
        if t.get("base_moved"):
            moved = t["base_moved"]
            context["base_moved"] = dict(
                moved,
                instruction="The default branch moved on after this fix was prepared, so the app moved the task's "
                "edits onto its new head. " + (
                    "These files hold Git conflict markers where your earlier edit overlaps newer commits: "
                    + ", ".join(moved["conflicts"]) + ". Return each one's full resolved content without markers. "
                    if moved["conflicts"] else "")
                + "Re-run the relevant checks on the new base before finishing.")
        if (bug and t.get("changes") and t.get("milestones") and not t.get("partial_changes")
                and not t.get("base_moved")):
            out = dict(outcome="done", text=t["result"], kind="bug")
        else:
            asked = context
            out = self.infer("task", context, t["project"], t["id"])
            # One more bounded read only for files the agent lists in read_files; a file named in a question
            # for the user is not a request. See "Resuming preparation when local evidence is available".
            prepared = (out.get("files") or []) if location and out["outcome"] == "question" else []
            if prepared:
                self.save_prepared_files(t, prepared, files, partial=True)
            if location and out["outcome"] == "question" and out.get("read_files"):
                requested_omissions = {}
                wanted = "\n".join("`" + path.strip().removeprefix("./") + "`" for path in out["read_files"])
                extra = worker.worktree_context(location, wanted + "\n" + hints, requested_omissions)
                new_context = extra.keys() - files.keys() - {edit["path"] for edit in prepared}
                if new_context or requested_omissions.keys() - omissions.keys():
                    files = extra
                    followup = dict(context, files=files, omitted_files=requested_omissions, file_request=out["text"])
                    asked = followup
                    out = self.infer("task", followup, t["project"], t["id"])
                    if out["outcome"] == "question" and out.get("files"):
                        self.save_prepared_files(t, out["files"], files, partial=True)
            if out["outcome"] == "question" and self.STATE_QUESTION.search(out["text"]):
                # The user does not track pull requests, branches or instances for the app. Answer from
                # the evidence instead. See "State the app can look up" in task-execution.md.
                self.db.log("State question sent back to the agent", out["text"], t["project"], t["id"])
                if location and out.get("files"):
                    self.save_prepared_files(t, out["files"], files, partial=True)
                out = self.infer("task", dict(asked, state_question=dict(
                    asked=out["text"][:1000],
                    note="The user is not asked this. Decide from issue_fixes and the other evidence. "
                         "No fix in the evidence means there is none yet.")), t["project"], t["id"])
        result = out["text"]
        update = dict(
            result=result,
            worktree=location,
            repository=repository,
            repository_question=False,
            context_checked=True,
            checkout_retries=0,
            new_feedback="",
            question="",
            draft="",
            commitments=[],
            due=0,
        )
        if out.get("verification"):
            update["verification"] = out["verification"]
        outcome = out["outcome"]
        here = self.instances.me()["platform"]
        need = self.PLATFORMS.get(out.get("needs_platform", ""))
        if need and need != here and not t.get("verification_unavailable"):
            # A check needs another kind of machine. Move there rather than ask the user to run it.
            # See "Checks this machine cannot run" in task-execution.md.
            name = self.PLATFORM_NAMES[need]
            moving = {**t, "needs_platform": need}
            if self.platform_peer(moving):
                if location and out.get("files"):
                    self.save_prepared_files(t, out["files"], files, partial=True)
                return dict(update, status="queued", needs_platform=need, platform_since=self.now(),
                            reason=f"Moving to a {name} instance to run checks this machine cannot: " + result[:300])
            return dict(update, status="queued", needs_platform="", verification_unavailable=need,
                        reason=f"No {name} instance is reachable; continuing and noting what stays unverified")
        update["needs_platform"] = ""
        if out.get("unverified"):
            update["unverified"] = out["unverified"]
            if outcome == "done" and not bug:
                result = update["result"] = result + "\n\nStill to verify:\n" + "\n".join(
                    "- " + item for item in out["unverified"])
        newkind = out.get("kind") or t["kind"]
        needs_checkout = outcome == "question" and re.search(r"\b(worktree|(?:git|local|registered) checkout)\b", result, re.I)
        if not location and (out.get("files") or needs_checkout) and newkind.lower() not in {"bug", "bugfix"}:
            newkind = "coding"
        if not coding and newkind.lower() in {"coding", "code", "bug", "bugfix"}:
            return dict(
                update, status="queued", kind=newkind, reason="Preparing a dedicated coding workspace"
            )
        if out.get("calendar_event") and outcome == "draft":
            return {**update, **self.calendar_preview(t, e, out["calendar_event"])}
        if outcome == "draft" and e and e["raw"].get("context", {}).get("google_service"):
            return {
                **update,
                **self.decision(t, "Which mail conversation or calendar event should this activity lead to?"),
            }
        if outcome == "skip":
            return dict(update, status="skipped", reason=result)
        if out.get("style") and (t["feedback"] or (e and e["raw"].get("authored"))):
            with self.db.atomic():
                self.require_current_task(t)
                self.skill("style", out["style"], False, "Task agent suggestion")
        if outcome == "question":
            with self.db.atomic():
                self.require_current_task(t)
                remaining = max(0, 6 - sum(bool(child.get("depth")) for child in children))
                for step in out.get("independent_steps", []):
                    title = required(step, "title", 300)
                    ident = digest(t["id"], title)
                    if remaining and not self.db.get("tasks", ident) and t.get("depth", 0) < 2:
                        self.new_task(
                            title,
                            t["project"],
                            required(step, "body"),
                            id=ident,
                            parent=t["id"],
                            depth=t.get("depth", 0) + 1,
                        )
                        remaining -= 1
            return {**update, "related_snapshot": digest(related), **self.decision(t, result)}
        if out.get("files"):
            if not location:
                return {
                    **update,
                    **self.decision(t, "Which local Git repository should be linked to this project?"),
                }
            self.save_prepared_files(t, out["files"], files, partial=False)
        moved = t.get("base_moved")
        if moved and moved.get("conflicts"):
            raise ValueError("The default branch moved and these files still overlap the fix: "
                             + ", ".join(moved["conflicts"]) + ". Retry so the agent resolves them.")
        if moved:
            update["base_moved"] = None
        update["partial_changes"] = False
        if not bug and outcome in ("done", "draft") and github_issue and location and t.get("changes"):
            # Finished edits for an open issue ship as a fix branch and PR, never as a silent "done" and
            # never as an issue comment describing the PR. Saved edits decide this, not the task's label:
            # an agent may have relabeled it (say, "pull_request"). See task-execution.md.
            bug = True
            update["kind"] = "bug"
        if bug:
            github = self.github_for({**t, **update}, conn)
            if not github or not (update.get("changes") or t.get("changes")):
                return {
                    **update,
                    **self.decision(
                        t,
                        "The fix needs a connected GitHub repository and worktree changes. Which repository and fix should I use?",
                    ),
                }
            change = bugflow.prepare(
                {**t, **update}, e, github, connectors.github_request, connectors.github_identity
            )
            if change:
                return {**update, **change, "github": github["id"]}
            if not e:
                return {
                    **update,
                    **self.decision(
                        t, "Which connected source thread should receive the reporter notification?"
                    ),
                }
            url = t["milestones"]["url"]
            if e["raw"].get("authored"):
                # The user reported it, so the verified PR is the whole outcome; no notice to themselves.
                return dict(update, status="done", kind="bug", result=result.rstrip() + "\n\nPull request: " + url)
            canonical = bugflow.reporter_message(e, url)
            notice = self.infer(
                "task",
                {
                    "instruction": "Prepare a short reporter notification in approved style using the verified PR URL. Preserve any reporter mention. Make every change in task.required_changes. Return a draft or a clarification question.",
                    "verified_message": canonical,
                    "task": t,
                    "event": e["raw"],
                },
                t["project"],
                t["id"],
            )
            if notice["outcome"] == "question":
                return {**update, **self.decision(t, notice["text"])}
            result = notice["text"]
            if url not in result:
                result += " " + url
            mention = canonical.partition("The fix is ready")[0].strip()
            if mention and mention not in result:
                result = mention + " " + result
            out["commitments"] = notice.get("commitments", [])
            outcome = "draft"
            out.update(complete_after_send=True)
            newkind = "bug"
        if outcome == "done":
            if e and conn["kind"] == "email" and not e["raw"].get("authored") and not t["receipts"]:
                return {
                    **update,
                    **self.decision(t, "This email has no delivered reply. Does it need a response?"),
                }
            return dict(update, status="done")
        if not e:
            return {
                **update,
                **self.decision(
                    t, "This task has no connected destination. Should I keep this as a local result?"
                ),
            }
        subject = e["raw"].get("context", {}).get("subject", "") if conn["kind"] == "email" else ""
        if subject and not subject.casefold().startswith("re:"):
            subject = "Re: " + subject
        return dict(
            update,
            status="review",
            draft=result,
            subject=subject,
            account=e["raw"]["account"],
            destination=e["raw"]["destination"],
            operation="reply",
            kind=newkind,
            categories=["reply", newkind],
            commitments=out.get("commitments", []),
            complete_after_send=out.get("complete_after_send", False),
            next_step=out.get("next_step", ""),
        )

    def sample_prepare(self, t):
        if t.get("sample_kind") == "question" and not t["feedback"]:
            return dict(status="question", question="Which release date should I use in the update?")
        reply = "The export fix is ready for review. The linked PR now handles empty rows and its checks are passing."
        if t["feedback"]:
            reply += "\n\n" + str(t["feedback"][-1].get("answer") or t["feedback"][-1].get("text", ""))
        return dict(
            status="review",
            draft=reply,
            operation="reply",
            account="Demo account",
            destination="#release · local sample",
            reason="Sample reply ready",
            categories=["reply"],
            commitments=[],
        )
