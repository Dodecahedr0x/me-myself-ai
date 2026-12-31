"""Private clones of the user's checkouts, one per task."""

import errno
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

import bugflow
import worker

from .errors import WorkerError
from .git import _git, _location, _network_env, checkout_remote


def _check_metadata(path, legacy):
    """The Git metadata is this folder's own: a private clone, or for legacy a linked worktree."""
    metadata = path / ".git"
    common = _location(path, "--git-common-dir")
    if metadata.is_symlink() or _location(path, "--show-toplevel") != path:
        raise WorkerError("Invalid task worktree.")
    if legacy:
        if not metadata.is_file() or _location(path, "--git-dir") == common:
            raise WorkerError("Expected a linked legacy task worktree.")
    elif common != metadata or _location(path, "--git-dir") != metadata or not metadata.is_dir():
        raise WorkerError("Task Git metadata must reside inside its private clone.")


def _check_worktree(path, *, expected_branch=None, legacy=False):
    path = Path(path)
    if path.is_symlink() or not path.is_dir():
        raise WorkerError("The task worktree is unavailable.")
    path = path.resolve(strict=True)
    _check_metadata(path, legacy)
    branch = os.fsdecode(_git(path, "branch", "--show-current")).strip()
    if not branch.startswith("memyselfai/task-") or (expected_branch and branch != expected_branch):
        raise WorkerError("The checkout belongs to a different task branch.")
    if not legacy and (path.parent.name != "clones" or path.name != branch.split("/", 1)[1]
                       or not _git(path, "config", "--local", "--get", "memyselfai.source").strip()):
        raise WorkerError("Expected an app-owned task clone.")
    return path


def check_checkout_root(repo):
    repo = Path(repo).expanduser().resolve()
    if _location(repo, "--show-toplevel") != repo:
        raise WorkerError("Select the root of a Git working tree.")
    return repo


def _task_paths(root, task_id):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,119}", str(task_id)):
        raise WorkerError("Invalid worktree task identifier.")
    root = Path(root).absolute()
    managed = root / "clones"
    if root.is_symlink() or managed.is_symlink():
        raise WorkerError("The app workspace directory must not be a symbolic link.")
    name = "task-" + str(task_id)
    return root.resolve() / name, managed.resolve() / name


def set_aside_worktree(root, task_id):
    """Rename a task's clone, keeping its files, so the next preparation starts a fresh one."""
    for path in _task_paths(root, task_id):
        if path.exists() or path.is_symlink():
            target = path.with_name(path.name + ".set-aside-" + str(int(time.time())))
            path.rename(target)


def resume_worktree(path, root, task_id, repository=None):
    legacy, owned = _task_paths(root, task_id)
    if Path(path) not in (legacy, owned):
        raise WorkerError("The checkout belongs to a different task.")
    if Path(path) == legacy and not owned.exists():
        return prepare_worktree(repository, root, task_id)
    return _check_worktree(owned, expected_branch="memyselfai/task-" + str(task_id))


def _start_point(checkout, source, pull, token=None):
    """Where a prepared task starts: the pull request's head, else the remote's default branch, else the folder's
    copy of the default branch, else the folder's HEAD. See "Task start point" in task-execution.md."""
    target = "refs/memyselfai/start"
    remote = checkout_remote(source)
    if pull and worker._fetch_remote(checkout, remote, f"refs/pull/{int(pull)}/head", target, token):
        return target, f"pull request #{int(pull)} from {remote}"
    if worker._fetch_remote(checkout, remote, "HEAD", target, token):
        return target, f"default branch of {remote}"
    try:
        tracked = os.fsdecode(_git(source, "symbolic-ref", "-q", "refs/remotes/origin/HEAD")).strip()
    except WorkerError:
        tracked = ""
    for ref in [tracked] if tracked else ["refs/remotes/origin/main", "refs/remotes/origin/master"]:
        try:
            _git(checkout, "fetch", "--quiet", "--no-tags", "--", str(source), f"+{ref}:{target}")
            return target, ref.removeprefix("refs/remotes/") + " in the local folder"
        except WorkerError:
            continue
    return "HEAD", "the local folder's current commit"


def _legacy_source(legacy, branch, registration):
    """The linked worktree to migrate, and the repository it belongs to."""
    source = _check_worktree(legacy, expected_branch=branch, legacy=True)
    common = _location(source, "--git-common-dir")
    if registration and _location(Path(registration), "--git-common-dir") != common:
        raise WorkerError("The previous worktree belongs to a different repository.")
    return source, registration or str(common.parent)


