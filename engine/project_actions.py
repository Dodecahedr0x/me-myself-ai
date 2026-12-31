"""What the user can do to projects, their rules and the ignore list from the dashboard."""

import workscope

from .common import digest, required


class ProjectActions:
    def set_ignorelist(self, d):
        with self.dispatch_lock, self.db.atomic():
            changed = self.replace_ignorelist(workscope.normalize(d, self.db.rows("projects")))
        if changed:
            self.wake.set()

    def set_exclusion(self, d):
        with self.dispatch_lock, self.db.atomic():
            changed = self.replace_ignorelist(self.toggled_ignorelist(d))
        if changed:
            self.wake.set()

    def toggled_ignorelist(self, d):
        """The ignore list with one project or repository added or taken out."""
        field = {"project": "projects", "repository": "repositories"}.get(required(d, "scope"))
        if not field or type(d.get("ignored")) is not bool:
            raise ValueError("Choose a project or repository and its ignore state.")
        change = {"projects": [], "repositories": []}
        change[field] = [required(d, "value")]
        value, = workscope.normalize(change, self.db.rows("projects"))[field]
        entries = set(self.scope.config[field])
        if d["ignored"]:
            entries.add(value)
        else:
            entries.discard(value)
        return {**self.scope.config, "id": "ignorelist", field: sorted(entries)}

    def replace_ignorelist(self, config):
        """Whether the new list differs from the current one and was saved."""
        if config == self.scope.config:
            return False
        self.db.put("config", config)
        self.refresh_scope()
        self.db.log("Ignore list updated", "Updated excluded projects and repositories")
        return True

    def rank_projects(self, d):
        names = d.get("names")
        projects = {p["name"]: p for p in self.db.rows("projects")}
        if not isinstance(names, list) or len(set(names)) != len(names) or any(n not in projects for n in names):
            raise ValueError("Order existing projects.")
        places = {name: place for place, name in enumerate(names)}
        for name, p in projects.items():
            place = places.get(name)
            if p.get("rank") == place:
                continue
            if place is None:
                p.pop("rank", None)
            else:
                p["rank"] = place
            self.db.put("projects", p)
        self.db.log("Project order", " > ".join(names))

    def save_project(self, d):
        self.add_project(required(d, "name", 180), d.get("repos", d.get("repo")), d.get("parent"))

    def set_rule(self, d):
        project = required(d, "project", 180)
        kind = required(d, "kind", 120).lower()
        mode = d.get("mode")
        if not self.db.get("projects", project) or mode not in {"auto", "review", "user"}:
            raise ValueError("Choose a project and handling rule.")
        self.db.put("rules", dict(id=digest(project, kind), project=project, kind=kind, mode=mode))
        self.db.log("Rule changed", kind + " · " + mode, project)

    # Operation -> handler(engine, request), run inside the transaction Actions.action opens.
    PROJECT_CHANGES = {
        "rank_projects": rank_projects,
        "project": save_project,
        "rule": set_rule,
    }
