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


def _listed_paths(root):
    paths = []
    for raw in _git(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z").split(b"\0"):
        if raw:
            try:
                paths.append(raw.decode())
            except UnicodeError:
                continue
    return paths


def _explain_unlisted(name, quoted, omissions):
    try:
        _parts(name)
    except WorkerError as exc:
        omissions[name] = str(exc)
    else:
        if quoted:
            omissions[name] = "Absent from the Git file listing."


def _named_paths(hints, listed, omissions):
    """The listed files that hints mention, in mention order. Notes why an unlisted source file is left out."""
    named = {}
    for quoted, word in re.findall(r"`([^`\n]{1,512})`|([\w./-]+)", hints):
        name = (quoted or word).rstrip(".")
        if name in listed:
            named[name] = None
        elif omissions is not None and len(omissions) < MAX_FILES and re.fullmatch(
                r"[\w./-]+\.(?:py|js|ts|css|md|json|html|swift|sh|ya?ml|rs)", name):
            _explain_unlisted(name, quoted, omissions)
    return named


def _context_file(root, path, limit, inventory, admitted):
    """The file's bytes, or None when it does not exist. An editable file is noted in the inventory, if one is
    open, even when the context has no room for it."""
    parts = _parts(path)
    with _parent_fd(root, parts) as parent:
        if _regular_mode(parent, parts[-1], limit if inventory is None else MAX_NAMED_FILE) is None:
            return None
        if inventory is not None:
            inventory.append(path)
        if not admitted:
            raise WorkerError("File context limit reached.")
        return _read_file(parent, parts[-1], limit)


def _note_omission(path, exc, omissions):
    if omissions is not None and len(omissions) < MAX_FILES:
        omissions[path] = str(exc) if isinstance(exc, WorkerError) else "Unreadable text file."


def worktree_context(worktree, hints="", omissions=None, available=None) -> dict:
    """Collect only complete, bounded text files from this task's verified checkout."""
    root = _check_worktree(worktree)
    paths = _listed_paths(root)
    # Only names in Git's listing can become read targets. Preserve mention order.
    named = _named_paths(hints, set(paths), omissions)
    context = {}
    total = 0
    for path in dict.fromkeys([*named, *paths]):
        requested = path in named
        limit, budget = (MAX_NAMED_FILE, MAX_NAMED_CONTEXT) if requested else (MAX_FILE, MAX_CONTEXT)
        inventory = available if available is not None and len(available) < 100 else None
        # A requested file may still use the larger byte budget, but never an extra file slot.
        admitted = len(context) < MAX_FILES and (requested or total < MAX_CONTEXT)
        if not admitted and not requested and inventory is None:
            break
        try:
            raw = _context_file(root, path, limit, inventory, admitted)
            if raw is None:
                continue
            if total + len(raw) > budget:
                raise WorkerError("File context byte limit reached.")
            context[path] = raw.decode("utf-8")
            total += len(raw)
        except (UnicodeError, WorkerError, OSError) as exc:
            if requested:
                _note_omission(path, exc, omissions)
    return context


def apply_worktree_files(worktree, files, original_context=None) -> list:
    return [edit["path"] for edit in apply_worktree_edits(worktree, files, original_context)]


def _check_original(parent, path, name, original_context):
    """The mode of a file still as it was supplied, or None for a new file."""
    mode = _regular_mode(parent, name)
    if mode is None:
        if path in original_context:
            raise WorkerError("The original file was removed. Refresh the worktree context.")
    elif path not in original_context or _read_file(parent, name) != original_context[path].encode():
        raise WorkerError(f"{path} was omitted from the supplied files or has changed. "
                          "Refresh the worktree context, or edit it by exact-text replacement.")
    return mode


def _current_text(parent, path, name):
    if _regular_mode(parent, name, MAX_EDIT_FILE) is None:
        raise WorkerError(f"A text replacement needs an existing file: {path} is missing.")
    try:
        return _read_file(parent, name, MAX_EDIT_FILE).decode("utf-8")
    except UnicodeError:
        raise WorkerError(f"{path} is not UTF-8 text.") from None


def _replace_passage(parent, name, edit, results, bases):
    """Apply one exact-text replacement to the file as earlier entries of the batch left it."""
    path = edit["path"]
    if path not in results:
        bases[path] = _current_text(parent, path, name)
        results[path] = bases[path]
    found = results[path].count(edit["old"])
    if found != 1:
        raise WorkerError(f"The passage to replace occurs {found} times in {path}; "
                          "it must occur exactly once.")
    results[path] = results[path].replace(edit["old"], edit["new"], 1)


def _prepare_edit(root, edit, original_context, results, bases):
    """Work out one edit's resulting text without writing. bases keeps the text that replacements started from."""
    path = edit["path"]
    parts = _parts(path)
    try:
        with _parent_fd(root, parts) as parent:
            if edit.get("old"):
                _replace_passage(parent, parts[-1], edit, results, bases)
            else:
                _check_original(parent, path, parts[-1], original_context)
                results[path] = edit["content"]
    except FileNotFoundError:
        if edit.get("old"):
            raise WorkerError(f"A text replacement needs an existing file: {path} is missing.")
        if path in original_context:
            raise WorkerError("The original directory was removed. Refresh the worktree context.")
        results[path] = edit["content"]


def _write_result(root, path, content, original_context, bases):
    """Write one resulting text, after checking again that the file did not change since it was prepared."""
    parts = _parts(path)
    with _parent_fd(root, parts, create=True) as parent:
        if path in bases:
            if _current_text(parent, path, parts[-1]) != bases[path]:
                raise WorkerError(f"{path} changed while the edit was prepared. Retry.")
            mode = _regular_mode(parent, parts[-1], MAX_EDIT_FILE)
        else:
            mode = _check_original(parent, path, parts[-1], original_context)
        worker._replace_file(parent, parts[-1], content, mode)


def apply_worktree_edits(worktree, files, original_context=None) -> list:
    """Validate the batch first; atomically write each file under directory handles.

    Returns the resulting full-text edits, one per path, for saving and publication."""
    root = _check_worktree(worktree)
    _validate_files(files)
    if original_context is None and any(not edit.get("old") for edit in files):
        original_context = worktree_context(root)
    results = {}
    bases = {}
    try:
        for edit in files:
            _prepare_edit(root, edit, original_context, results, bases)
        for path, content in results.items():
            _write_result(root, path, content, original_context, bases)
    except OSError as exc:
        raise WorkerError("Could not apply the edit inside the isolated checkout.") from exc
    return [dict(path=path, content=content) for path, content in results.items()]
