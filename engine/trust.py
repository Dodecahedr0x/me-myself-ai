"""Which writes may run without the user: dry mode, rules and standing approvals."""

import inbox

from .common import digest, required


class Trust:
    @staticmethod
    def rule_id(project, kind):
        return digest(project, kind)

    def rule(self, project, kind):
        row = self.db.get("rules", digest(project, kind))
        # Merging a ready pull request is automatic outside dry mode unless a project asks
        # for review. See docs/specs/merge-ready-pull-requests.md.
        return row["mode"] if row else "auto" if kind == "merge" and self.auto_repository() else "review"

    def auto_repository(self):
        """Whether ready merges and new issues go out alone in live mode. See simpler-workspace.md#dry-mode."""
        return self.settings().get("auto_repository") is not False

    @staticmethod
    def proposal_id(t):
        """The proposal's content, so a hold survives version changes such as putting the task off."""
        return digest(t.get("operation") or "reply", t["destination"], t["draft"])

    @staticmethod
    def delivery_kinds(t):
        return {t["kind"], *t.get("categories", [])} | ({"commitment"} if t["commitments"] else set())

    def allowed(self, t):
        """Whether the user's rules and grants cover this action, leaving dry mode aside."""
        operation = t.get("operation") or "reply"
        for kind in self.delivery_kinds(t):
            row = self.db.get("rules", digest(t["project"], kind)) or {}
            if self.rule(t["project"], kind) != "auto" and not (
                    row.get("mode") == "review" and operation in row.get("operations", [])):
                return False
        return True

    def auto(self, t):
        if t.get("held_proposal") == self.proposal_id(t):
            return False  # it was already waiting when the user granted trust, so they have not seen it
        if t.get("takeover_version") == t["version"]:
            return False  # a version prepared by an instance that went silent is sent only after approval
        if t.get("unreviewed_version") == t["version"]:
            return False  # agent review did not pass this version, so only the user can send it
        if t.get("issue_action") and self.auto_repository():
            return not self.settings()["dry"]  # an issue the agent files is authorized by leaving dry mode
        return not self.settings()["dry"] and self.allowed(t)

    @staticmethod
    def keep_approval_needed(t):
        """Before a save that leaves the proposal alone: a version only the user may send stays that way."""
        for field in ("unreviewed_version", "takeover_version"):
            if t.get(field) == t["version"]:
                t[field] += 1

    def trustable(self, t):
        """Whether this card may offer to trust later actions like it. See simpler-workspace.md#trust."""
        return (inbox.trustable(t) and t.get("project")
                and all(self.rule(t["project"], k) != "user" for k in self.delivery_kinds(t))
                and (self.settings()["dry"] or not self.allowed(t)))

    def trust(self, d):
        """Let later actions like this one go out without asking. Nothing else that is waiting is released."""
        with self.dispatch_lock:
            t = None
            if d.get("id"):
                t = self.db.get("tasks", required(d, "id", 100))
                if not t or d.get("version") != t["version"] or t["status"] != "review":
                    raise ValueError("This preview changed. Review its current version.")
                if not self.trustable(t):
                    raise ValueError("This one can't be trusted from here. Approve it, or set a rule in Settings → Trust.")
                project, kinds, operations = t["project"], self.delivery_kinds(t), [t.get("operation") or "reply"]
            else:
                found = next((h for h in self.context.handoffs()
                              if h["project"] == d.get("project") and h["kind"] == d.get("kind")), None)
                if not found:
                    raise ValueError("This work is no longer ready to hand off.")
                project, kinds, operations = found["project"], {found["kind"]}, found["operations"]
            dry = self.settings()["dry"]
            if dry:
                if d.get("end_dry") is not True:
                    raise ValueError("Dry mode holds every send. Confirm that you want to end it.")
                behind = [p["name"] for p in self.instances.peers() if p.get("trusted")
                          and not ((p.get("info") or {}).get("capacity") or {}).get("trust")]
                if behind:
                    raise ValueError(f"Update MeMyselfAI on {', '.join(behind)} first. "
                                     "Its version could send work you haven't approved.")
            result = self.approve(t["id"], t["version"]) if t else None
            with self.db.atomic():
                # Holds are written before the grant, so a paired instance never sees the grant without them.
                for other in self.db.rows("tasks"):
                    if (other["status"] in {"review", "reviewing"} and (dry or other["project"] == project)
                            and other.get("approved_version") != other["version"] and not self.auto(other)):
                        self.db.put("tasks", {**other, "held_proposal": self.proposal_id(other)})
                for kind in sorted(kinds):
                    key = digest(project, kind)
                    row = self.db.get("rules", key) or dict(id=key, project=project, kind=kind, mode="review")
                    row["operations"] = sorted({*row.get("operations", []), *operations})
                    self.db.put("rules", row)
                if dry:
                    self.db.put("config", {**self.settings(), "dry": False, "auto_repository": False})
                    self.db.log("Settings", "Dry mode off · merges and new issues still ask")
                self.db.log("Trust granted", ", ".join(sorted(kinds)) + " · " + ", ".join(operations), project)
            self.wake.set()
            return result
