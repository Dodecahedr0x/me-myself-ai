"""Merging open pull requests the user wrote or approved once GitHub reports them ready.

See docs/specs/merge-ready-pull-requests.md. The checks are deterministic; no agent runs.
"""

from connectors import Rejected

OPERATION = "merge pull request"
READY_STATES = {"clean", "has_hooks"}
METHODS = (("allow_merge_commit", "merge", "as a merge commit"),
           ("allow_squash_merge", "squash", "squashed"),
           ("allow_rebase_merge", "rebase", "rebased"))
NOT_READY = {
    "dirty": "it has merge conflicts",
    "blocked": "required checks or reviews are not met",
    "behind": "its branch is behind the base branch",
    "unstable": "some checks are failing",
    "draft": "it is a draft",
}


def pr_url(repo, number):
    return f"https://github.com/{repo}/pull/{number}"


def _approved_by(conn, number, login, head, api):
    reviews = api(conn, "GET", f"pulls/{number}/reviews", {"per_page": 100})
    mine = [r for r in reviews if (r.get("user") or {}).get("login", "").casefold() == login.casefold()
            and r.get("state") in {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}]
    return bool(mine) and mine[-1]["state"] == "APPROVED" and mine[-1].get("commit_id") == head


def _not_open(pr):
    """Why a pull request is not up for merging at all, or an empty string."""
    if pr.get("state") != "open":
        return "Merged on GitHub" if pr.get("merged") else "Closed on GitHub"
    return "Not ready to merge: " + NOT_READY["draft"] if pr.get("draft") else ""


def _not_mergeable(pr):
    """The ("wait", reason) or ("retire", reason) verdict while GitHub does not report it ready, else None."""
    state = pr.get("mergeable_state")
    if state in (None, "unknown") or pr.get("mergeable") is None:
        return "wait", "Waiting for GitHub to calculate mergeability"
    if state not in READY_STATES or pr.get("mergeable") is not True:
        return "retire", "Not ready to merge: " + NOT_READY.get(state, f"GitHub reports it {state}")
    return None


def proposal(conn, number, login, api):
    """Decide whether the account can merge this pull request now.

    Returns ("ready", fields) with the review fields, ("wait", reason) while GitHub is still
    calculating mergeability, or ("retire", reason) when it cannot be merged now."""
    repo = conn["config"]["repository"]
    pr = api(conn, "GET", f"pulls/{number}")
    if pr.get("number") != number:
        raise Rejected("GitHub returned a different pull request.")
    unavailable = _not_open(pr)
    if unavailable:
        return "retire", unavailable
    settings = api(conn, "GET", "")
    permissions = settings.get("permissions") or {}
    if not any(permissions.get(k) for k in ("admin", "maintain", "push")):
        return "retire", "You cannot merge in this repository"
    head = pr["head"]["sha"]
    author = (pr.get("user") or {}).get("login", "")
    if author.casefold() != login.casefold() and not _approved_by(conn, number, login, head, api):
        return "retire", "You have not approved its latest commit"
    verdict = _not_mergeable(pr)
    if verdict:
        return verdict
    method = next(((m, words) for key, m, words in METHODS if settings.get(key, key == "allow_merge_commit")), None)
    if not method:
        return "retire", "The repository allows no merge method"
    base = pr["base"]["ref"]
    title = pr.get("title") or ""
    draft = f"Merge pull request #{number} “{title}” into {base} at commit {head[:7]} {method[1]}."
    return "ready", dict(
        operation=OPERATION,
        account=login,
        destination=pr_url(repo, number),
        url=pr_url(repo, number),
        payload=dict(number=number, sha=head, merge_method=method[0], base=base, title=title),
        draft=draft,
        kind="merge",
        categories=["merge"],
        commitments=[],
        status="review",
        reason="Ready to merge",
    )


def _verify_unchanged(t, conn, api, identity):
    """The account, the pull request and its commit are still the approved ones, and it is ready to merge."""
    p = t["payload"]
    repo, number = conn["config"]["repository"], p["number"]
    try:
        if identity(conn).casefold() != t["account"].casefold() or t["destination"] != pr_url(repo, number):
            raise Rejected("The GitHub account or pull request differs from the approved merge.")
        pr = api(conn, "GET", f"pulls/{number}")
        if pr.get("state") != "open" or pr["head"]["sha"] != p["sha"]:
            raise Rejected("The pull request changed or closed after approval.")
        if pr.get("mergeable_state") not in READY_STATES or pr.get("mergeable") is not True:
            raise Rejected("The pull request is no longer ready to merge.")
    except Rejected:
        raise
    except Exception:
        raise Rejected("Could not verify the GitHub account and pull request before merging.") from None


def merge(t, conn, api, identity):
    """Merge the approved pull request at its pinned commit. Rejected means nothing merged."""
    _verify_unchanged(t, conn, api, identity)
    p = t["payload"]
    number = p["number"]
    try:
        result = api(conn, "PUT", f"pulls/{number}/merge", dict(sha=p["sha"], merge_method=p["merge_method"]))
    except RuntimeError as exc:
        # 409: the head moved; GitHub merged nothing.
        if "HTTP 409" in str(exc):
            raise Rejected("GitHub refused the merge because the branch changed.") from None
        raise
    if result.get("merged") is not True or not result.get("sha"):
        raise RuntimeError("GitHub did not confirm the merge. Check the pull request.")
    return f"{t['destination']} merged as {result['sha'][:7]}", {}
