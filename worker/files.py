"""Bounded reads and atomic writes of text files inside a task's worktree."""

import contextlib
import os
import re
import stat
import uuid

import worker

from .errors import WorkerError
from .git import _git
from .limits import MAX_CONTEXT, MAX_EDIT_FILE, MAX_FILE, MAX_FILES, MAX_NAMED_CONTEXT, MAX_NAMED_FILE
from .validation import _parts, _validate_files
from .worktrees import _check_worktree


_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


@contextlib.contextmanager
def _parent_fd(root, parts, create=False):
    fd = os.open(root, _DIR_FLAGS)
    try:
        for part in parts[:-1]:
            if create:
                try:
                    os.mkdir(part, 0o755, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(part, _DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _regular_mode(fd, name, limit=MAX_NAMED_FILE):
    try:
        entry = os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return None
    if entry.st_size > limit:
        raise WorkerError(f"File exceeds the {limit // 1024} KiB size limit.")
    if not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1:
        raise WorkerError("The path is not an editable regular file.")
    return stat.S_IMODE(entry.st_mode) & 0o777


def _contains_private_key(raw, name):
    header = rb"-----BEGIN [^\r\n]*?PRIVATE KEY(?: BLOCK)?-----"
    if not re.search(header, raw):
        return False
    # A quoted label or detector pattern can occur in Python fixtures. Keep
    # withholding embedded, escaped, split or standalone key material.
    if name.endswith(".py") and not re.search(rb"-----END [^\r\n]*?PRIVATE KEY|[A-Za-z0-9+/=]{40}", raw):
        quoted_label = rb"""(["'])-----BEGIN [^\r\n"']*?PRIVATE KEY(?: BLOCK)?-----\1"""
        raw = re.sub(quoted_label, b"", raw)
    return bool(re.search(header, raw))


def _read_file(parent, name, limit=MAX_NAMED_FILE):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    with os.fdopen(fd, "rb") as source:
        meta = os.fstat(fd)
        if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or meta.st_size > limit:
            raise WorkerError("The path is not an editable small regular file.")
        raw = source.read(limit + 1)
    if len(raw) > limit:
        raise WorkerError(f"File exceeds the {limit // 1024} KiB size limit.")
    if b"\0" in raw:
        raise WorkerError("Binary file omitted.")
    if _contains_private_key(raw, name):
        raise WorkerError("File omitted because it may contain a private key.")
    return raw


def _replace_file(parent, name, content, mode):
    tmp = ".memyselfai-" + uuid.uuid4().hex
    fd = os.open(tmp, os.O_EXCL | os.O_CREAT | os.O_WRONLY, 0o600, dir_fd=parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(content.encode("utf-8"))
            os.fchmod(fd, mode if mode is not None else 0o644)
        os.replace(tmp, name, src_dir_fd=parent, dst_dir_fd=parent)
    finally:
        try:
            os.unlink(tmp, dir_fd=parent)
        except FileNotFoundError:
            pass


def worktree_context(worktree, hints="", omissions=None, available=None) -> dict:
    """Collect only complete, bounded text files from this task's verified checkout."""
    root = _check_worktree(worktree)
    index = _git(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
    paths = []
    for raw in index.split(b"\0"):
        if raw:
            try:
                paths.append(raw.decode())
            except UnicodeError:
                continue
    # Only names in Git's listing can become read targets. Preserve mention order.
    listed = set(paths)
    named = {}
    tokens = re.findall(r"`([^`\n]{1,512})`|([\w./-]+)", hints)
    for quoted, word in tokens:
        name = (quoted or word).rstrip(".")
        if name in listed:
            named[name] = None
        elif omissions is not None and len(omissions) < MAX_FILES and re.fullmatch(
                r"[\w./-]+\.(?:py|js|ts|css|md|json|html|swift|sh|ya?ml|rs)", name):
            try:
                _parts(name)
            except WorkerError as exc:
                omissions[name] = str(exc)
            else:
                if quoted:
                    omissions[name] = "Absent from the Git file listing."
    context = {}
    total = 0
    for path in dict.fromkeys([*named, *paths]):
        requested = path in named
        inventory_open = available is not None and len(available) < 100
        context_full = len(context) >= MAX_FILES or total >= MAX_CONTEXT
        if context_full and not requested and not inventory_open:
            break
        try:
            parts = _parts(path)
            limit = MAX_NAMED_FILE if requested else MAX_FILE
            with _parent_fd(root, parts) as parent:
                if _regular_mode(parent, parts[-1], MAX_NAMED_FILE if inventory_open else limit) is None:
                    continue
                if inventory_open:
                    available.append(path)
                if len(context) >= MAX_FILES or (context_full and not requested):
                    raise WorkerError("File context limit reached.")
                raw = _read_file(parent, parts[-1], limit)
            if total + len(raw) > (MAX_NAMED_CONTEXT if requested else MAX_CONTEXT):
                raise WorkerError("File context byte limit reached.")
            context[path] = raw.decode("utf-8")
            total += len(raw)
        except (UnicodeError, WorkerError, OSError) as exc:
            if requested and omissions is not None and len(omissions) < MAX_FILES:
                omissions[path] = str(exc) if isinstance(exc, WorkerError) else "Unreadable text file."
    return context


def apply_worktree_files(worktree, files, original_context=None) -> list:
    return [edit["path"] for edit in apply_worktree_edits(worktree, files, original_context)]


def apply_worktree_edits(worktree, files, original_context=None) -> list:
    """Validate the batch first; atomically write each file under directory handles.

    Returns the resulting full-text edits, one per path, for saving and publication."""
    root = _check_worktree(worktree)
    _validate_files(files)
    if original_context is None and any(not edit.get("old") for edit in files):
        original_context = worktree_context(root)

    def check_original(parent, path, name):
        mode = _regular_mode(parent, name)
        if mode is None:
            if path in original_context:
                raise WorkerError("The original file was removed. Refresh the worktree context.")
        elif path not in original_context or _read_file(parent, name) != original_context[path].encode():
            raise WorkerError(f"{path} was omitted from the supplied files or has changed. "
                              "Refresh the worktree context, or edit it by exact-text replacement.")
        return mode

    def current(parent, path, name):
        if _regular_mode(parent, name, MAX_EDIT_FILE) is None:
            raise WorkerError(f"A text replacement needs an existing file: {path} is missing.")
        try:
            return _read_file(parent, name, MAX_EDIT_FILE).decode("utf-8")
        except UnicodeError:
            raise WorkerError(f"{path} is not UTF-8 text.") from None

    results = {}
    bases = {}
    try:
        for edit in files:
            path = edit["path"]
            parts = _parts(path)
            try:
                with _parent_fd(root, parts) as parent:
                    if edit.get("old"):
                        if path not in results:
                            bases[path] = current(parent, path, parts[-1])
                            results[path] = bases[path]
                        found = results[path].count(edit["old"])
                        if found != 1:
                            raise WorkerError(f"The passage to replace occurs {found} times in {path}; "
                                              "it must occur exactly once.")
                        results[path] = results[path].replace(edit["old"], edit["new"], 1)
                    else:
                        check_original(parent, path, parts[-1])
                        results[path] = edit["content"]
            except FileNotFoundError:
                if edit.get("old"):
                    raise WorkerError(f"A text replacement needs an existing file: {path} is missing.")
                if path in original_context:
                    raise WorkerError("The original directory was removed. Refresh the worktree context.")
                results[path] = edit["content"]
        for path, content in results.items():
            parts = _parts(path)
            with _parent_fd(root, parts, create=True) as parent:
                if path in bases:
                    if current(parent, path, parts[-1]) != bases[path]:
                        raise WorkerError(f"{path} changed while the edit was prepared. Retry.")
                    mode = _regular_mode(parent, parts[-1], MAX_EDIT_FILE)
                else:
                    mode = check_original(parent, path, parts[-1])
                worker._replace_file(parent, parts[-1], content, mode)
    except OSError as exc:
        raise WorkerError("Could not apply the edit inside the isolated checkout.") from exc
    return [dict(path=path, content=content) for path, content in results.items()]
