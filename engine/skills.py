"""The Markdown workflow and style instructions, and their revisions."""

import os

from store import uid


class Skills:
    def skill(self, kind, body, active, reason="", record=True):
        body = str(body).strip()
        if not body:
            return
        if any((s["kind"], s["body"], s["active"]) == (kind, body, active) for s in self.db.rows("skills")):
            return
        if kind == "workflow" and active:
            self.supersede_workflow()
        s = dict(
            id=uid(),
            kind=kind,
            body=body,
            active=active,
            status="active" if active else "pending",
            at=self.now(),
            reason=reason,
        )
        self.db.put("skills", s)
        self.db.log("Skill applied" if active else "Style review", body + ("\n" + reason if reason else ""))
        if record:
            self.context.learned("learned" if active else "proposed", "skill", s, "agent", reason=reason)

    def supersede_workflow(self):
        for s in self.db.rows("skills"):
            if s["kind"] == "workflow" and s["active"]:
                s.update(active=False, status="superseded")
                self.db.put("skills", s)

    # Decision -> the revision's new status, and the action the learning history records.
    SKILL_DECISIONS = {
        "accept_skill": ("active", "approved"),
        "revert_skill": ("reverted", "reverted"),
        "reject_skill": ("rejected", "declined"),
    }

    def skill_decision(self, op, key, removed=False):
        """Approve, decline or revert a skill revision from Skills & style or the learning history."""
        with self.db.atomic():
            s = self.db.get("skills", key)
            if not s:
                raise ValueError("Select a skill revision.")
            if op in {"accept_skill", "reject_skill"} and (s["kind"] != "style" or s.get("status") != "pending"):
                raise ValueError("Workflow improvements are applied by recovery.")
            if op == "revert_skill":
                self.prepare_revert(s)
            status, action = self.SKILL_DECISIONS[op]
            s.update(active=op == "accept_skill", status=status)
            self.db.put("skills", s)
            self.db.log("Skill " + status, s["body"])
            self.context.learned("removed" if removed else action, "skill", s, "user",
                                 reason="Removed by you" if removed else "")
        self.write_markdown()
        return s

    def prepare_revert(self, s):
        """Only a revision in use can be reverted. The workflow always needs one, so its previous one returns."""
        if not s["active"]:
            raise ValueError("This revision is inactive.")
        if s["kind"] != "workflow":
            return
        older = [r for r in self.db.rows("skills") if r["kind"] == "workflow" and r["at"] < s["at"]]
        if not older:
            raise ValueError("The initial discovery skill has no previous revision.")
        previous = max(older, key=lambda r: r["at"])
        previous.update(active=True, status="active")
        self.db.put("skills", previous)

    def write_markdown(self):
        with self.db.lock:
            path = self.db.root / "skills"
            path.mkdir(exist_ok=True)
            for kind in ("workflow", "style"):
                texts = [s["body"] for s in self.db.rows("skills") if s["kind"] == kind and s["active"]]
                tmp = path / (kind + ".tmp")
                tmp.write_text("\n\n".join(texts), encoding="utf8")
                os.replace(tmp, path / (kind + ".md"))
