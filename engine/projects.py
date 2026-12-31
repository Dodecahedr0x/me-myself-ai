"""Projects, their repositories, and which project or checkout a task belongs to."""

import os
import re
import time
from pathlib import Path

import bugflow
import connectors
import worker
import workscope

from .common import BUSY, TERMINAL


class Projects:
    def initialize_projects(self):
        projects = self.db.rows("projects")
        for project in projects:
            if "repo" in project:
                path = project.pop("repo")
                project.setdefault("repos", [path] if path else [])
                self.db.put("projects", project)
        for project in projects:
            if project.get("global"):
                return project["name"]
        # Keep existing rules and approvals scoped to any user-created namesake.
        name = "Global"
        number = 1
        while self.db.get("projects", name):
            name = "Global workspace" if number == 1 else f"Global workspace {number}"
            number += 1
        self.db.put("projects", {"id": name, "name": name, "global": True, "repos": []})
        return name

    @staticmethod
    def ancestors(name, parents):
        lineage = set()
        while (name := parents.get(name)) and name not in lineage:
            lineage.add(name)
        return lineage

    def most_specific(self, names, projects):
        """The named projects, without those that are a parent of another one of them."""
        parents = {p["name"]: p.get("parent") for p in projects}
        broader = {parent for name in names for parent in self.ancestors(name, parents)}
        return [name for name in names if name not in broader]

    def add_project(self, name, repos, parent=None):
        previous = self.db.get("projects", name) or {"id": name, "name": name}
        if parent is not None:
            self.require_valid_parent(previous, name, parent)
            previous["parent"] = parent
        if repos is None:
            repos = previous.get("repos", [])
        if isinstance(repos, str):  # Older clients replace their single visible repository.
            repos = ([repos] if repos else []) + previous.get("repos", [])[1:]
        if not isinstance(repos, list):
            raise ValueError("Choose a list of repository folders.")
        paths = list(dict.fromkeys([self.repository_folder(previous, repo) for repo in repos]))
        origins = {k: v for k, v in (previous.get("origins") or {}).items() if k in paths}
        self.db.put("projects", {**previous, "repos": paths, "origins": origins})
        self.record_project_origins()
        if self.scope.active:
            self.refresh_scope()
        self.repository_recheck.set()
        self.wake.set()

    def require_valid_parent(self, project, name, parent):
        if not isinstance(parent, str) or not self.db.get("projects", parent):
            raise ValueError("Choose an existing parent project.")
        parents = {p["name"]: p.get("parent") for p in self.db.rows("projects")}
        if project.get("global") or name == parent or name in self.ancestors(parent, parents):
            raise ValueError("Choose a parent outside this project's group.")

    def repository_folder(self, project, repo):
        """The path to store for a folder the user chose; raises when it is not a Git working tree."""
        if not isinstance(repo, str) or not repo.strip():
            raise ValueError("Choose a repository folder.")
        if repo in project.get("repos", []) and self.foreign(project, repo):
            return repo  # Another instance's folder, kept as registered there.
        path = Path(repo).expanduser()
        if not path.is_absolute() or not (path / ".git").exists():
            raise ValueError(f"Choose a Git working tree for {repo}.")
        return str(path.resolve())

    def resume_repository_questions(self):
        origins = {}
        for task in self.db.rows("tasks"):
            # Each instance has its own folders. If both worded the question, their edits would undo each
            # other through sync without end. See "Checkouts by origin" in instances-and-sync.md.
            if not self.owns("task:" + task["id"]):
                continue
            if self.can_retry_in_app_workspace(task):
                self.retry_in_app_workspace(task)
            elif (task["status"] == "question" and task.get("repository_question")) or self.missed_checkout(task):
                self.recheck_repository(task, origins)

    @staticmethod
    def git_blocked(task):
        """Preparation failed because Git could not use the registered checkout."""
        error = task.get("result", "")
        return task["status"] == "failed" and not task.get("draft") and (
            error.startswith("Git cannot access ") and "folder permissions" in error
            or error == "Git could not prepare the isolated checkout. Check the repository and task branch."
        )

    @staticmethod
    def command_blocked(task):
        """The agent asked the user because it could not run commands itself."""
        return task["status"] == "question" and re.search(
            r"\b(?:can[’']t|cannot|unable to) (?:run|execute) (?:the |shell |local )?(?:commands?|tests?|suites?)\b",
            " ".join((task.get("question", ""), task.get("question_context", ""), task.get("result", ""))), re.I)

    def can_retry_in_app_workspace(self, task):
        return ((self.git_blocked(task) or self.command_blocked(task)) and not task.get("local_commands_available")
                and not task.get("special") and not task.get("repository_question")
                and self.rule(task["project"], task["kind"]) != "user")

    def retry_in_app_workspace(self, task):
        with self.db.atomic():
            if self.db.get("tasks", task["id"])["version"] != task["version"] or self.scope.task(task):
                return
            try:
                self.step_source(task)
            except ValueError:
                return
            task.update(status="queued", due=0, question="", decision_id="", local_commands_available=True)
            self.save(task, "Retrying preparation in an app-owned workspace")
            self.wake.set()

    def missed_checkout(self, task):
        """A task from before the app looked for checkouts itself, stopped by a missing one."""
        return (
            not task.get("context_checked") and not task.get("special") and not task.get("calendar_question")
            and self.rule(task["project"], task["kind"]) != "user"
            and ((task["status"] == "question" and re.search(
                r"\b(worktree|checkout|parent task|file (?:contents|paths)|contents of [\w./-]+\.\w+)\b",
                task.get("question", ""), re.I))
                or (task["status"] == "failed" and task["result"] ==
                    "Git is unavailable or the isolated checkout operation timed out."))
        )

    PULL_REFERENCE = re.compile(r"\b(?:PR|pull request)\s*(?:[\w.-]+/)?(?:[\w.-]+)?#(\d+)|/pull/(\d+)\b", re.I)

    def pull_request_number(self, task):
        """The pull request a task works on, so its copy starts at that PR's head. From the source event of the
        task or a step's ancestors, else from one PR named in the title, else in the body."""
        seen, current = set(), task
        while current and current["id"] not in seen:
            seen.add(current["id"])
            event = self.db.get("events", current.get("event", "")) if current.get("event") else None
            context = (event or {}).get("raw", {}).get("context", {})
            if context.get("is_pull_request") and str(context.get("number", "")).isdigit():
                return int(context["number"])
            current = self.step_parent(current)
        return self.named_pull_request(task)

    def named_pull_request(self, task):
        for text in (task.get("title", ""), task.get("body", "")):
            numbers = {int(a or b) for a, b in self.PULL_REFERENCE.findall(text)}
            if numbers:
                return numbers.pop() if len(numbers) == 1 else None
        return None

    def step_parent(self, task):
        if task.get("depth") and task.get("parent"):
            parent = self.db.get("tasks", task["parent"])
            if parent and parent["project"] == task["project"]:
                return parent

    def step_source(self, task):
        # Steps may use the originating issue to select a checkout. Its outbound
        # destination and completion criteria belong to the original task.
        while not task.get("event") and (parent := self.step_parent(task)):
            if parent.get("depth", 0) >= task["depth"]:
                break
            task = parent
        event = self.db.get("events", task.get("event", ""))
        conn = self.db.get("connections", event["connection"]) if event else None
        if task.get("event") and (not conn or conn.get("unavailable")):
            raise ValueError("The source account is disconnected.")
        return conn

    def recheck_repository(self, task, origins):
        if self.scope.task(task):
            return
        try:
            conn = self.step_source(task)
        except ValueError:
            return
        if self.look_for_checkout(task, conn, origins):
            self.store_checkout_result(task, conn)

    def look_for_checkout(self, task, conn, origins):
        """Update the task with the checkout found, or with the question to ask. False when nothing changed."""
        try:
            paths = self.repository_candidates(task, conn, origins, clone=True)
            parent = self.step_parent(task) or {}
            selected = task.get("repository") or parent.get("repository")
            repository = selected if selected in paths else self.match_repository(task, conn, paths)
        except bugflow.CheckoutAccessError as exc:
            if task.get("checkout_inaccessible") and task["question"] == str(exc):
                return False
            task.update(status="question", question=str(exc), repository_question=True, checkout_inaccessible=True,
                        reason="Waiting for access to the registered checkout")
            return True
        if repository:
            task.update(status="queued", repository=repository, context_checked=True, repository_question=False,
                        checkout_inaccessible=False, question="",
                        decision_id="", due=0, reason="Found the matching checkout")
            return True
        return bool(task.get("repository_question")) and self.ask_for_checkout(task, paths)

    def ask_for_checkout(self, task, paths):
        choices = self.repository_answers(paths)
        prompt = "Which local checkout should this task use?" if paths else "Where is this task’s local checkout?"
        if task["question"] == prompt and task.get("repository_options") == paths and not task.get("checkout_inaccessible"):
            return False
        task.update(question=prompt, answer_choices=choices, checkout_inaccessible=False,
                    repository_options=paths, question_context="Choose a local Git checkout for this task.",
                    reason="Waiting for a checkout")
        return True

    def store_checkout_result(self, task, conn):
        with self.db.atomic():
            latest = self.db.get("tasks", task["id"])
            if latest["version"] != task["version"] or self.scope.task(latest):
                return
            if task["status"] == "queued":
                if self.scope.path(task["repository"]):
                    return
                if conn and conn["kind"] == "github" and self.can_group_task(task):
                    self.group_by_checkout(task, conn)
            self.save(task, task["reason"])
            self.wake.set()

    def group_by_checkout(self, task, conn):
        """Move a task and its event from the global project to the project of its checkout."""
        project = self.checkout_project(conn, task["repository"])
        if not any(rule["project"] == project for rule in self.db.rows("rules")):
            task["project"] = project
        event = self.db.get("events", task["event"])
        event["project"] = task["project"]
        self.db.put("events", event)

    def can_group_task(self, task):
        return (task["project"] == self.global_project and task.get("event") and not task.get("parent")
                and not any(row.get("parent") == task["id"] for row in self.db.rows("tasks"))
                and not any(row["project"] == self.global_project for row in self.db.rows("rules")))

    def checkout_project(self, connection, path):
        """Called in the transaction assigning a task to a verified checkout."""
        projects = self.db.rows("projects")
        matches = self.most_specific(
            [p["name"] for p in projects if not p.get("global") and path in self.project_paths(p)], projects)
        if matches:
            return matches[0] if len(matches) == 1 else self.global_project
        slug = connection["config"]["repository"].casefold()
        if self.db.get("projects", slug):
            return self.global_project
        self.db.put("projects", dict(id=slug, name=slug, repos=[path], parent=self.global_project))
        self.repository_recheck.set()
        return slug

    def refresh_scope(self):
        self.scope = workscope.WorkScope(self.db)
        self.apply_scope_to_tasks()
        self.suggestions.next_scan = 0

    def apply_scope_to_tasks(self):
        for t in self.db.rows("tasks"):
            if t["status"] in TERMINAL | BUSY:
                continue
            if self.scope.task(t):
                if t["status"] != "paused":
                    self.save(t, "Paused by the workspace ignore list")
            elif t["status"] == "paused":
                self.resume(t)

    def repositories(self, project, clone=False):
        projects = self.db.rows("projects")
        parents = {p["name"]: p.get("parent") for p in projects}
        return list(
            dict.fromkeys(
                path
                for p in projects
                if project == self.global_project
                or p["name"] == project
                or project in self.ancestors(p["name"], parents)
                for path in self.project_paths(p, clone)
                if not self.scope.path(path)
            )
        )

    def foreign(self, project, path):
        """A repository path another instance registered. It names a folder on that machine, not this one."""
        info = (project.get("origins") or {}).get(path)
        return bool(info and info.get("instance") not in (None, self.instances.id))

    @staticmethod
    def project_origins(project):
        return {info.get("origin", "") for info in (project.get("origins") or {}).values()} - {""}

    def project_paths(self, project, clone=False):
        """This instance's folders for a project's repositories. A path registered on another instance maps to
        this instance's checkout of the same origin, cloned into the data directory when clone is set.
        See "Checkouts by origin" in instances-and-sync.md."""
        paths = []
        for path in project.get("repos", []):
            if not self.foreign(project, path):
                paths.append(path)
                continue
            info = project["origins"][path]
            local = self.find_checkout(info.get("origin", ""))
            if not local and clone and info.get("origin") and info.get("remote"):
                try:
                    local = self.checkout_for(info["origin"], info["remote"])
                except (ValueError, worker.WorkerError) as exc:
                    self.db.log("Repository not cloned", f"{info['origin']} for {project['name']}: {exc}")
            if local:
                paths.append(local)
        return paths

    # Checkouts by origin, for worktree handoff. See "Worktree handoff" in instances-and-sync.md.
    def checkout_paths(self):
        local = self.db.get("local", "checkouts") or {}
        paths = list(local.get("paths", []))
        for p in self.db.rows("projects"):
            paths += [path for path in p.get("repos", []) if not self.foreign(p, path)]
        return [path for path in dict.fromkeys(paths) if os.path.isdir(path)]

    def origin_of(self, path):
        cache = self.origin_cache
        if path not in cache or time.monotonic() - cache[path][0] > 60:
            cache[path] = (time.monotonic(), worker.checkout_origin(path))
        return cache[path][1]

    def local_origins(self):
        return sorted({o for o in (self.origin_of(p) for p in self.checkout_paths()) if o})

    def find_checkout(self, origin):
        return next((p for p in self.checkout_paths() if self.origin_of(p) == origin), None)

    def record_project_origins(self):
        """Note the origin of each project folder that exists here, so peers can map it to their own checkout."""
        for p in self.db.rows("projects"):
            found = self.unrecorded_origins(p)
            if not found:
                continue
            with self.db.atomic():
                latest = self.db.get("projects", p["id"])
                if latest:
                    merged = {**found, **(latest.get("origins") or {})}
                    self.db.put("projects", {**latest, "origins": {k: v for k, v in merged.items()
                                                                   if k in latest.get("repos", [])}})

    def unrecorded_origins(self, project):
        known = project.get("origins") or {}
        return {path: dict(origin=origin, remote=worker.checkout_remote(path), instance=self.instances.id)
                for path in project.get("repos", [])
                if path not in known and os.path.isdir(path) and (origin := self.origin_of(path))}

    def record_origins(self):
        """Note each owned repository task's origin, so a peer can take it over if this instance goes silent."""
        self.record_project_origins()
        for t in self.db.rows("tasks"):
            if t.get("repository") and not t.get("repository_origin") and t["status"] not in TERMINAL \
                    and self.owns("task:" + t["id"]):
                origin = self.origin_of(t["repository"])
                if origin:
                    with self.db.atomic():
                        self.db.put("tasks", {**self.db.get("tasks", t["id"]), "repository_origin": origin,
                                              "repository_remote": worker.checkout_remote(t["repository"])})

    def with_verified_checkout(self, t, candidates):
        """A task handed over or taken over carries this instance's checkout of its recorded origin. That
        checkout stays usable even when no project registers it. See "Automatic takeover" in instances-and-sync.md."""
        path, origin = t.get("repository"), t.get("repository_origin")
        if (path and origin and path not in candidates and not self.scope.checkout(path)
                and self.origin_of(path) == origin):
            return candidates + [path]
        return candidates

    def repository_candidates(self, t, conn, origins=None, clone=False):
        paths = self.repositories(t["project"], clone=True)
        origins = {} if origins is None else origins
        if conn and conn["kind"] == "github":
            return self.github_candidates(conn, paths, origins, clone)
        if not self.scope.slugs:
            return paths
        matches, access_error = self.checkouts_of("", paths, origins)
        if access_error:
            raise access_error
        return matches

    def github_candidates(self, conn, paths, origins, clone):
        slug = conn["config"].get("repository", "").casefold()
        if not slug:
            return []
        matches, access_error = self.checkouts_of(slug, paths, origins)
        if not matches and not conn.get("unavailable") and not self.scope.connection(conn):
            # A registered folder this app cannot read asks for access instead: the user has a copy.
            matches = self.unregistered_checkouts(conn, paths, origins, clone=clone and access_error is None)
        if access_error and not matches:
            raise access_error
        return matches

    def checkouts_of(self, slug, paths, origins):
        """The paths that are checkouts of a repository, or of any when slug is empty, without ignored ones.
        Also returns the last error about a folder the app may not read. Fills origins, the caller's cache."""
        matches = []
        access_error = None
        for path in paths:
            if path not in origins:
                try:
                    origins[path] = bugflow.checkout_repository(path, report_access=True)
                except bugflow.CheckoutAccessError as exc:
                    origins[path] = exc
            origin = origins[path]
            if isinstance(origin, bugflow.CheckoutAccessError):
                access_error = origin
            elif origin not in self.scope.slugs and (not slug or origin == slug):
                matches.append(path)
        return matches, access_error

    def unregistered_checkouts(self, conn, paths, origins, clone):
        """Checkouts of a connected repository in the user's usual folders, else a new clone when allowed."""
        slug = connectors.validate("github", conn["config"])["repository"].casefold()
        key = ("local", slug)
        if key not in origins:
            origins[key] = [path for path in bugflow.checkout_folders(slug.split("/")[1], self.search_folders(),
                                                                      self.search_exclusion())
                            if path not in origins and bugflow.checkout_repository(path) == slug]
        registered = set(self.repositories(self.global_project))
        matches = [path for path in origins[key] if path not in registered or path in paths]
        if not matches and clone and slug not in self.scope.slugs:
            cloned = self.clone_missing(slug)
            return [cloned] if cloned else []
        return matches

    def search_folders(self):
        """Where the user is likely to keep checkouts."""
        home = Path.home()
        roots = [Path(p) for p in self.suggestions.config()["folders"]]
        roots.extend(Path(p).parent for p in self.repositories(self.global_project))
        roots.extend(home / name for name in ("Developer", "Projects", "src", "code", "Documents"))
        return roots

    def search_exclusion(self):
        """The folders a search skips: the app's own storage and ignored paths."""
        storage = self.db.root.resolve()
        return lambda path: path == storage or storage in path.parents or self.scope.path(path)

    def match_repository(self, t, conn, paths):
        if len(paths) == 1 and conn and conn["kind"] == "github":
            return paths[0]
        evidence = t["title"] + "\n" + t["body"]
        matches = self.mentioned_checkouts(evidence, paths)
        if (
            not matches
            and len(paths) == 1
            and t["project"] != self.global_project
            and "github.com/" not in evidence.casefold()
        ):
            return paths[0]
        return matches[0] if len(matches) == 1 else ""

    @staticmethod
    def mentioned_checkouts(evidence, paths):
        """The checkouts a text names: by path, else by repository, else by folder name."""
        def mentioned(value):
            return value and re.search(r"(?<![\w./-])" + re.escape(value) + r"(?![\w.-])", evidence, re.I)

        def repository_mentioned(path):
            slug = bugflow.checkout_repository(path)
            return slug and (mentioned(slug) or mentioned("https://github.com/" + slug))

        return ([p for p in paths if mentioned(p)]
                or [p for p in paths if repository_mentioned(p)]
                or [p for p in paths if mentioned(Path(p).name)])

    def github_for(self, t, conn):
        if t.get("github"):
            return self.db.get("connections", t["github"])
        if conn and conn["kind"] == "github":
            return conn
        origin = bugflow.checkout_repository(self.working_folder(t))
        matches = [
            c
            for c in self.db.rows("connections")
            if origin
            and c["kind"] == "github"
            and not c.get("unavailable")
            and c["config"].get("repository", "").casefold() == origin
        ]
        return matches[0] if len(matches) == 1 else None

    def working_folder(self, t):
        path = t.get("worktree") or t.get("repository")
        if path:
            return path
        paths = self.repositories(t["project"])
        return paths[0] if len(paths) == 1 and t["project"] != self.global_project else ""