def _bare_checkout(source, target, recorded_source):
    """Clone the source without files. Its origin becomes the public repository, never the source folder."""
    _git(target.parent.parent, "clone", "--no-local", "--single-branch", "--no-tags",
         "--no-checkout", "--", str(source), str(target))
    # Keep only the public repository identity for publication checks.
    slug = bugflow.checkout_repository(source)
    _git(target, "remote", "remove", "origin")
    if slug:
        _git(target, "remote", "add", "origin", "https://github.com/" + slug + ".git")
    _git(target, "config", "memyselfai.source", recorded_source)


def _migrate_files(source, checkout, branch):
    """Reproduce a legacy worktree's branch, index and working files in its new clone."""
    # Populate only the index. The legacy working files may contain
    # deletions, untracked files and different staged/unstaged edits.
    head = _git(checkout, "rev-parse", "HEAD").decode().strip()
    _git(checkout, "update-ref", "refs/heads/" + branch, head)
    _git(checkout, "symbolic-ref", "HEAD", "refs/heads/" + branch)
    _git(checkout, "read-tree", "HEAD")
    shutil.copytree(source, checkout, dirs_exist_ok=True, symlinks=True,
                    ignore=lambda folder, names: {".git"} if Path(folder) == source else set())
    staged = _git(source, "diff", "--cached", "--binary", "--no-ext-diff", "HEAD")
    if staged:
        patch = checkout.parent / "index.patch"
        patch.write_bytes(staged)
        _git(checkout, "apply", "--cached", "--binary", str(patch))


def _start_branch(source, checkout, branch, base, pull, token):
    start, described = _start_point(checkout, source, pull, token) if base == "remote" else ("HEAD", "")
    _git(checkout, "checkout", "-q", "-B", branch, start)
    if start != "HEAD":
        _git(checkout, "update-ref", "-d", start)
    if described:
        _git(checkout, "config", "memyselfai.start", described)
    if pull:
        _git(checkout, "config", "memyselfai.pull", str(int(pull)))


def _create_clone(legacy, owned, branch, registration, base, pull, token):
    """Build the task's clone in a staging folder and rename it into place when complete."""
    migrating = legacy.exists() or legacy.is_symlink()
    if migrating:
        source, recorded_source = _legacy_source(legacy, branch, registration)
    elif registration:
        source, recorded_source = check_checkout_root(registration), registration
    else:
        raise WorkerError("The previous task worktree is unavailable.")
    if source == owned or source in owned.parents:
        raise WorkerError("Task worktrees require storage outside the source repository.")
    owned.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=owned.parent, prefix=".prepare-") as stage:
        checkout = Path(stage) / "checkout"
        _bare_checkout(source, checkout, recorded_source)
        if migrating:
            _migrate_files(source, checkout, branch)
        else:
            _start_branch(source, checkout, branch, base, pull, token)
        checkout.chmod(0o700)
        try:
            checkout.rename(owned)
        except OSError as exc:
            if exc.errno not in (errno.EEXIST, errno.ENOTEMPTY):
                raise


def prepare_worktree(repo, root, task_id, *, base=None, pull=None, token=None) -> Path:
    """Publish a complete private clone atomically. Concurrent callers reuse the winner.

    A new clone starts at the folder's HEAD, or with base="remote" at the pull request's head or the remote's
    default branch. An existing clone keeps its branch."""
    legacy, owned = _task_paths(root, task_id)
    branch = "memyselfai/task-" + str(task_id)
    registration = str(Path(repo).expanduser().resolve()) if repo else None
    if not owned.exists() and not owned.is_symlink():
        _create_clone(legacy, owned, branch, registration, base, pull, token)
    path = _check_worktree(owned, expected_branch=branch)
    if registration and os.fsdecode(_git(path, "config", "--get", "memyselfai.source")).rstrip("\n") != registration:
        raise WorkerError("The task clone belongs to a different repository.")
    return path


def worktree_head(path):
    return os.fsdecode(_git(_check_worktree(path), "rev-parse", "HEAD")).strip()


def clone_checkout(remote, target, token=None):
    """Clone with the user's own Git setup, so private repositories use their credentials. Reads only.

    The clone is made beside the target and renamed into place when complete, so a concurrent caller never
    takes a half-made clone, and a failed one leaves nothing behind."""
    target = Path(target)
    if (target / ".git").exists():
        return target.resolve()
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".clone-") as stage:
        staged = Path(stage) / "checkout"
        proc = subprocess.run(["git", "clone", "--quiet", "--", remote, str(staged)], capture_output=True,
                              text=True, timeout=600, stdin=subprocess.DEVNULL,
                              # No ext:: or other command transports, whatever the remote says.
                              env=_network_env(remote, token))
        if proc.returncode:
            raise WorkerError("Could not clone " + remote + ": "
                              + (proc.stderr.strip().splitlines() or ["error"])[-1][:200])
        try:
            staged.rename(target)
        except OSError as exc:
            if exc.errno not in (errno.EEXIST, errno.ENOTEMPTY) or not (target / ".git").exists():
                raise
    return target.resolve()
