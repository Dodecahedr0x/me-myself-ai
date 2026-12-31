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


def _parts(path):
    _string(path, "path", limit=512)
    parts = path.split("/")
    if any(not p or _hidden(p) or p.endswith((".", " ")) or len(p) > 160 for p in parts) or any(
        ord(char) < 32 or char in "\\:" for char in path
    ):
        raise WorkerError("File path must be a visible relative path within the task worktree.")
    for part in parts:
        lower = part.casefold()
        if (
            lower
            in {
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
            or re.search(r"(?:^|[-_.])(passwords?|tokens?|secrets?)(?:$|[-_.])", lower)
            or any(word in lower for word in ("credential", "secret", "private_key", "private-key"))
            or lower.endswith((".pem", ".key", ".pfx", ".p12", ".jks", ".keystore"))
        ):
            raise WorkerError("Private or generated paths are outside the editable file set.")
    return parts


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
        old = "" if saved else edit.get("old", "")
        new = "" if saved else edit.get("new", "")
        content = edit.get("content")
        for label, value in (("content", content), ("old", old), ("new", new)):
            if not isinstance(value, str) or "\0" in value:
                raise WorkerError(f"Invalid {label} for {path}.")
        size = sum(len(v.encode()) for v in (content, old, new))
        total += size
        if size > per_file:
            raise WorkerError(f"The edit to {path} exceeds the {per_file // 1024} KiB per-file limit. "
                              "Edit a large existing file by exact-text replacement.")
        if total > budget:
            raise WorkerError(f"The edits exceed the {budget // 1024} KiB total limit at {path}.")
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


def _validate(role, result):
    if not isinstance(result, dict):
        raise WorkerError("Agent response must be a JSON object.")
    schema = _SCHEMAS[role]
    if set(schema["required"]) - result.keys() or result.keys() - schema["properties"].keys():
        raise WorkerError("Unexpected or missing fields in the agent response.")
    if role == "suggestions":
        proposals = result["suggestions"]
        if not isinstance(proposals, list) or len(proposals) > 3:
            raise WorkerError("Expected at most three activity suggestions.")
        for item in proposals:
            if not isinstance(item, dict):
                raise WorkerError("Invalid activity suggestion.")
            for key, limit in [
                ("title", 300),
                ("body", 3000),
                ("reason", 1000),
                ("project", 180),
                ("anchor", 80),
            ]:
                _string(item.get(key), key, limit=limit)
            refs = item.get("evidence")
            if not isinstance(refs, list) or len(refs) > 8:
                raise WorkerError("Invalid suggestion evidence.")
            for ref in refs:
                _string(ref, "evidence ID", limit=80)
    elif role in ("improvement", "style"):
        _string(result.get("body"), "body", empty=role == "style")
        if role == "improvement":
            _string(result.get("reason"), "reason")
        elif "question" in result:
            _string(result["question"], "question", empty=True)
    elif role == "review":
        _string(result.get("summary"), "summary", limit=4000)
        changes = result.get("changes")
        if result.get("verdict") not in ("pass", "changes") or not isinstance(changes, list) or len(changes) > 20:
            raise WorkerError("Invalid review verdict.")
        for change in changes:
            _string(change, "required change", limit=2000)
        if result["verdict"] == "changes" and not changes:
            raise WorkerError("The reviewer asked for changes without naming any.")
    elif role == "decision":
        original = _string(result.get("question"), "question").strip()
        result["awaits_evidence"] = result.get("awaits_evidence") is True
        context = _string(result.get("context"), "context", empty=True)
        line = original.splitlines()[0].strip()
        result["question"] = line if len(line) <= 120 else line[:119].rsplit(" ", 1)[0] + "…"
        if original != result["question"]:
            result["context"] = "\n\n".join(filter(None, (original, context)))
        if not isinstance(result["choices"], list):
            raise WorkerError("Invalid decision choices.")
        choices = []
        seen = set()
        for choice in result["choices"]:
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
        result["choices"] = choices
        if "kind" in result:
            _string(result["kind"], "kind", limit=100)
        if "answer" in result:
            _string(result["answer"], "answer", empty=True)
    else:
        _string(result.get("kind"), "kind", limit=100)
        if "style" in result and result["style"] is not None:
            _string(result["style"], "style", empty=True)
        promises = result.get("commitments", [])
        if not isinstance(promises, list) or len(promises) > 32:
            raise WorkerError("Invalid commitments.")
        for promise in promises:
            if not isinstance(promise, dict):
                raise WorkerError("Invalid commitment.")
            _string(promise.get("title"), "commitment title", limit=1000)
            due = promise.get("due")
            if type(due) not in (int, float) or not (0 <= due <= 253402300799):
                raise WorkerError("Commitment requires a Unix timestamp.")
        result["commitments"] = promises
        if role == "discovery":
            if "project" in result:
                _string(result["project"], "project", limit=180)
            _string(result.get("title"), "title")
            _string(result.get("reason"), "reason")
            if any(type(result.get(k)) is not bool for k in ("owned", "relevant")):
                raise WorkerError("Invalid discovery result.")
            if result.get("priority") not in (None, "urgent", "high", "medium", "low"):
                raise WorkerError("Invalid priority.")
        else:
            if result.get("outcome") not in ("done", "draft", "question", "skip", "run", "setup"):
                raise WorkerError("Unknown task outcome.")
            _string(result.get("text"), "text")
            event = result.get("calendar_event")
            if event is not None:
                if not isinstance(event, dict):
                    raise WorkerError("Invalid calendar event.")
                _string(event.get("title"), "calendar title", limit=1000)
                if (
                    not all(
                        type(event.get(k)) in (float, int) and 0 < event[k] < 253402300799
                        for k in ("start", "end")
                    )
                    or event["start"] >= event["end"]
                ):
                    raise WorkerError("Invalid calendar event times.")
            if "files" in result:
                _validate_files(result["files"])
            if "complete_after_send" in result and type(result["complete_after_send"]) is not bool:
                raise WorkerError("Invalid delivery completion flag.")
            if result.get("needs_platform") not in (None, "macos", "linux"):
                raise WorkerError("Invalid needs_platform.")
            unverified = result.get("unverified", [])
            if not isinstance(unverified, list) or len(unverified) > 12:
                raise WorkerError("Invalid unverified list.")
            for item in unverified:
                _string(item, "unverified item", limit=1000)
            if "next_step" in result:
                _string(result["next_step"], "next_step", empty=True)
            if "read_files" in result:
                wanted = result["read_files"]
                if not isinstance(wanted, list) or len(wanted) > MAX_FILES:
                    raise WorkerError("Invalid read_files list.")
                for path in wanted:
                    _string(path, "read_files path", limit=512)
            if "independent_steps" in result:
                steps = result["independent_steps"]
                if not isinstance(steps, list) or len(steps) > 6:
                    raise WorkerError("Invalid independent task list.")
                for step in steps:
                    if not isinstance(step, dict):
                        raise WorkerError("Invalid independent task.")
                    _string(step.get("title"), "independent task title", limit=300)
                    _string(step.get("body"), "independent task body", limit=16000)
            _presentation(result)
    return result


def _presentation(result):
    """The row's line one, summary and options. Bounded here; the app adds approve and close itself."""
    if "ask" in result:
        line = next((s.strip() for s in _string(result["ask"], "ask", empty=True).splitlines() if s.strip()), "")
        result["ask"] = line if len(line) <= 110 else line[:109].rsplit(" ", 1)[0] + "…"
    if "summary" in result:
        result["summary"] = _string(result["summary"], "summary", empty=True).strip()[:2400]
    if "options" in result:
        if not isinstance(result["options"], list):
            raise WorkerError("Invalid options.")
        options, seen = [], set()
        for o in result["options"]:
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
        result["options"] = options
