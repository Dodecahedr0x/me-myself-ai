"""What each inbox row asks, the options it offers, and the one order used by the inbox and the queue.

See docs/specs/inbox-experience.md.
"""

import re

PRIORITIES = ("urgent", "high", "medium", "low")
ASK_LIMIT = 110
# Automatic retries after a failed run, then the task waits in Needs you.
RETRY_DELAYS = (1800, 7200, 28800)
SNOOZE_LIMIT = 366 * 86400
NOTIFY_EVERY = 300
UNDOABLE = ("status", "unread", "snoozed_until", "draft", "question", "answer_choices",
            "question_context", "reason", "priority", "priority_by")


def needs_you(t):
    """A row in Needs you: a decision, a failure, an uncertain delivery or an unread result."""
    return t["status"] in {"review", "question", "failed", "uncertain"} or (
        t["status"] == "done" and bool(t.get("unread")))


def one_line(text, limit=ASK_LIMIT):
    line = next((s.strip() for s in str(text or "").splitlines() if s.strip()), "")
    line = re.sub(r"^[#>*\-\s]+", "", line).strip()
    return line if len(line) <= limit else line[: limit - 1].rsplit(" ", 1)[0] + "…"


def first_sentence(text):
    line = one_line(text, 400)
    cut = re.search(r"[.!?](\s|$)", line)
    return line[: cut.start() + 1] if cut and cut.start() < 160 else line


REPLY_ASK = "Approve this reply to {}?"
OPERATION_ASKS = {
    "close": "Close {} with this comment?",
    "create issue": "Open this issue in {}?",
    "open pull request": "Push this fix and open its pull request in {}?",
    "publish branch": "Publish the fix branch {}?",
    "create pull request": "Open this pull request in {}?",
    "submit PR review": "Post this review on {}?",
    "merge pull request": "Merge {}?",
    "calendar_event": "Add this event to your calendar?",
}


def ask(t):
    """Line one of a row: what the agent needs from the user, under 110 characters."""
    status = t["status"]
    if status == "question" and t.get("checkout_inaccessible"):
        return "Allow access to the checkout folder so the agent can continue."
    if status == "question":
        return one_line(t.get("question")) or "The agent needs an answer."
    if status == "uncertain":
        return one_line("Did this reach " + (t.get("destination") or "its destination") + "? Record what happened.")
    if status == "failed":
        return one_line("Failed: " + first_sentence(t.get("result") or t.get("reason") or "the agent stopped without a message"))
    if t.get("ask"):
        return one_line(t["ask"])
    if status == "review":
        return one_line(OPERATION_ASKS.get(t.get("operation"), REPLY_ASK).format(t.get("destination") or "its thread"))
    if status == "done":
        return one_line("Done: " + t["title"])
    return one_line(t["title"])


def _approvable(t):
    return all(str(t.get(k) or "").strip() for k in ("draft", "account", "destination")) and t.get("version") is not None


TRUST_VERBS = {"reply": "send replies", "close": "close issues and pull requests",
               "create issue": "file issues", "publish branch": "publish branches",
               "open pull request": "push fixes and open their pull requests",
               "create pull request": "open pull requests", "submit PR review": "post reviews",
               "merge pull request": "merge pull requests", "calendar_event": "add calendar events"}


def trustable(t):
    """A proposal whose kind the user may trust from its card. Promises, samples and unreviewed work may not."""
    return (t["status"] == "review" and _approvable(t) and not t.get("sample") and not t.get("commitments")
            and t["version"] not in (t.get("unreviewed_version"), t.get("takeover_version")))


def _option(ident, label, detail, recommended=True):
    return dict(id=ident, kind=ident.split(":")[0], label=label, detail=detail, recommended=recommended)


def _review_options(t, trust):
    out = []
    if _approvable(t):
        out.append(_option("approve", "Approve and send this version", "Sends exactly what is shown, once."))
    if trust:
        verb = TRUST_VERBS.get(t.get("operation") or "reply", "do work")
        out.append(_option("trust", f"Always {verb} like this in {t['project']}",
                           "Sends this one, then later ones without asking.", recommended=False))
    return out


