"""The executor. Only this module dispatches an external write."""

import time

import bugflow
import connectors
import google_workspace
import mergeflow
import workspace_bridge
from store import uid
from prompts import guidance

from .common import unpromoted

# Operations that write to the source item of the task. The others name their own connection.
SOURCE_OPERATIONS = {"reply", "close"}
# Logins that hold several sources. Reading one refreshes the list of its sources.
ACCOUNT_METHODS = {"gh_account", "slack_workspace"}


class Delivery:
    def recover(self, t):
        before = self.promoted_tasks()
        end = t["created"]
        start = end - 10800
        errors, gaps = self.resync_window(start, end)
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
        candidate = self.replay_workflow(t, events, response["body"])
        failure = self.rejected_accepted_example(t, response["body"], candidate["id"])
        if failure:
            return {
                **self.decision(
                    t,
                    failure + ". The current discovery revision stays active. "
                    "Which behavior should the revision change, and which should it keep?",
                ),
                "result": failure,
                "recovered": [],
            }
        self.activate_workflow(t, response, current)
        gaps += self.rediscover(events, t["body"])
        found = self.promoted_tasks() - before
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

    def promoted_tasks(self):
        return {x["id"] for x in self.db.rows("tasks") if not unpromoted(x)}

    def resync_window(self, start, end):
        """Read every source again for a time window. Returns the errors, and all gaps including them."""
        gaps = []
        errors = []

        def failed(source, exc):
            errors.append(source["label"] + ": " + str(exc))
            gaps.append(errors[-1])

        for account in self.db.rows("connections"):
            if account.get("auth_method") in ACCOUNT_METHODS:
                try:
                    self.sync(account, (start, end))
                except Exception as exc:
                    failed(account, exc)
        for c in self.db.rows("connections"):
            if c.get("auth_method") in ACCOUNT_METHODS or c.get("unavailable"):
                continue
            try:
                self.sync(c, (start, end))
                gap = connectors.coverage_gap(c)
                if gap:
                    gaps.append(c["label"] + ": " + gap)
            except Exception as exc:
                failed(c, exc)
        return errors, gaps

    def replay_workflow(self, t, events, workflow):
        """Exercise the proposed rule against recent evidence before activating it. Returns the example used."""
        candidate = next((e for e in events if not e["raw"].get("owned")), events[0])
        trial = self.infer(
            "discovery",
            dict(
                event=candidate["raw"],
                miss_report=t["body"],
                proposed_workflow=workflow,
                instruction=guidance.CLASSIFY,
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
        return candidate

    def rejected_accepted_example(self, t, workflow, candidate_id):
        """A revision must keep accepting work the user already accepted. Records a revision that does not
        and returns why, else an empty string."""
        accepted = [
            e for e in (
                self.db.get("events", x.get("event", ""))
                for x in sorted(self.db.rows("tasks"), key=lambda x: -x["created"])
                if x["status"] == "done" and x.get("event") and x["event"] != candidate_id
            )
            if e
        ][:2]
        for example in accepted:
            check = self.infer(
                "discovery",
                dict(
                    event=example["raw"],
                    proposed_workflow=workflow,
                    instruction=guidance.RECHECK,
                ),
                example["project"],
                t["id"],
            )
            if not check.get("relevant"):
                failure = f"Rejected accepted example: {example['raw']['title']} · {check.get('reason', '')}"
                self.db.log("Skill check failed", failure, example["project"], t["id"])
                with self.db.atomic():
                    self.db.put("skills", dict(
                        id=uid(), kind="workflow", body=workflow, active=False,
                        status="failed check", at=self.now(), reason=failure,
                    ))
                return failure
            self.db.log("Skill check passed", example["raw"]["title"], example["project"], t["id"])
        return ""

    def activate_workflow(self, t, response, current):
        """Make the checked revision active, unless the task or the instructions changed meanwhile."""
        with self.db.atomic():
            if self.db.get("tasks", t["id"])["version"] != t["version"]:
                raise ValueError("The investigation changed before activation.")
            if (self.db.root / "skills" / "workflow.md").read_text() != current:
                raise ValueError(
                    "Discovery instructions changed during investigation. Retry with the active revision."
                )
            self.skill("workflow", response["body"], True, response.get("reason", "Recovery report"))
            self.write_markdown()

    def rediscover(self, events, report):
        """Run discovery on the events again. Returns the ones that could not be read."""
        gaps = []
        for e in events:
            try:
                self.discover(e["id"], report)
            except Exception as exc:
                gaps.append(e["raw"]["title"] + ": " + str(exc))
        return gaps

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
                t = self.authorized_task(key, version, automatic, approved_elsewhere)
                e = self.delivery_event(t)
                conn = self.delivery_connection(t, e)
                self.record_send_intent(t, version, automatic)
            try:
                receipt, milestones = self.dispatch(t, e, conn)
            except Exception as exc:
                self.record_failed_send(t, exc)
                raise ValueError(f"{t['status']}: {exc}") from exc
            with self.db.atomic():
                self.finish_delivery(t, str(receipt), milestones)
            self.wake.set()

    # The checks before a send. All run inside the transaction that records the send intent.
    def authorized_task(self, key, version, automatic, approved_elsewhere):
        """The task, if this exact version may be sent from this instance."""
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
        return t

    def delivery_event(self, t):
        """The source event of a complete preview, if nobody else has taken the work."""
        if not t["draft"] or not t["account"] or not t["destination"]:
            raise ValueError("Incomplete action preview.")
        e = self.db.get("events", t.get("event", ""))
        if e and e["raw"].get("owned"):
            raise ValueError("Someone else owns this work.")
        return e

    @staticmethod
    def delivery_connection_id(t, event):
        """The connection an operation writes through: the source of a reply, else the one the task names."""
        operation = t.get("operation", "reply")
        if operation in SOURCE_OPERATIONS:
            return event["connection"] if event else ""
        if operation == "calendar_event":
            return t.get("google")
        return t.get("github", "")

    def delivery_connection(self, t, e):
        conn = self.db.get("connections", self.delivery_connection_id(t, e))
        if self.scope.connection(conn) or self.scope.checkout(t.get("repository") or t.get("worktree")):
            raise ValueError("This repository is ignored.")
        if (not conn or conn.get("unavailable")) and not t.get("sample"):
            raise ValueError("Reconnect the source before delivery.")
        return conn

    def record_send_intent(self, t, version, automatic):
        t["status"] = "sending"
        # The send intent: survives a crash as status "uncertain" and travels with the task.
        record = self.instances.owner("task:" + t["id"])
        t["send_intent"] = dict(version=version, epoch=record["epoch"] if record else 0,
                                instance=self.instances.id, at=self.now())
        self.save(
            t,
            ("Rule authorized" if automatic else "User confirmed")
            + f" version {version}\n"
            + t["draft"],
        )

    def dispatch(self, t, e, conn):
        """Perform the one external write. Returns its receipt and the milestones it reached."""
        operation = t.get("operation", "reply")
        if t.get("sample"):
            return "Local demo receipt " + uid()[:8], {}
        if operation == "calendar_event":
            if conn.get("workspace_profile"):
                return workspace_bridge.create_event(self.db.root, conn, t), {}
            return google_workspace.create_event(conn, t), {}
        if operation in SOURCE_OPERATIONS:
            return self.write_to_source(t, e, conn), {}
        if operation == mergeflow.OPERATION:
            return mergeflow.merge(t, conn, connectors.github_request, connectors.github_identity)
        return bugflow.send(t, conn, connectors.github_request, connectors.github_identity)

    def write_to_source(self, t, e, conn):
        if e["raw"]["account"] != t["account"] or e["raw"]["destination"] != t["destination"]:
            raise connectors.Rejected(
                "Source no longer matches the account and destination preview."
            )
        if t.get("kind") in {"bug", "bugfix"} and t.get("milestones", {}).get("pr"):
            self.verify_reporter_notice(t, e, conn)
        if conn.get("workspace_profile"):
            return workspace_bridge.reply(self.db.root, conn, e["raw"], t["draft"])
        write = connectors.close if t.get("operation") == "close" else connectors.send
        return write(conn, e["raw"], t["draft"])

    def verify_reporter_notice(self, t, e, conn):
        """Reject a fix notification unless the pull request still holds and the draft names it."""
        github = self.github_for(t, conn)
        try:
            url = bugflow.verify_fix(t, github, connectors.github_request)
        except Exception as exc:
            raise connectors.Rejected(
                "Unable to verify the fix before notification: " + str(exc)
            ) from exc
        mention = bugflow.reporter_mention(e) if url else ""
        if not url or url not in t["draft"] or (mention and mention not in t["draft"]):
            raise connectors.Rejected(
                "Reporter notification must include the verified pull request."
            )

    def record_failed_send(self, t, exc):
        """Only a rejection proves nothing was written. Any other failure leaves the outcome uncertain."""
        with self.db.atomic():
            t["status"] = "failed" if isinstance(exc, connectors.Rejected) else "uncertain"
            t["result"] = str(exc)
            if isinstance(exc, bugflow.PullRequestRefused):
                # The branch is on GitHub, so a retry proposes only its pull request.
                t.update(status="failed", draft="")
                t.setdefault("milestones", {}).update(exc.milestones)
                t["receipts"].append(dict(connection=t.get("github", ""), operation="publish branch",
                                          receipt="refs/heads/" + exc.milestones["branch"], text="", at=self.now()))
            if isinstance(exc, bugflow.IssueClosed):
                # Nothing was written; the issue no longer needs this fix.
                t.update(status="closed", result="", reason=str(exc), draft="", decision_id="")
            if isinstance(exc, bugflow.BaseMoved):
                # Nothing was written. Prepare a replacement on the new head for fresh approval.
                t.update(status="queued", due=0, draft="", base_stale=True,
                         reason="The default branch moved; preparing a replacement fix on its new head")
            self.save(t, str(exc))

    def finish_delivery(self, t, receipt, milestones):
        if t.get("issue_action"):
            milestones = {}  # not a bug: the filed issue is the task's result, with no further milestones
        event = self.db.get("events", t.get("event", ""))
        connection_id = self.delivery_connection_id(t, event)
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
