"""Checks an agent response, the paths it names and its file edits before the app uses them."""

import re
import unicodedata

from .contract import _SCHEMAS
from .errors import WorkerError
from .limits import (
    MAX_EDITS, MAX_EDIT_FILE, MAX_FILES, MAX_NAMED_CONTEXT, MAX_NAMED_FILE, MAX_SAVED_CONTEXT, MAX_SAVED_EDITS,
)


def _string(value, label, *, empty=False, limit=65536):
    if not isinstance(value, str) or len(value) > limit or (not empty and not value.strip()):
        raise WorkerError(f"Invalid agent field: {label}.")
    return value


# Hidden names that hold ordinary project configuration (CI, editor and tooling settings).
# Every other dot-prefixed name, including Git metadata, .env files and tool credential
# stores such as .npmrc or .netrc, stays outside the context and the editable file set.
PROJECT_DOTFILES = frozenset(
    {
        ".github",
        ".gitlab",
        ".gitlab-ci.yml",
        ".circleci",
        ".devcontainer",
        ".husky",
        ".gitignore",
        ".gitattributes",
        ".gitkeep",
        ".dockerignore",
        ".editorconfig",
        ".pre-commit-config.yaml",
        ".nvmrc",
        ".node-version",
        ".python-version",
        ".tool-versions",
        ".prettierrc",
        ".prettierrc.json",
        ".prettierignore",
        ".eslintrc.json",
        ".eslintignore",
        ".flake8",
        ".swiftlint.yml",
    }
)


def _hidden(part):
    return part.startswith(".") and part.casefold() not in PROJECT_DOTFILES


_GENERATED_OR_KEY_NAMES = frozenset(
    {
        "node_modules",
        "__pycache__",
        "venv",
        "target",
        "dist",
        "build",
        "id_rsa",
        "id_dsa",
        "id_ed25519",
        "id_ecdsa",
        "keychain",
        "keyrings",
    }
)


def _malformed(part):
    return not part or _hidden(part) or part.endswith((".", " ")) or len(part) > 160


def _private_or_generated(part):
    lower = part.casefold()
    return bool(
        lower in _GENERATED_OR_KEY_NAMES
        or re.search(r"(?:^|[-_.])(passwords?|tokens?|secrets?)(?:$|[-_.])", lower)
        or any(word in lower for word in ("credential", "secret", "private_key", "private-key"))
        or lower.endswith((".pem", ".key", ".pfx", ".p12", ".jks", ".keystore"))
    )


def _parts(path):
    _string(path, "path", limit=512)
    parts = path.split("/")
    if any(_malformed(p) for p in parts) or any(ord(char) < 32 or char in "\\:" for char in path):
        raise WorkerError("File path must be a visible relative path within the task worktree.")
    if any(_private_or_generated(p) for p in parts):
        raise WorkerError("Private or generated paths are outside the editable file set.")
    return parts


def _edit_texts(edit, path, saved):
    """The edit's content, old and new text. Saved changes hold only full content."""
    old = "" if saved else edit.get("old", "")
    new = "" if saved else edit.get("new", "")
    content = edit.get("content")
    for label, value in (("content", content), ("old", old), ("new", new)):
        if not isinstance(value, str) or "\0" in value:
            raise WorkerError(f"Invalid {label} for {path}.")
    return content, old, new


def _claim_path(path, content, old, new, whole, replaced):
    """Record the path as fully or partly replaced, refusing edits that overlap an earlier one."""
    key = unicodedata.normalize("NFD", path.casefold())
    if old:
        if content:
            raise WorkerError(f"The edit to {path} sets both content and a replacement.")
        if key in whole:
            raise WorkerError(f"{path} has both a whole-file replacement and a text replacement.")
        replaced.add(key)
    else:
        if new:
            raise WorkerError(f"The text replacement for {path} has an empty old passage.")
        if key in whole or key in replaced:
            raise WorkerError(f"{path} is replaced more than once in one batch.")
        whole.add(key)
    if any(p.startswith(key + "/") or key.startswith(p + "/") for p in whole | replaced):
        raise WorkerError(f"{path} conflicts with another edited path.")


