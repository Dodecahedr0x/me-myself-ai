"""Moving a task's worktree between instances. See "Worktree handoff" in docs/specs/instances-and-sync.md."""

import base64
import os
from pathlib import Path
import re
import subprocess
import tempfile

import worker

from .errors import WorkerError
from .git import _git, _network_env, checkout_remote
from .worktrees import _check_worktree, check_checkout_root, prepare_worktree


MAX_BUNDLE = 4 * 1024 * 1024


def _published_base(root, branch):
    """Where the branch left the first remote branch it shares history with, or an empty string."""
    for ref in os.fsdecode(_git(root, "for-each-ref", "--format=%(objectname)", "refs/remotes")).split():
        try:
            return os.fsdecode(_git(root, "merge-base", branch, ref)).strip()
        except WorkerError:
            continue
    return ""


def _created_from(root, branch):
    # A private clone has no remote branches. The commit it was created from is in the
    # source checkout, so the receiving checkout usually has it too.
    first = os.fsdecode(_git(root, "rev-list", "--max-parents=0", "--first-parent", branch)).split()
    log = os.fsdecode(_git(root, "reflog", "show", "--format=%H", branch)).split()
    return log[-1] if log and log[-1] not in first else ""


def _bundle_base(root, branch):
    """The commit the receiving checkout should already have, or an empty string to bundle the full history."""
    base = _published_base(root, branch) or _created_from(root, branch)
    if base and base == os.fsdecode(_git(root, "rev-parse", branch)).strip():
        # Git leaves a ref out of a bundle when its tip is excluded, so step back one commit.
        try:
            base = os.fsdecode(_git(root, "rev-parse", "--verify", "--quiet", base + "^")).strip()
        except WorkerError:
            base = ""
    return base


def export_worktree(worktree, task_id):
    """Snapshot a task worktree, untracked files included, as a bundle. The user's index is untouched."""
    root = _check_worktree(worktree, expected_branch="memyselfai/task-" + task_id)
    branch = "memyselfai/task-" + task_id
    with tempfile.TemporaryDirectory() as tmp:
        index = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
        _git(root, "read-tree", "HEAD", env=index)
        _git(root, "add", "-A", env=index)
        tree = os.fsdecode(_git(root, "write-tree", env=index)).strip()
        snapshot = os.fsdecode(_git(root, "commit-tree", tree, "-p", "HEAD", "-m", "Worktree snapshot")).strip()
        _git(root, "update-ref", "refs/memyselfai/snapshot-" + task_id, snapshot)
        base = _bundle_base(root, branch)
        bundle = Path(tmp) / "task.bundle"
        _git(root, "bundle", "create", str(bundle), branch, "refs/memyselfai/snapshot-" + task_id,
             *(["--not", base] if base else []))
        data = bundle.read_bytes()
    if len(data) > MAX_BUNDLE:
        raise WorkerError("The task's worktree is too large to hand over.")
    try:
        pull = os.fsdecode(_git(Path(worktree), "config", "--get", "memyselfai.pull")).strip()
    except WorkerError:
        pull = ""
    return dict(bundle=base64.b64encode(data).decode(), base=base, snapshot=snapshot, size=len(data),
                **({"pull": int(pull)} if pull.isdigit() else {}))


def import_worktree(repo, root, task_id, package, token=None):
    """Recreate a handed-over task as this instance's private clone of its checkout, with its uncommitted edits.

    Nothing is written to the user's checkout: the clone takes the checkout's history, then the bundle.
    """
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,119}", task_id):
        raise WorkerError("Invalid worktree task identifier.")
    repo = check_checkout_root(repo)
    branch = "memyselfai/task-" + task_id
    snapshot_ref = "refs/memyselfai/snapshot-" + task_id
    incoming = "refs/memyselfai/incoming-" + task_id
    clone = prepare_worktree(repo, root, task_id)

    def take_history():
        # Remote-tracking and local branches of the checkout supply the bundle's base commit.
        _git(clone, "fetch", "--quiet", "--no-tags", str(repo),
             "+refs/heads/*:refs/memyselfai/source/heads/*", "+refs/remotes/*:refs/memyselfai/source/remotes/*")

    with tempfile.TemporaryDirectory() as tmp:
        bundle = Path(tmp) / "task.bundle"
        bundle.write_bytes(base64.b64decode(package["bundle"]))
        take_history()
        try:
            _git(clone, "bundle", "verify", str(bundle))
        except WorkerError:
            # The base commit may be missing; fetch it into the checkout with the user's own Git setup, once.
            subprocess.run(["git", "-C", str(repo), "fetch", "--quiet", "origin"], capture_output=True,
                           timeout=120, stdin=subprocess.DEVNULL, env=_network_env(checkout_remote(repo), token))
            take_history()
            if str(package.get("pull", "")).isdigit():
                # A pull request's commits are not on any branch the checkout fetches.
                worker._fetch_remote(clone, checkout_remote(repo), f"refs/pull/{int(package['pull'])}/head",
                                     "refs/memyselfai/source/pull", token)
            try:
                _git(clone, "bundle", "verify", str(bundle))
            except WorkerError as exc:
                raise WorkerError("This checkout lacks the task's base commit. Pull the repository and retry.") from exc
        _git(clone, "fetch", "--quiet", str(bundle), f"+refs/heads/{branch}:{incoming}",
             f"+{snapshot_ref}:{snapshot_ref}")
    # The clone is on the task branch: move it to the handed-over commits, then restore the
    # snapshot as uncommitted changes (files to the snapshot, index back to the branch).
    _git(clone, "reset", "--quiet", "--hard", incoming)
    _git(clone, "read-tree", "--reset", "-u", snapshot_ref)
    _git(clone, "reset", "--quiet")
    _git(clone, "update-ref", "-d", incoming)
    return _check_worktree(clone, expected_branch=branch)
