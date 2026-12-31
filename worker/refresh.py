"""Moves a task clone's saved edits onto a newer default branch."""

import os
from pathlib import Path
import subprocess
import tempfile

import worker

from .errors import WorkerError
from .files import _parent_fd, _regular_mode
from .git import _git, _succeeds
from .limits import MAX_EDIT_FILE
from .validation import _parts
from .worktrees import _check_worktree, _start_point, check_checkout_root


def _blob(path, rev, name):
    """The UTF-8 text of a regular file at a revision, or None when the revision has no such file."""
    entry = _git(path, "ls-tree", "-z", rev, "--", name).rstrip(b"\0")
    if not entry:
        return None
    if entry.split()[0] not in (b"100644", b"100755"):
        raise WorkerError(f"{name} is not a regular file at {rev[:12]}.")
    try:
        return _git(path, "cat-file", "blob", f"{rev}:{name}").decode("utf-8")
    except UnicodeError:
        raise WorkerError(f"{name} is not UTF-8 text at {rev[:12]}.") from None


def _merge_text(ours, base, theirs):
    """Three-way merge of one file's full text. Returns the text and whether it conflicts."""
    if theirs == base or ours == theirs:
        return ours, False
    if ours == base:
        return theirs, False
    if theirs is None:  # removed by the newer commits while the task edited it
        return ours, True
    with tempfile.TemporaryDirectory() as folder:
        names = []
        for label, text in (("ours", ours), ("base", base or ""), ("theirs", theirs)):
            Path(folder, label).write_text(text, encoding="utf-8")
            names.append(str(Path(folder, label)))
        try:
            proc = subprocess.run(["git", "merge-file", "-p", "-L", "task edits", "-L", "previous base",
                                   "-L", "default branch", *names], capture_output=True, timeout=60,
                                  stdin=subprocess.DEVNULL, env={"PATH": os.defpath, "GIT_CONFIG_NOSYSTEM": "1",
                                                                 "GIT_CONFIG_GLOBAL": os.devnull})
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise WorkerError("Git could not merge the task's edits onto the new default branch.") from exc
    if not 0 <= proc.returncode < 128:
        raise WorkerError("Git could not merge the task's edits onto the new default branch.")
    try:
        return proc.stdout.decode("utf-8"), proc.returncode > 0
    except UnicodeError:
        raise WorkerError("The merged text is not UTF-8.") from None


def _snapshot(path, base, changes):
    """Keep the saved edits as a commit on their base, one ref per base, for recovery."""
    with tempfile.TemporaryDirectory() as folder:
        env = {"GIT_INDEX_FILE": str(Path(folder, "index"))}
        _git(path, "read-tree", base, env=env)
        for index, edit in enumerate(changes):
            blob_file = Path(folder, str(index))
            blob_file.write_text(edit["content"], encoding="utf-8")
            blob = os.fsdecode(_git(path, "hash-object", "-w", str(blob_file))).strip()
            _git(path, "update-index", "--add", "--cacheinfo", f"100644,{blob},{edit['path']}", env=env)
        tree = os.fsdecode(_git(path, "write-tree", env=env)).strip()
    commit = os.fsdecode(_git(path, "commit-tree", tree, "-p", base, "-m", "MeMyselfAI task edits")).strip()
    _git(path, "update-ref", "refs/memyselfai/before-refresh/" + base, commit)


def _fetched_start(path, source, head, token):
    """The default branch's current commit and its description, or the clone's head when nothing newer exists."""
    target, described = _start_point(path, check_checkout_root(source), None, token)
    if target == "HEAD":
        return head, ""
    try:
        fetched = os.fsdecode(_git(path, "rev-parse", target + "^{commit}")).strip()
    finally:
        _git(path, "update-ref", "-d", target)
    # An older copy, as a folder that has not fetched yet, never moves the clone back.
    if _succeeds(path, "merge-base", "--is-ancestor", fetched, head):
        return head, ""
    return fetched, described


def _merge_changes(path, base, new, changes):
    """Every saved change merged onto the new start, and the paths that conflict."""
    merged, conflicts = [], []
    for edit in changes:
        text, conflicted = _merge_text(edit["content"], _blob(path, base, edit["path"]),
                                       _blob(path, new, edit["path"]))
        merged.append(dict(path=edit["path"], content=text))
        if conflicted:
            conflicts.append(edit["path"])
    return merged, conflicts


def _write_changes(path, changes):
    for edit in changes:
        parts = _parts(edit["path"])
        try:
            with _parent_fd(path, parts, create=True) as parent:
                worker._replace_file(parent, parts[-1], edit["content"], _regular_mode(parent, parts[-1], MAX_EDIT_FILE))
        except OSError as exc:
            raise WorkerError(f"Could not write {edit['path']} on the new default branch.") from exc


def refresh_worktree(path, source, changes, base=None, token=None, fetch=True):
    """Move a task clone's saved edits onto the default branch's current head. See "Resuming after the default
    branch advances" in task-execution.md.

    The saved full-text changes and the base they were written against are the source of truth, so an interrupted
    refresh is simply redone: a clone whose HEAD left the recorded base is moved again, even without a fetch.
    Returns None when nothing changes, else the new start, the previous base, every saved change merged onto the
    new start (overlapping ones with Git conflict markers) and the overlapping paths."""
    path = _check_worktree(path)
    head = os.fsdecode(_git(path, "rev-parse", "HEAD")).strip()
    base = base or head
    new, described = _fetched_start(path, source, head, token) if fetch else (head, "")
    if new != base and _succeeds(path, "merge-base", "--is-ancestor", new, base):
        new = base
    if new == base == head:
        return None
    _snapshot(path, base, changes)
    merged, conflicts = _merge_changes(path, base, new, changes)
    branch = os.fsdecode(_git(path, "branch", "--show-current")).strip()
    # Only the saved changes are carried over; untracked scratch files stay where they are.
    _git(path, "checkout", "-q", "-f", "-B", branch, new)
    _write_changes(path, merged)
    if described:
        _git(path, "config", "memyselfai.start", described)
    return dict(start=new, previous=base, changes=merged, conflicts=conflicts)
