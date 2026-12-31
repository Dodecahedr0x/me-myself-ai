"""Provider-backed milestones for a reported bug. Every logical write has a preview."""

import difflib
import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

from connectors import Rejected


def repo_name(conn):
    return conn["config"]["repository"]


def issue_number(event, conn):
    if not event:
        return None
    context = event["raw"].get("context", {})
    if (
        context.get("repository", "").casefold() == repo_name(conn).casefold()
        and context.get("is_pull_request") is False
        and isinstance(context.get("number"), int)
    ):
        return context["number"]
    repo = re.escape(repo_name(conn))
    pattern = r"https://github\.com/" + repo + r"/issues/([1-9]\d*)"
    url = event["raw"].get("url", "")
    primary = re.fullmatch(pattern + r"/?(?:#[-\w]+)?", url, re.I)
    if primary:
        return int(primary[1])
    matches = set(re.findall(pattern + r"(?=$|[\s#)>,.])", event["raw"].get("body", ""), re.I))
    if len(matches) > 1:
        raise ValueError("Which linked GitHub issue records this bug?")
    return int(matches.pop()) if matches else None


def action(kind, account, destination, data, preview):
    return dict(
        operation=kind,
        account=account,
        destination=destination,
        payload=data,
        draft=preview,
        categories=["bug", kind],
        status="review",
        commitments=[],
    )


class IssueClosed(Rejected):
    """The bug's issue was closed on GitHub, so the task closes instead of failing."""


def _issue(conn, number, account, api):
    issue = api(conn, "GET", f"issues/{number}")
    if "pull_request" in issue:
        raise Rejected("The linked bug must have an open issue.")
    if issue["state"] != "open":
        how = {"completed": " as completed", "not_planned": " as not planned"}.get(issue.get("state_reason"), "")
        raise IssueClosed(f"Issue #{number} was closed on GitHub{how}, so nothing is left to do here. "
                          "Any edits stay in this task's worktree.")
    owners = {a["login"].casefold() for a in issue.get("assignees", [])}
    return not owners or account.casefold() in owners


class CheckoutAccessError(ValueError):
    pass


class BaseMoved(Rejected):
    """The default branch moved between preparation and approval. Nothing was written; the task prepares a
    replacement proposal on the new head. See "Resuming after the default branch advances" in task-execution.md."""


class PullRequestRefused(RuntimeError):
    """GitHub refused the pull request after its branch was published. Not a Rejected: the branch was written."""

    def __init__(self, branch, milestones, reason):
        super().__init__(f"The branch {branch} is published, but GitHub refused its pull request: {reason}")
        self.milestones = milestones


CONFLICT_MARKER = re.compile(r"(?m)^(?:<{7}|>{7})(?: |$)")