def _validate_files(files, *, saved=False):
    """Check agent edits, or with saved=True the task's accumulated full-text changes."""
    count, per_file, budget = (
        (MAX_SAVED_EDITS, MAX_EDIT_FILE, MAX_SAVED_CONTEXT) if saved else (MAX_EDITS, MAX_NAMED_FILE, MAX_NAMED_CONTEXT)
    )
    if not isinstance(files, list):
        raise WorkerError("Invalid file list.")
    if len(files) > count:
        raise WorkerError(f"Too many file edits: {len(files)} exceeds the limit of {count}.")
    whole = set()
    replaced = set()
    total = 0
    for edit in files:
        if not isinstance(edit, dict):
            raise WorkerError("Invalid file edit.")
        path = edit.get("path")
        _parts(path)
        content, old, new = _edit_texts(edit, path, saved)
        size = sum(len(v.encode()) for v in (content, old, new))
        total += size
        if size > per_file:
            raise WorkerError(f"The edit to {path} exceeds the {per_file // 1024} KiB per-file limit. "
                              "Edit a large existing file by exact-text replacement.")
        if total > budget:
            raise WorkerError(f"The edits exceed the {budget // 1024} KiB total limit at {path}.")
        _claim_path(path, content, old, new, whole, replaced)


def _items(value, limit, error):
    """The value as a list of at most limit entries, else the error."""
    if not isinstance(value, list) or len(value) > limit:
        raise WorkerError(error)
    return value


def _objects(value, limit, list_error, item_error):
    """Yield the entries of a bounded list, each checked to be an object when its turn comes."""
    for item in _items(value, limit, list_error):
        if not isinstance(item, dict):
            raise WorkerError(item_error)
        yield item


def _optional_string(result, key, **limits):
    if key in result:
        _string(result[key], key, **limits)


def _one_line(text, limit):
    """The line cut at a word before the limit."""
    return text if len(text) <= limit else text[:limit - 1].rsplit(" ", 1)[0] + "…"


def _validate_suggestions(result):
    for item in _objects(result["suggestions"], 3, "Expected at most three activity suggestions.",
                         "Invalid activity suggestion."):
        for key, limit in (("title", 300), ("body", 3000), ("reason", 1000), ("project", 180), ("anchor", 80)):
            _string(item.get(key), key, limit=limit)
        for ref in _items(item.get("evidence"), 8, "Invalid suggestion evidence."):
            _string(ref, "evidence ID", limit=80)


def _validate_improvement(result):
    _string(result.get("body"), "body")
    _string(result.get("reason"), "reason")


def _validate_style(result):
    _string(result.get("body"), "body", empty=True)
    _optional_string(result, "question", empty=True)


def _validate_review(result):
    _string(result.get("summary"), "summary", limit=4000)
    changes = result.get("changes")
    if result.get("verdict") not in ("pass", "changes"):
        raise WorkerError("Invalid review verdict.")
    for change in _items(changes, 20, "Invalid review verdict."):
        _string(change, "required change", limit=2000)
    if result["verdict"] == "changes" and not changes:
        raise WorkerError("The reviewer asked for changes without naming any.")


def _validate_decision(result):
    original = _string(result.get("question"), "question").strip()
    result["awaits_evidence"] = result.get("awaits_evidence") is True
    context = _string(result.get("context"), "context", empty=True)
    result["question"] = _one_line(original.splitlines()[0].strip(), 120)
    if original != result["question"]:
        result["context"] = "\n\n".join(filter(None, (original, context)))
    if not isinstance(result["choices"], list):
        raise WorkerError("Invalid decision choices.")
    result["choices"] = _decision_choices(result["choices"])
    _optional_string(result, "kind", limit=100)
    _optional_string(result, "answer", empty=True)


def _decision_choices(proposed):
    """The first three choices with a short, distinct label, at most one of them recommended."""
    choices = []
    seen = set()
    for choice in proposed:
        if not isinstance(choice, dict):
            raise WorkerError("Invalid decision choice.")
        label = _string(choice.get("label"), "choice label").strip()
        detail = _string(choice.get("detail"), "choice detail").strip()
        if len(label) <= 32 and len(label.splitlines()) == 1 and label.casefold() not in seen:
            picked = choice.get("recommended") is True and not any(c.get("recommended") for c in choices)
            choices.append(dict(label=label, detail=detail, **({"recommended": True} if picked else {})))
            seen.add(label.casefold())
        if len(choices) == 3:
            break
    return choices


