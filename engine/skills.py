"""The Markdown workflow and style instructions, and their revisions."""

import os

from store import uid


class Skills:
    def skill(self, kind, body, active, reason="", record=True):
        body = str(body).strip()
        if not body:
            return
        if any(
            s["kind"] == kind and s["body"] == body and s["active"] == active for s in self.db.rows("skills")
        ):
            return
        if kind == "workflow" and active:
            for s in self.db.rows("skills"):
                if s["kind"] == kind and s["active"]:
                    s.update(active=False, status="superseded")
                    self.db.put("skills", s)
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

    def skill_decision(self, op, key, removed=False):
        """Approve, decline or revert a skill revision from Skills & style or the learning history."""
        with self.db.atomic():
            s = self.db.get("skills", key)
            if not s:
                raise ValueError("Select a skill revision.")
            if op in {"accept_skill", "reject_skill"} and (s["kind"] != "style" or s.get("status") != "pending"):
                raise ValueError("Workflow improvements are applied by recovery.")
            if op == "revert_skill" and not s["active"]:
                raise ValueError("This revision is inactive.")
            if op == "revert_skill" and s["kind"] == "workflow":
                older = [r for r in self.db.rows("skills") if r["kind"] == "workflow" and r["at"] < s["at"]]
                if not older:
                    raise ValueError("The initial discovery skill has no previous revision.")
                prev = max(older, key=lambda x: x["at"])
                prev.update(active=True, status="active")
                self.db.put("skills", prev)
            s["active"] = op == "accept_skill"
            s["status"] = {"accept_skill": "active", "revert_skill": "reverted", "reject_skill": "rejected"}[op]
            self.db.put("skills", s)
            self.db.log("Skill " + s["status"], s["body"])
            action = "removed" if removed else {"accept_skill": "approved", "revert_skill": "reverted",
                                                "reject_skill": "declined"}[op]
            self.context.learned(action, "skill", s, "user", reason="Removed by you" if removed else "")
        self.write_markdown()
        return s

    def write_markdown(self):
        with self.db.lock:
            path = self.db.root / "skills"
            path.mkdir(exist_ok=True)
            for kind in ("workflow", "style"):
                texts = [s["body"] for s in self.db.rows("skills") if s["kind"] == kind and s["active"]]
                tmp = path / (kind + ".tmp")
                tmp.write_text("\n\n".join(texts), encoding="utf8")
                os.replace(tmp, path / (kind + ".md"))