def _git(worktree, *args):
    result = subprocess.run(
        ["git", "--literal-pathspecs", "-C", worktree, *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        timeout=15,
    )
    if result.returncode:
        if any(message in result.stderr.lower() for message in
               (b"permission denied", b"operation not permitted", b"cannot change to")):
            raise CheckoutAccessError(f"Git cannot access {worktree}. Check that the folder exists and allow MeMyselfAI to access it, then retry.")
        raise Rejected("Could not verify the local worktree and its origin.")
    return result.stdout


def _github_repository(origin):
    match = re.fullmatch(
        r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
        r"([\w.-]+/[\w.-]+?)(?:\.git)?/?",
        origin,
        re.I | re.ASCII,
    )
    return match[1].casefold() if match else ""


def checkout_repository(path, *, report_access=False):
    if not path:
        return ""
    try:
        origin = _git(path, "remote", "get-url", "origin").decode().strip()
    except CheckoutAccessError:
        if report_access:
            raise
        return ""
    except (OSError, subprocess.TimeoutExpired) as exc:
        if report_access:
            raise CheckoutAccessError(f"Git could not read the registered checkout at {path}. Check Git and allow any pending macOS folder access request, then retry.") from exc
        return ""
    except (Rejected, UnicodeError):
        return ""
    return _github_repository(origin)


def _is_checkout(folder, excluded):
    return (not folder.is_symlink() and not excluded(folder)
            and (folder / ".git").exists() and not (folder / ".git").is_symlink())


def _project_folders(folder):
    """The subfolders that may hold projects, skipping hidden, generated and packaged ones. A checkout has none."""
    if (folder / ".git").exists():
        return
    with os.scandir(folder) as entries:
        for entry in entries:
            if (not entry.name.startswith(".") and entry.name not in {"node_modules", "vendor", "target", "build"}
                    and not entry.name.endswith((".app", ".bundle", ".photoslibrary"))
                    and entry.is_dir(follow_symlinks=False)):
                yield Path(entry.path)


def checkout_folders(name, roots, excluded):
    """Probe exact folder names in up to three levels of local project collections."""
    if not re.fullmatch(r"[\w.-]+", name, re.ASCII) or name in {".", ".."}:
        return []
    pending = [(Path(path), 0) for path in roots]
    seen, found = set(), set()
    for folder, depth in pending:  # grows while it is read
        if folder in seen or folder.is_symlink() or excluded(folder):
            continue
        seen.add(folder)
        if len(seen) > 4096:
            break
        try:
            checkout = folder if folder.name.casefold() == name.casefold() else folder / name
            if _is_checkout(checkout, excluded):
                found.add(str(checkout))
            for path in _project_folders(folder) if depth < 2 else ():
                if len(pending) < 4096:
                    pending.append((path, depth + 1))
        except OSError:
            continue
    return sorted(found)


def _remote_base(conn, api):
    info = api(conn, "GET", "")
    if info["full_name"].casefold() != repo_name(conn).casefold():
        raise Rejected("GitHub returned a different repository.")
    base = info["default_branch"]
    sha = api(conn, "GET", "git/ref/heads/" + base)["object"]["sha"]
    return base, sha


def _newer_changes(conn, api, head, sha):
    """The compare status, changed files and every path they touch, renames included."""
    try:
        diff = api(conn, "GET", f"compare/{head}...{sha}")
        status, changed = diff["status"], diff.get("files") or []
        touched = {f["filename"] for f in changed} | {f["previous_filename"] for f in changed if f.get("previous_filename")}
    except Exception:
        raise Rejected("The worktree does not start at a published revision of the default branch.") from None
    return status, changed, touched


def _overlaps(path, edited):
    """The path is an edited one, or one of them is a folder holding the other."""
    return path in edited or any(path.startswith(e + "/") or e.startswith(path + "/") for e in edited)


def _check_moved_base(conn, api, head, sha, files):
    """Allow a fix prepared on an older default branch revision only when the
    newer commits leave every edited path untouched, since edits carry full contents."""
    status, changed, touched = _newer_changes(conn, api, head, sha)
    if status != "ahead" or len(changed) >= 300:
        raise Rejected("The worktree does not start at a published revision of the default branch.")
    edited = {f["path"] for f in files}
    clash = sorted(p for p in touched if _overlaps(p, edited))
    if clash:
        raise BaseMoved("The default branch changed files this fix edits since the task started: "
                       + ", ".join(clash[:5]) + ". Retry once the folder has fetched the new default branch, "
                       "so the task can move its edits onto it.")


DIFF_LINES = 400  # per file; the full proposed content stays in the preview beside it


def _file_diff(worktree, head, item, tracked):
    """A unified diff of one proposed replacement against the file at the base revision."""
    path = item["path"]
    entry = dict(path=path, mode=item["mode"], status="modified" if tracked else "added",
                 additions=0, deletions=0, diff=[], truncated=False)
    before = ""
    if tracked:
        try:
            before = _git(worktree, "cat-file", "blob", f"{head}:{path}").decode()
        except UnicodeDecodeError:
            return dict(entry, status="binary")
    lines = []
    split = lambda text: re.findall(r"[^\n]*\n|[^\n]+", text)  # Git's lines end only at \n
    for line in difflib.unified_diff(split(before), split(item["content"]),
                                     "a/" + path if tracked else "/dev/null", "b/" + path):
        lines += [line[:-1]] if line.endswith("\n") else [line, "\\ No newline at end of file"]
    body = lines[2:]
    entry["additions"] = sum(line.startswith("+") for line in body)
    entry["deletions"] = sum(line.startswith("-") for line in body)
    if not lines:
        entry["status"] = "unchanged"
    entry["truncated"] = len(body) > DIFF_LINES
    entry["diff"] = lines[:2 + DIFF_LINES]
    return entry


def _check_edits_base(files, changes_base, head):
    if files and not changes_base:
        raise Rejected("The saved edits do not record the revision they were written against. Retry so the task "
                       "records it.")
    if files and changes_base != head:
        raise Rejected("The saved edits were written against " + changes_base[:12] + ", not the task clone's "
                       + head[:12] + ". Retry so the task moves them onto its current revision.")


def _check_publishable(files):
    if not files:
        raise ValueError("A proposed fix is required before publishing a branch.")
    marked = [f["path"] for f in files if CONFLICT_MARKER.search(f["content"])]
    if marked:
        raise Rejected("Unresolved merge conflict markers remain in " + ", ".join(marked[:5]) + ".")


def _tracked_modes(worktree, head, files):
    """Git's file mode for each tracked entry at or below the edited paths."""
    tracked = _git(worktree, "ls-tree", "-rz", head, "--", *(f["path"] for f in files))
    modes = {}
    for entry in tracked.split(b"\0"):
        if entry:
            metadata, path = entry.split(b"\t", 1)
            modes[path.decode()] = metadata.split()[0].decode()
    return modes


def _with_modes(files, modes):
    prepared = []
    for edit in files:
        path = edit["path"]
        mode = modes.get(path, "100644")
        if mode not in {"100644", "100755"} or any(k.startswith(path + "/") for k in modes):
            raise Rejected("A proposed edit replaces a directory or a non-regular Git entry.")
        prepared.append(dict(path=path, mode=mode, content=edit["content"]))
    return prepared


def _branch_data(t, conn, api, number):
    repo = repo_name(conn)
    origin = _git(t["worktree"], "remote", "get-url", "origin").decode().strip()
    if _github_repository(origin) != repo.casefold():
        raise Rejected("The worktree origin differs from the configured GitHub repository.")
    base, sha = _remote_base(conn, api)
    head = _git(t["worktree"], "rev-parse", "HEAD").decode().strip()
    files = t.get("changes", [])
    _check_edits_base(files, t.get("changes_base"), head)
    if head != sha:
        _check_moved_base(conn, api, head, sha, files)
    _check_publishable(files)
    # The worktree's own HEAD: the newer base may be absent locally, and the
    # edited paths are identical in both when the base moved.
    modes = _tracked_modes(t["worktree"], head, files)
    prepared = _with_modes(files, modes)
    # Diffed against the worktree's HEAD: when the base moved, the edited paths are identical at both.
    diffs = [_file_diff(t["worktree"], head, item, item["path"] in modes) for item in prepared]
    return diffs, dict(
        files=prepared,
        sha=sha,
        branch="memyselfai/fix-" + t["id"][:12],
        base=base,
        issue=number,
        message=t["title"],
    )


def _check_issue_open(conn, m, api):
    issue = api(conn, "GET", f"issues/{m['issue']}")
    if issue["state"] != "open" or "pull_request" in issue:
        raise Rejected("The bug issue is no longer open.")
    owners = {a["login"].casefold() for a in issue.get("assignees", [])}
    if owners and m.get("github_account", "").casefold() not in owners:
        raise Rejected("Another person is assigned to the bug.")


def _check_pull_branches(pr, m, repo):
    for side, branch in (("head", m["branch"]), ("base", m["base"])):
        ref = pr[side]
        if (
            ref["ref"] != branch
            or (ref.get("repo") or {}).get("full_name", "").casefold() != repo.casefold()
        ):
            raise Rejected("The pull request branches differ from the reviewed fix.")


def verify_fix(t, conn, api):
    """Return the canonical URL only for an open, linked and mergeable approved fix."""
    m = t["milestones"]
    repo = repo_name(conn)
    if m.get("repository", repo).casefold() != repo.casefold():
        raise Rejected("The configured repository changed.")
    _check_issue_open(conn, m, api)
    pr = api(conn, "GET", f"pulls/{m['pr']}")
    if pr.get("state") != "open" or pr.get("mergeable") is False:
        raise Rejected("The linked PR is closed or has conflicts.")
    _check_pull_branches(pr, m, repo)
    if not m.get("revision") or pr["head"]["sha"] != m["revision"]:
        raise Rejected("The pull request no longer contains the reviewed revision.")
    if not _links_issue(pr.get("body"), m["issue"]):
        raise Rejected("The PR no longer links the original issue.")
    url = f"https://github.com/{repo}/pull/{m['pr']}"
    if pr["html_url"].casefold() != url.casefold():
        raise Rejected("The pull request URL differs from the configured repository.")
    return pr["html_url"] if pr.get("mergeable") is True else None


def reconcile_branch(t, conn, api):
    """Recover an uncertain ref write only if its parent and full tree match the preview."""
    p, repo = t["payload"], repo_name(conn)
    if t["destination"] != _destination(t, conn):
        raise Rejected("The repository differs from the reviewed destination.")
    sha = api(conn, "GET", "git/ref/heads/" + p["branch"])["object"]["sha"]
    revision = api(conn, "GET", "git/commits/" + sha)
    if [item["sha"] for item in revision["parents"]] != [p["sha"]] or revision["message"] != p["message"]:
        raise Rejected("The remote branch commit differs from the reviewed commit.")
    base = api(conn, "GET", "git/commits/" + p["sha"])

    def entries(tree):
        result = api(conn, "GET", "git/trees/" + tree, {"recursive": "1"})
        if result.get("truncated"):
            raise Rejected("GitHub truncated the tree needed for verification.")
        return {
            item["path"]: (item["mode"], item["sha"]) for item in result["tree"] if item["type"] != "tree"
        }

    expected = entries(base["tree"]["sha"])
    for item in p["files"]:
        content = item["content"].encode()
        blob = hashlib.sha1(f"blob {len(content)}\0".encode() + content).hexdigest()
        expected[item["path"]] = (item["mode"], blob)
    if entries(revision["tree"]["sha"]) != expected:
        raise Rejected("The published files differ from the reviewed branch.")
    return dict(
        branch=p["branch"],
        base=p["base"],
        issue=p["issue"],
        revision=sha,
        repository=repo,
        github_account=t["account"],
    )


def reporter_mention(event):
    """How the source addresses the person who reported the bug; empty when it has no mentions."""
    raw = event["raw"]
    context = raw["context"]
    author = context.get("author", "")
    mention = ""
    if "repository" in context:
        if not re.fullmatch(r"[A-Za-z0-9_-]+(?:\[bot\])?", author):
            raise Rejected("The original GitHub reporter could not be identified.")
        mention = "@" + author
    if "channel" in context:
        if not re.fullmatch(r"[UW][A-Z0-9]+", author):
            raise Rejected("The original Slack reporter could not be identified.")
        mention = "<@" + author + ">"
    return mention


def reporter_message(event, url):
    mention = reporter_mention(event)
    return (mention + " " if mention else "") + "The fix is ready for review: " + url


def verification(ran, unverified=()):
    """The pull request's Verification section: the commands the app ran for this fix with their exit codes,
    as the app observed them, and the checks the agent could not run anywhere it could reach.
    See "Checks this machine cannot run" in task-execution.md."""
    lines = ["", "", "## Verification", ""]
    for r in ran or []:
        status = "timed out" if r.get("timed_out") else f"exit {r.get('exit_code')}"
        command = " ".join(str(r.get("command", "")).split()).replace("`", "'")
        lines.append(f"- `{command}` on {r.get('platform', 'the agent machine')}: {status}")
    if not ran:
        lines.append("- The agent ran no commands while preparing this fix.")
    if unverified:
        lines += ["", "Not verified yet:", ""] + ["- " + " ".join(str(item).split()) for item in unverified]
    lines += ["", "Recorded by MeMyselfAI."]
    return "\n".join(lines)


def _pull_request(t, head, base, number):
    return dict(
        head=head, base=base, title=t["title"],
        body=f"Fixes #{number}\n\n" + t["result"] + verification(t.get("verification"), t.get("unverified") or ()),
    )


def prepare(t, event, conn, api, identity):
    repo, account = repo_name(conn), identity(conn)
    m = t.get("milestones", {})
    if m.get("repository", repo).casefold() != repo.casefold():
        raise Rejected("The repository for this bug has changed.")
    number = m.get("issue") or issue_number(event, conn)
    if not number:
        data = dict(title=t["title"], body=t["body"])
        return action("create issue", account, repo, data, t["title"] + "\n\n" + t["body"])
    if not _issue(conn, number, account, api):
        return dict(status="skipped", reason="Another person is assigned to this issue.")
    if not m.get("branch"):
        # One approval publishes the fix branch and opens its pull request.
        diffs, data = _branch_data(t, conn, api, number)
        data["pull_request"] = _pull_request(t, data["branch"], data["base"], number)
        preview = json.dumps(dict(data, repository=repo, diffs=diffs), indent=2, ensure_ascii=False)
        return action("open pull request", account, repo, data, preview)
    if not m.get("pr"):
        # The branch is already on GitHub: an earlier build published it alone, or GitHub refused its pull request.
        data = _pull_request(t, m["branch"], m["base"], number)
        return action(
            "create pull request", account, repo, data, json.dumps(data, indent=2, ensure_ascii=False)
        )
    if verify_fix(t, conn, api) is None:
        return dict(
            status="scheduled", due=time.time() + 45, reason="Waiting for GitHub to calculate mergeability"
        )
    return None


def _complete_patch(item):
    """A changed file's text patch, checked against GitHub's own line counts."""
    diff = item.get("patch") or ""
    lines = diff.splitlines()
    if (not diff or sum(line.startswith("+") for line in lines) != item["additions"]
            or sum(line.startswith("-") for line in lines) != item["deletions"]):
        raise Rejected("The full text patch is unavailable for " + item["filename"])
    return {"file": item["filename"], "status": item["status"], "patch": diff}


def review_patch(t, conn, api):
    """Read a complete text patch at one base and head for the review agent."""
    m = t["milestones"]
    endpoint = f"pulls/{m['pr']}"
    pr = api(conn, "GET", endpoint)
    count = pr.get("changed_files", 0)
    base = pr["base"].get("sha")
    if pr["head"]["sha"] != m["revision"] or not base or not 0 < count <= 100:
        raise Rejected("The PR revision or complete set of changed files is unavailable for review.")
    files = api(conn, "GET", endpoint + "/files", {"per_page": 100})
    if len(files) != count:
        raise Rejected("GitHub returned an incomplete list of changed files.")
    patch = [_complete_patch(item) for item in files]
    if len(json.dumps(patch).encode()) > 96 * 1024:
        raise Rejected("The patch exceeds the reviewer's context limit.")
    current = api(conn, "GET", endpoint)
    if current["head"]["sha"] != m["revision"] or current["base"]["sha"] != base:
        raise Rejected("The pull request changed while its patch was being read.")
    return patch, base


def review_receipt(t, result):
    review_id = result.get("id")
    expected = f"{t['destination']}#pullrequestreview-{review_id}"
    if (type(review_id) is not int or review_id < 1 or result.get("html_url") != expected
            or result.get("commit_id") != t["payload"]["commit_id"] or result.get("state") != "COMMENTED"
            or result.get("body") != t["draft"]
            or (result.get("user") or {}).get("login", "").casefold() != t["account"].casefold()):
        raise ValueError("Verify whether GitHub recorded the approved review on this commit.")
    return expected


def _check_branch_base(t, p, conn, api):
    """The default branch is still at the reviewed commit. Returns that commit, whose tree the new one extends."""
    if _remote_base(conn, api) != (p["base"], p["sha"]):
        raise BaseMoved("The default branch changed after preparation.")
    return api(conn, "GET", f"git/commits/{p['sha']}")


def _links_issue(body, number):
    return re.search(r"(?im)^fixes\s+#" + str(number) + r"\s*$", body or "")


def _check_fix(t, p, conn, api):
    """The branch and its pull request belong together, and the branch is new or exactly the reviewed one.

    Returns the milestones of a branch that an earlier attempt already published, and the base commit of a new one.
    """
    pr = p["pull_request"]
    if (pr["head"], pr["base"]) != (p["branch"], p["base"]) or not _links_issue(pr["body"], p["issue"]):
        raise Rejected("The pull request differs from the reviewed branch and issue.")
    refs = api(conn, "GET", "git/matching-refs/heads/" + p["branch"])
    if any(ref["ref"] == "refs/heads/" + p["branch"] for ref in refs):
        return reconcile_branch(t, conn, api), None
    return None, _check_branch_base(t, p, conn, api)


def _check_published_branch(t, p, conn, api):
    m = t.get("milestones", {})
    ref = api(conn, "GET", "git/ref/heads/" + p["head"])
    if not m.get("revision") or ref["object"]["sha"] != m["revision"]:
        raise Rejected("The published fix branch changed after review.")


def _check_reviewed_pull(t, p, conn, api):
    m = t["milestones"]
    if (verify_fix(t, conn, api) != _destination(t, conn) or p.get("event") != "COMMENT"
            or p.get("body") != t["draft"] or p.get("commit_id") != m["revision"]):
        raise Rejected("The reviewed patch or comment differs from the approved preview.")
    current = api(conn, "GET", f"pulls/{m['pr']}")
    if current["head"]["sha"] != m["revision"] or current["base"]["sha"] != t["review_base"]:
        raise Rejected("The pull request changed after review preparation.")


def _create_issue(t, p, conn, api, _):
    result = api(conn, "POST", "issues", p)
    return result["html_url"], dict(issue=result["number"], repository=repo_name(conn))


def _publish_branch(t, p, conn, api, commit):
    entries = [dict(f, type="blob") for f in p["files"]]
    tree = api(conn, "POST", "git/trees", {"base_tree": commit["tree"]["sha"], "tree": entries})
    revision = api(
        conn,
        "POST",
        "git/commits",
        {"message": p["message"], "tree": tree["sha"], "parents": [p["sha"]]},
    )
    ref = api(conn, "POST", "git/refs", {"ref": "refs/heads/" + p["branch"], "sha": revision["sha"]})
    return ref["ref"], dict(
        branch=p["branch"],
        base=p["base"],
        issue=p["issue"],
        revision=revision["sha"],
        repository=repo_name(conn),
        github_account=t["account"],
    )


def _create_pull_request(t, p, conn, api, _):
    result = api(conn, "POST", "pulls", p)
    return result["html_url"], dict(pr=result["number"], url=result["html_url"], repository=repo_name(conn))


def _open_pull_request(t, p, conn, api, checked):
    published, commit = checked
    if not published:
        _, published = _publish_branch(t, p, conn, api, commit)
    try:
        receipt, opened = _create_pull_request(t, p["pull_request"], conn, api, None)
    except Rejected as exc:
        raise PullRequestRefused(p["branch"], published, exc) from exc
    return receipt, {**published, **opened}


def _submit_review(t, p, conn, api, _):
    result = api(conn, "POST", f"pulls/{t['milestones']['pr']}/reviews", p)
    return review_receipt(t, result), {}


# Each write's own check that nothing changed since the preview, and the write. The write receives what the
# check returned.
_WRITES = {
    "create issue": (None, _create_issue),
    "open pull request": (_check_fix, _open_pull_request),
    # Proposals of earlier builds, which published the branch alone.
    "publish branch": (_check_branch_base, _publish_branch),
    "create pull request": (_check_published_branch, _create_pull_request),
    "submit PR review": (_check_reviewed_pull, _submit_review),
}


def _destination(t, conn):
    """Where this operation writes, as the preview named it."""
    repo = repo_name(conn)
    if t["operation"] == "publish branch":
        return repo + "/" + t["payload"]["branch"]
    if t["operation"] == "submit PR review":
        return f"https://github.com/{repo}/pull/{t['milestones']['pr']}"
    return repo


def _check_authority(t, p, conn, api, identity, target):
    """The account, destination, repository and issue are still the approved ones."""
    repo = repo_name(conn)
    if identity(conn).casefold() != t["account"].casefold() or t["destination"] != target:
        raise Rejected("The authorized GitHub account or repository has changed.")
    m = t.get("milestones", {})
    if m.get("repository", repo).casefold() != repo.casefold():
        raise Rejected("The configured repository changed.")
    if t["operation"] != "create issue" and not _issue(conn, p.get("issue") or m["issue"], t["account"], api):
        raise Rejected("Another person is assigned to this issue.")


def send(t, conn, api, identity):
    """Execute one approved write. Rejected means nothing was written."""
    p, op = t["payload"], t["operation"]
    if op not in _WRITES:
        raise Rejected("Unknown GitHub operation.")
    check, write = _WRITES[op]
    target = _destination(t, conn)
    try:
        _check_authority(t, p, conn, api, identity, target)
        checked = check(t, p, conn, api) if check else None
    except Rejected:
        raise
    except Exception:
        raise Rejected("Could not verify the GitHub account, issue and branch before delivery.") from None
    return write(t, p, conn, api, checked)