def _validate_kind_style_and_commitments(result):
    """The fields a discovery and a task result share."""
    _string(result.get("kind"), "kind", limit=100)
    if result.get("style") is not None:
        _string(result["style"], "style", empty=True)
    promises = result.get("commitments", [])
    for promise in _objects(promises, 32, "Invalid commitments.", "Invalid commitment."):
        _string(promise.get("title"), "commitment title", limit=1000)
        due = promise.get("due")
        if type(due) not in (int, float) or not (0 <= due <= 253402300799):
            raise WorkerError("Commitment requires a Unix timestamp.")
    result["commitments"] = promises


def _validate_discovery(result):
    _validate_kind_style_and_commitments(result)
    _optional_string(result, "project", limit=180)
    _string(result.get("title"), "title")
    _string(result.get("reason"), "reason")
    if any(type(result.get(k)) is not bool for k in ("owned", "relevant")):
        raise WorkerError("Invalid discovery result.")
    if result.get("priority") not in (None, "urgent", "high", "medium", "low"):
        raise WorkerError("Invalid priority.")


def _validate_task(result):
    _validate_kind_style_and_commitments(result)
    if result.get("outcome") not in ("done", "draft", "question", "skip", "run", "setup"):
        raise WorkerError("Unknown task outcome.")
    _string(result.get("text"), "text")
    _validate_calendar_event(result.get("calendar_event"))
    if "files" in result:
        _validate_files(result["files"])
    if "complete_after_send" in result and type(result["complete_after_send"]) is not bool:
        raise WorkerError("Invalid delivery completion flag.")
    if result.get("needs_platform") not in (None, "macos", "linux"):
        raise WorkerError("Invalid needs_platform.")
    for item in _items(result.get("unverified", []), 12, "Invalid unverified list."):
        _string(item, "unverified item", limit=1000)
    _optional_string(result, "next_step", empty=True)
    for path in _items(result.get("read_files", []), MAX_FILES, "Invalid read_files list."):
        _string(path, "read_files path", limit=512)
    for step in _objects(result.get("independent_steps", []), 6, "Invalid independent task list.",
                         "Invalid independent task."):
        _string(step.get("title"), "independent task title", limit=300)
        _string(step.get("body"), "independent task body", limit=16000)
    _presentation(result)


def _validate_calendar_event(event):
    if event is None:
        return
    if not isinstance(event, dict):
        raise WorkerError("Invalid calendar event.")
    _string(event.get("title"), "calendar title", limit=1000)
    times = [event.get(k) for k in ("start", "end")]
    if not all(type(t) in (float, int) and 0 < t < 253402300799 for t in times) or times[0] >= times[1]:
        raise WorkerError("Invalid calendar event times.")


def _presentation(result):
    """The row's line one, summary and options. Bounded here; the app adds approve and close itself."""
    if "ask" in result:
        lines = _string(result["ask"], "ask", empty=True).splitlines()
        result["ask"] = _one_line(next((s.strip() for s in lines if s.strip()), ""), 110)
    if "summary" in result:
        result["summary"] = _string(result["summary"], "summary", empty=True).strip()[:2400]
    if "options" in result:
        if not isinstance(result["options"], list):
            raise WorkerError("Invalid options.")
        result["options"] = _task_options(result["options"])


def _task_options(proposed):
    """The first four options with a short, distinct label, at most one of them recommended."""
    options, seen = [], set()
    for o in proposed:
        if not isinstance(o, dict):
            raise WorkerError("Invalid option.")
        label = _string(o.get("label"), "option label").strip()
        detail = _string(o.get("detail", ""), "option detail", empty=True, limit=1000).strip()
        if len(label) > 80 or len(label.splitlines()) != 1 or label.casefold() in seen:
            continue
        seen.add(label.casefold())
        options.append(dict(label=label, detail=detail,
                            recommended=o.get("recommended") is True and not any(x["recommended"] for x in options)))
        if len(options) == 4:
            break
    return options


_VALIDATORS = {
    "suggestions": _validate_suggestions,
    "improvement": _validate_improvement,
    "style": _validate_style,
    "review": _validate_review,
    "decision": _validate_decision,
    "discovery": _validate_discovery,
    "task": _validate_task,
}


def _validate(role, result):
    if not isinstance(result, dict):
        raise WorkerError("Agent response must be a JSON object.")
    schema = _SCHEMAS[role]
    if set(schema["required"]) - result.keys() or result.keys() - schema["properties"].keys():
        raise WorkerError("Unexpected or missing fields in the agent response.")
    _VALIDATORS[role](result)
    return result