def _question_options(t, _trust):
    if t.get("checkout_inaccessible"):
        return [_option("folder", "Allow folder access", "Grant access, then the agent checks again.")]
    if t.get("repository_question"):
        return [_option("checkout", "Choose the checkout…", "Pick the local folder for this repository.")]
    choices = t.get("answer_choices") or []
    picked = next((i for i, c in enumerate(choices) if c.get("recommended")), None)
    out = [_option(f"answer:{i}", c["label"], c.get("detail", ""), i == picked) for i, c in enumerate(choices)]
    return out + [_option("reply", "Answer in your own words", "", recommended=not choices)]


def _failed_options(_t, _trust):
    return [_option("retry", "Retry", "Start a fresh agent on this task.")]


def _uncertain_options(_t, _trust):
    return [_option("reconcile", "Record what happened",
                    "Check the destination first. Nothing is resent until you do.")]


def _done_options(t, _trust):
    return [_option("seen", "Looks good, mark it done", "")] if t.get("unread") else []


STATUS_OPTIONS = {"review": _review_options, "question": _question_options, "failed": _failed_options,
                  "uncertain": _uncertain_options, "done": _done_options}


def options(t, trust=False):
    """Numbered options for a row. Each has an id the app resolves itself, never text it parses."""
    status = t["status"]
    out = STATUS_OPTIONS[status](t, trust) if status in STATUS_OPTIONS else []
    if status in {"review", "done"}:
        for i, o in enumerate(t.get("agent_options") or []):
            first = not any(x["recommended"] for x in out)
            out.append(_option(f"local:{i}", o["label"], o.get("detail", ""), bool(o.get("recommended")) and first))
    if status in {"review", "question", "failed"}:
        out.append(_option("close", "Close this task", "Stop work and keep its history.", recommended=False))
    return out[:9]


def urgent(t, now):
    # Only the user can put a row under Urgent. An agent's priority orders the queue within a project.
    if (t.get("priority") == "urgent" and t.get("priority_by", "user") in ("user", None)) or t["status"] == "uncertain":
        return True
    return any(0 <= (c.get("due") or 0) - now <= 86400 for c in t.get("commitments") or []
               if isinstance(c, dict))


def project_ranks(projects):
    """Lower is more important. A child project without its own place takes its parent's."""
    by_name = {p["name"]: p for p in projects}

    def rank(name, seen=()):
        p = by_name.get(name)
        if not p or name in seen:
            return 10_000
        if isinstance(p.get("rank"), int):
            return p["rank"]
        return rank(p.get("parent"), (*seen, name)) if p.get("parent") else 10_000

    return {name: rank(name) for name in by_name}


def importance(t, ranks, now):
    """One order: urgent first, then project place, then the user's tag, answers before new work, then age."""
    tag = t.get("priority") if t.get("priority") in PRIORITIES else "medium"
    return (0 if urgent(t, now) else 1, ranks.get(t.get("project"), 10_000), PRIORITIES.index(tag),
            0 if t.get("feedback") else 1, t.get("created", 0))


_MARKER = re.compile(r"^\s*(?:[-*•]|\d{1,3}[.)]|\[[ xX]?\])\s+")


def split_compose(text):
    """A pasted list becomes one task per item; any other text is one task, first line as its title."""
    lines = [line for line in str(text or "").splitlines() if line.strip()]
    if not lines:
        raise ValueError("Type a task, or paste a list.")
    if len(lines) > 1 and all(_MARKER.match(line) for line in lines):
        items = [_MARKER.sub("", line).strip() for line in lines]
        if len(items) > 50:
            raise ValueError("Paste at most 50 tasks at once.")
        return [(item[:1000], "") for item in items if item]
    title, *rest = lines
    return [(title.strip()[:1000], "\n".join(rest).strip())]
