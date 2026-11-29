"""Repository maintenance: close an issue a merged PR solved, merge an approved PR.

The same checks run when a task agent proposes the action and again just before the write.
See docs/specs/repository-maintenance.md.
"""

import re

from connectors import Rejected

CLOSE = "close issue"
MERGE = "merge pull request"
OPERATIONS = (CLOSE, MERGE)
METHODS = ("merge", "squash", "rebase")


def _number(value, name):
    if type(value) is not int or value < 1:
        raise Rejected(f"Give the {name} number.")
    return value


def _references(repo, issue, pr, timeline):
    """Whether a pull request names the issue, or the issue's timeline shows a cross-reference from it."""
    text = (pr.get("title") or "") + "\n" + (pr.get("body") or "")
    url = rf"https://github\.com/{re.escape(repo)}/issues/{issue}(?!\d)"
    if re.search(rf"(?<![\w/])#{issue}(?!\d)", text) or re.search(url, text, re.I):
        return True
    for event in timeline:
        source = (event.get("source") or {}).get("issue") or {}
        if event.get("event") == "cross-referenced" and source.get("number") == pr["number"] \
                and "pull_request" in source and (source.get("repository") or {}).get("full_name", repo).casefold() == repo.casefold():
            return True
    return False


def _timeline(conn, api, issue):
    return api(conn, "GET", f"issues/{issue}/timeline", {"per_page": 100})


def check_close(conn, api, issue, pull):
    """The issue is open and the merged PR in the same repository references it."""
    repo = conn["config"]["repository"]
    issue, pull = _number(issue, "issue"), _number(pull, "pull request")
    row = api(conn, "GET", f"issues/{issue}")
    if "pull_request" in row or row.get("state") != "open":
        raise Rejected(f"#{issue} is not an open issue.")
    pr = api(conn, "GET", f"pulls/{pull}")
    if (pr.get("base", {}).get("repo") or {}).get("full_name", repo).casefold() != repo.casefold():
        raise Rejected(f"#{pull} is not a pull request in {repo}.")
    if not pr.get("merged"):
        raise Rejected(f"#{pull} is not merged.")
    if not _references(repo, issue, pr, _timeline(conn, api, issue)):
        raise Rejected(f"#{pull} does not reference #{issue}.")
    return row, pr


def reviews(conn, api, pull):
    """The latest review from each reviewer, ignoring plain comments."""
    latest = {}
    for review in api(conn, "GET", f"pulls/{pull}/reviews", {"per_page": 100}):
        login = ((review.get("user") or {}).get("login") or "").casefold()
        if login and review.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            latest[login] = review
    return latest


def check_merge(conn, api, pull, sha):
    """Open, not a draft, still at sha, clean on GitHub, approved at sha and nothing requesting changes."""
    pull = _number(pull, "pull request")
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise Rejected("Give the full head commit of the pull request.")
    pr = api(conn, "GET", f"pulls/{pull}")
    if pr.get("state") != "open" or pr.get("merged"):
        raise Rejected(f"#{pull} is not open.")
    if pr.get("draft"):
        raise Rejected(f"#{pull} is a draft.")
    if pr["head"]["sha"] != sha:
        raise Rejected(f"#{pull} has new commits since {sha[:12]}.")
    if pr.get("mergeable") is None:
        raise Rejected("GitHub is still calculating whether this pull request can merge. Try again shortly.")
    if not pr.get("mergeable") or pr.get("mergeable_state") != "clean":
        raise Rejected(f"GitHub reports #{pull} as {pr.get('mergeable_state') or 'not mergeable'}.")
    latest = reviews(conn, api, pull).values()
    if any(r["state"] == "CHANGES_REQUESTED" for r in latest):
        raise Rejected(f"A reviewer requested changes on #{pull}.")
    if not any(r["state"] == "APPROVED" and r.get("commit_id") == sha for r in latest):
        raise Rejected(f"No approving review covers commit {sha[:12]}.")
    return pr


def read(conn, api, number):
    """What a maintenance agent needs to decide, for one issue or pull request in the repository."""
    repo = conn["config"]["repository"]
    number = _number(number, "issue or pull request")
    row = api(conn, "GET", f"issues/{number}")
    out = dict(repository=repo, number=number, title=row.get("title", ""), body=(row.get("body") or "")[:8000],
               state=row.get("state"), is_pull_request="pull_request" in row, url=row.get("html_url", ""))
    if not out["is_pull_request"]:
        pulls = {}
        for event in _timeline(conn, api, number):
            source = (event.get("source") or {}).get("issue") or {}
            if event.get("event") == "cross-referenced" and "pull_request" in source:
                pulls[source["number"]] = dict(
                    number=source["number"], title=source.get("title", ""), state=source.get("state"),
                    merged=bool((source.get("pull_request") or {}).get("merged_at")),
                    repository=(source.get("repository") or {}).get("full_name", ""))
        out["pull_requests"] = list(pulls.values())[:20]
        return out
    pr = api(conn, "GET", f"pulls/{number}")
    text = (pr.get("title") or "") + "\n" + (pr.get("body") or "")
    out.update(
        merged=bool(pr.get("merged")), draft=bool(pr.get("draft")), mergeable=pr.get("mergeable"),
        mergeable_state=pr.get("mergeable_state"), head=pr["head"]["sha"], base=pr["base"].get("ref", ""),
        reviews=[dict(reviewer=login, state=r["state"], commit=r.get("commit_id", ""))
                 for login, r in reviews(conn, api, number).items()],
        references=sorted({int(n) for n in re.findall(r"(?<![\w/])#([1-9]\d*)", text)})[:20],
    )
    return out


def send(t, conn, api, identity):
    """Check again, then write once. Rejected means nothing was written."""
    p, op, repo = t["payload"], t["operation"], conn["config"]["repository"]
    if op not in OPERATIONS:
        raise Rejected("Unknown maintenance operation.")
    try:
        if identity(conn).casefold() != t["account"].casefold():
            raise Rejected("The connected GitHub account differs from the reviewed one.")
        number = p["issue"] if op == CLOSE else p["pull"]
        if t["destination"] != f"{repo}#{number}":
            raise Rejected("The repository changed after review.")
        if op == CLOSE:
            check_close(conn, api, p["issue"], p["pull"])
        else:
            check_merge(conn, api, p["pull"], p["sha"])
            if p.get("method") not in METHODS:
                raise Rejected("Unknown merge method.")
    except Rejected:
        raise
    except Exception:
        raise Rejected("Could not verify the repository state before writing.") from None
    if op == MERGE:
        result = api(conn, "PUT", f"pulls/{p['pull']}/merge", dict(sha=p["sha"], merge_method=p["method"]))
        if not result.get("merged"):
            raise RuntimeError(result.get("message") or "GitHub did not confirm the merge.")
        return f"https://github.com/{repo}/pull/{p['pull']} merged as {result.get('sha', '')}"
    api(conn, "POST", f"issues/{p['issue']}/comments", {"body": t["draft"]})
    result = api(conn, "PATCH", f"issues/{p['issue']}", dict(state="closed", state_reason="completed"))
    if result.get("state") != "closed":
        raise RuntimeError("GitHub did not confirm the issue closed.")
    return result.get("html_url") or f"https://github.com/{repo}/issues/{p['issue']}"
