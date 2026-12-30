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
        what = t.get("operation") or "reply"
        return one_line(f"Approve this {what}" + (f" to {t['destination']}" if t.get("destination") else "") + "?")
    if status == "done":
        return one_line("Done: " + t["title"])
    return one_line(t["title"])


def _approvable(t):
    return all(str(t.get(k) or "").strip() for k in ("draft", "account", "destination")) and t.get("version") is not None


TRUST_VERBS = {"reply": "send replies", "create issue": "file issues", "publish branch": "publish branches",
               "create pull request": "open pull requests", "submit PR review": "post reviews",
               "merge pull request": "merge pull requests", "calendar_event": "add calendar events"}


def trustable(t):
    """A proposal whose kind the user may trust from its card. Promises, samples and unreviewed work may not."""
    return (t["status"] == "review" and _approvable(t) and not t.get("sample") and not t.get("commitments")
            and t["version"] not in (t.get("unreviewed_version"), t.get("takeover_version")))


def options(t, trust=False):
    """Numbered options for a row. Each has an id the app resolves itself, never text it parses."""
    status = t["status"]
    out = []
    if status == "review":
        if _approvable(t):
            out.append(dict(id="approve", kind="approve", label="Approve and send this version",
                            detail="Sends exactly what is shown, once.", recommended=True))
        if trust:
            verb = TRUST_VERBS.get(t.get("operation") or "reply", "do work")
            out.append(dict(id="trust", kind="trust", label=f"Always {verb} like this in {t['project']}",
                            detail="Sends this one, then later ones without asking.", recommended=False))
    elif status == "question" and t.get("checkout_inaccessible"):
        out.append(dict(id="folder", kind="folder", label="Allow folder access",
                        detail="Grant access, then the agent checks again.", recommended=True))
    elif status == "question" and t.get("repository_question"):
        out.append(dict(id="checkout", kind="checkout", label="Choose the checkout…",
                        detail="Pick the local folder for this repository.", recommended=True))
    elif status == "question":
        choices = t.get("answer_choices") or []
        picked = next((i for i, c in enumerate(choices) if c.get("recommended")), None)
        for i, c in enumerate(choices):
            out.append(dict(id=f"answer:{i}", kind="answer", label=c["label"], detail=c.get("detail", ""),
                            recommended=i == picked))
        out.append(dict(id="reply", kind="reply", label="Answer in your own words",
                        detail="", recommended=not choices))
    elif status == "failed":
        out.append(dict(id="retry", kind="retry", label="Retry", detail="Start a fresh agent on this task.",
                        recommended=True))
    elif status == "uncertain":
        out.append(dict(id="reconcile", kind="reconcile", label="Record what happened",
                        detail="Check the destination first. Nothing is resent until you do.", recommended=True))
    elif status == "done" and t.get("unread"):
        out.append(dict(id="seen", kind="seen", label="Looks good, mark it done", detail="", recommended=True))
    if status in {"review", "done"}:
        for i, o in enumerate(t.get("agent_options") or []):
            out.append(dict(id=f"local:{i}", kind="local", label=o["label"], detail=o.get("detail", ""),
                            recommended=bool(o.get("recommended")) and not any(x["recommended"] for x in out)))
    if status in {"review", "question", "failed"}:
        out.append(dict(id="close", kind="close", label="Close this task",
                        detail="Stop work and keep its history.", recommended=False))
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
