"""The executor. Only this module dispatches an external write."""

import time

import bugflow
import connectors
import google_workspace
import mergeflow
import workspace_bridge
from store import uid

from .common import unpromoted


class Delivery:
    def recover(self, t):
        before = {x["id"] for x in self.db.rows("tasks") if not unpromoted(x)}
        end = t["created"]
        start = end - 10800
        gaps = []
        errors = []
        for account in self.db.rows("connections"):
            if account.get("auth_method") in {"gh_account", "slack_workspace"}:
                try:
                    self.sync(account, (start, end))
                except Exception as exc:
                    errors.append(account["label"] + ": " + str(exc))
                    gaps.append(errors[-1])
        for c in self.db.rows("connections"):
            if c.get("auth_method") in {"gh_account", "slack_workspace"} or c.get("unavailable"):
                continue
            try:
                self.sync(c, (start, end))
                gap = connectors.coverage_gap(c)
                if gap:
                    gaps.append(c["label"] + ": " + gap)
            except Exception as exc:
                errors.append(c["label"] + ": " + str(exc))
                gaps.append(errors[-1])
        events = [e for e in self.db.rows("events") if start <= e["raw"]["timestamp"] <= end and not self.scope.matches(e)]
        current = (self.db.root / "skills" / "workflow.md").read_text()
        if not events:
            why = " ".join(errors) or "No source events were available in the three-hour window."
            return {
                **self.decision(t, why + " Which source or example should I use to investigate the miss?"),
                "result": why,
                "recovered": [],
            }
        response = self.infer(
            "improvement",
            dict(
                report=t["body"],
                clarifications=t["feedback"],
                workflow=current,
                examples=[
                    {"title": e["raw"]["title"], "body": e["raw"]["body"][:1000], "previous": e["state"]}
                    for e in events[:40]
                ],
            ),
            t["project"],
            t["id"],
        )
        # Exercise the proposed rule against recent evidence before activating it.
        candidate = next((e for e in events if not e["raw"].get("owned")), events[0])
        trial = self.infer(
            "discovery",
            dict(
                event=candidate["raw"],
                miss_report=t["body"],
                proposed_workflow=response["body"],
                instruction="Classify this example using the proposed workflow.",
            ),
            candidate["project"],
            t["id"],
        )
        self.db.log(
            "Skill replay",
            candidate["raw"]["title"] + " · " + trial["reason"],
            candidate["project"],
            t["id"],
        )
        skipped = next((e for e in events if e["raw"].get("owned")), None)
        if skipped:
            self.db.log(
                "Skill replay",
                "Ownership check preserved: " + skipped["raw"]["title"],
                skipped["project"],
                t["id"],
            )
        # A revision must keep accepting work the user already accepted.
        accepted = [
            e for e in (
                self.db.get("events", x.get("event", ""))
                for x in sorted(self.db.rows("tasks"), key=lambda x: -x["created"])
                if x["status"] == "done" and x.get("event") and x["event"] != candidate["id"]
            )
            if e
        ][:2]
        for example in accepted:
            check = self.infer(
                "discovery",
                dict(
                    event=example["raw"],
                    proposed_workflow=response["body"],
                    instruction="Classify this previously accepted example using the proposed workflow.",
                ),
                example["project"],
                t["id"],
            )
            if not check.get("relevant"):
                failure = f"Rejected accepted example: {example['raw']['title']} · {check.get('reason', '')}"
                self.db.log("Skill check failed", failure, example["project"], t["id"])
                with self.db.atomic():
                    self.db.put("skills", dict(
                        id=uid(), kind="workflow", body=response["body"], active=False,
                        status="failed check", at=self.now(), reason=failure,
                    ))
                return {
                    **self.decision(
                        t,
                        failure + ". The current discovery revision stays active. "
                        "Which behavior should the revision change, and which should it keep?",
                    ),
                    "result": failure,
                    "recovered": [],
                }
            self.db.log("Skill check passed", example["raw"]["title"], example["project"], t["id"])
        with self.db.atomic():
            if self.db.get("tasks", t["id"])["version"] != t["version"]:
                raise ValueError("The investigation changed before activation.")
            if (self.db.root / "skills" / "workflow.md").read_text() != current:
                raise ValueError(
                    "Discovery instructions changed during investigation. Retry with the active revision."
                )
            self.skill("workflow", response["body"], True, response.get("reason", "Recovery report"))
            self.write_markdown()
        for e in events:
            try:
                self.discover(e["id"], t["body"])
            except Exception as exc:
                gaps.append(e["raw"]["title"] + ": " + str(exc))
        found = {x["id"] for x in self.db.rows("tasks") if not unpromoted(x)} - before
        recovered = [e["id"] for e in events if e["id"] in found]
        window = (
            time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(start))
            + " to "
            + time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(end))
        )
        t["recovered"] = recovered
        t["result"] = (
            f"{window} · all projects · {len(events)} events · {len(recovered)} recovered.\n"
            + response.get("reason", "")
        )
        if gaps:
            t["result"] += "\nCoverage gaps:\n" + "\n".join(gaps)
        self.db.log("Recovery complete", t["result"] + "\n" + "\n".join(recovered), t["project"], t["id"])
        update = dict(status="done", result=t["result"], recovered=recovered)
        if errors:
            update.update(
                self.decision(
                    t,
                    "Some sources could not be checked: "
                    + "; ".join(errors)
                    + ". Which access or connection should be restored?",
                )
            )
        return update

    def autosend(self, pair):
        try:
            self.deliver(*pair, automatic=True)
        except ValueError:
            pass

    def approved_send(self, pair):
        """Send a version the user approved on an instance that does not own the task."""
        try:
            self.deliver(*pair, approved_elsewhere=True)
        except ValueError:
            pass

    def approve(self, key, version):
        if self.owns("task:" + key):
            self.deliver(key, version)
            return None
        with self.dispatch_lock, self.db.atomic():
            t = self.db.get("tasks", key)
            if not t or t["version"] != version or t["status"] != "review":
                raise ValueError("This preview changed. Review its current version.")
            self.db.put("tasks", {**t, "approved_version": version})
            owner = self.instances.owner_name("task:" + key)
            self.db.log("Approved", f"Version {version}. {owner} owns this task and sends it.", t["project"], key)
        self.instances.wake.set()
        return {"relayed_to": owner}

    def deliver(self, key, version, automatic=False, approved_elsewhere=False):
        with self.dispatch_lock:
            with self.db.atomic():
                t = self.db.get("tasks", key)
                if not t or t["version"] != version or t["status"] != "review":
                    raise ValueError("This preview changed. Review its current version.")
                if not self.owns("task:" + key):
                    raise ValueError("Another instance owns this task and sends for it.")
                if approved_elsewhere and t.get("approved_version") != version:
                    raise ValueError("This version was not approved.")
                if self.scope.task(t):
                    raise ValueError("This project or repository is ignored.")
                if automatic and not self.auto(t):
                    raise ValueError("This action needs review.")
                if not t["draft"] or not t["account"] or not t["destination"]:
                    raise ValueError("Incomplete action preview.")
                e = self.db.get("events", t.get("event", ""))
                if e and e["raw"].get("owned"):
                    raise ValueError("Someone else owns this work.")
                conn = self.db.get("connections", e["connection"]) if e else None
                if t.get("operation") == "calendar_event":
                    conn = self.db.get("connections", t.get("google", ""))
                elif t.get("operation", "reply") != "reply":
                    conn = self.db.get("connections", t.get("github", ""))
                if self.scope.connection(conn) or self.scope.checkout(t.get("repository") or t.get("worktree")):
                    raise ValueError("This repository is ignored.")
                if (not conn or conn.get("unavailable")) and not t.get("sample"):
                    raise ValueError("Reconnect the source before delivery.")
                t["status"] = "sending"
                # The send intent: survives a crash as status "uncertain" and travels with the task.
                record = self.instances.owner("task:" + key)
                t["send_intent"] = dict(version=version, epoch=record["epoch"] if record else 0,
                                        instance=self.instances.id, at=self.now())
                self.save(
                    t,
                    ("Rule authorized" if automatic else "User confirmed")
                    + f" version {version}\n"
                    + t["draft"],
                )
            milestones = {}
            try:
                if t.get("sample"):
                    receipt = "Local demo receipt " + uid()[:8]
                elif t.get("operation") == "calendar_event":
                    receipt = (
                        workspace_bridge.create_event(self.db.root, conn, t)
                        if conn.get("workspace_profile")
                        else google_workspace.create_event(conn, t)
                    )
                elif t.get("operation", "reply") == "reply":
                    if e["raw"]["account"] != t["account"] or e["raw"]["destination"] != t["destination"]:
                        raise connectors.Rejected(
                            "Source no longer matches the account and destination preview."
                        )
                    if t.get("kind") in {"bug", "bugfix"} and t.get("milestones", {}).get("pr"):
                        github = self.github_for(t, conn)
                        try:
                            url = bugflow.verify_fix(t, github, connectors.github_request)
                        except Exception as exc:
                            raise connectors.Rejected(
                                "Unable to verify the fix before notification: " + str(exc)
                            ) from exc
                        mention = (
                            bugflow.reporter_message(e, url).partition("The fix is ready")[0].strip()
                            if url
                            else ""
                        )
                        if not url or url not in t["draft"] or (mention and mention not in t["draft"]):
                            raise connectors.Rejected(
                                "Reporter notification must include the verified pull request."
                            )
                    receipt = (
                        workspace_bridge.reply(self.db.root, conn, e["raw"], t["draft"])
                        if conn.get("workspace_profile")
                        else connectors.send(conn, e["raw"], t["draft"])
                    )
                elif t.get("operation") == mergeflow.OPERATION:
                    receipt, milestones = mergeflow.merge(
                        t, conn, connectors.github_request, connectors.github_identity
                    )
                else:
                    receipt, milestones = bugflow.send(
                        t, conn, connectors.github_request, connectors.github_identity
                    )
            except Exception as exc:
                with self.db.atomic():
                    t["status"] = "failed" if isinstance(exc, connectors.Rejected) else "uncertain"
                    t["result"] = str(exc)
                    if isinstance(exc, bugflow.IssueClosed):
                        # Nothing was written; the issue no longer needs this fix.
                        t.update(status="closed", result="", reason=str(exc), draft="", decision_id="")
                    if isinstance(exc, bugflow.BaseMoved):
                        # Nothing was written. Prepare a replacement on the new head for fresh approval.
                        t.update(status="queued", due=0, draft="", base_stale=True,
                                 reason="The default branch moved; preparing a replacement fix on its new head")
                    self.save(t, str(exc))
                raise ValueError(f"{t['status']}: {exc}") from exc
            with self.db.atomic():
                self.finish_delivery(t, str(receipt), milestones)
            self.wake.set()

    def finish_delivery(self, t, receipt, milestones):
        if t.get("issue_action"):
            milestones = {}  # not a bug: the filed issue is the task's result, with no further milestones
        event = self.db.get("events", t.get("event", ""))
        connection_id = (
            (event["connection"] if event else "")
            if t.get("operation", "reply") == "reply"
            else t.get("google")
            if t.get("operation") == "calendar_event"
            else t.get("github", "")
        )
        t["receipts"].append(
            dict(
                connection=connection_id,
                operation=t.get("operation", "reply"),
                receipt=receipt,
                text=t["draft"],
                at=self.now(),
            )
        )
        t.setdefault("milestones", {}).update(milestones)
        self.followups(t["id"], t["project"], t["commitments"], t["destination"])
        if milestones or not t.get("complete_after_send", True):
            t.update(status="queued", reason=t.get("next_step") or "Check remaining milestones")
        else:
            t.update(status="done", result=receipt + "\n" + t["draft"])
        t["draft"] = ""
        self.save(t, receipt, connection=connection_id)
