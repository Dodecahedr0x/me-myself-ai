"""Constants and small helpers that several parts of the engine share."""

import hashlib
import json
import re
from pathlib import Path

import connectors
import inbox


# Where the app's files are: the checkout, the bundle's Resources folder or the server's install folder.
SOURCE_ROOT = Path(__file__).resolve().parent.parent
# The GitHub CLI login of a gh_account connection, copied into the app's store so peers can use it.
GITHUB_CLI_LOGIN = connectors.GITHUB_CLI_LOGIN


def has_synced_login(c):
    """A connection whose login the app stores itself and syncs, so any instance can poll it."""
    return not (c.get("workspace_profile") or c.get("github_parent")
                or c.get("auth_method") in {"gh_account", "gh_repository"})


class SyncedSecrets:
    """The app's own credential store, as seen by sync. Logins held by other tools are not listed."""

    @staticmethod
    def identities(db):
        found = []
        for c in db.rows("connections"):
            if c.get("auth_method") == "gh_account" and c.get("identity"):
                found.append(GITHUB_CLI_LOGIN + c["identity"].casefold())  # Shared by share_github_logins.
                continue
            if has_synced_login(c):
                found.append(c.get("credential_key", c["id"]))
        found += [entry["credential"] for entry in db.rows("auth_clients") if entry.get("credential")]
        return list(dict.fromkeys(found))

    @staticmethod
    def read(identity):
        return connectors._secret(identity)

    @staticmethod
    def store(identity, secret):
        connectors._store().access("store", identity, secret)

    @staticmethod
    def delete(identity):
        connectors._store().access("delete", identity)


def digest(*values):
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def required(data, key, limit=100000):
    value = data.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"Enter a valid {key}.")
    return value.strip()


TERMINAL = {"closed", "dismissed", "skipped", "done"}
# An owner silent this long is taken over automatically. See "Automatic takeover" in instances-and-sync.md.
TAKEOVER_SECONDS = 900
BUSY = {"sending", "uncertain"}
BUG_KINDS = {"bug", "bugfix"}
CODE_KINDS = BUG_KINDS | {"coding", "code"}
# Ticket board: the agent review loop. See docs/specs/ticket-board.md.
REVIEW_ROUNDS = 3
REVIEW_ERRORS = 2
# Proposals that carry the full files of a fix.
BRANCH_OPERATIONS = {"open pull request", "publish branch"}
# Proposals the app fills in from work that was already reviewed.
UNREVIEWED_OPERATIONS = {"calendar_event", "create issue", "create pull request"}


def valid_priority(value):
    if value not in inbox.PRIORITIES:
        raise ValueError("Choose Urgent, High, Medium or Low.")
    return value


def unpromoted(t):
    """A ticket nobody has started: waiting for inspection, or inspected and found not worth doing."""
    return t["status"] == "backlog" or (t["status"] == "skipped" and bool(t.get("declined")))


def own_open_pull_request(raw, check_state=True):
    """The connected account's own pull request event (not a comment on it). See task-workflow.md."""
    context = raw.get("context") or {}
    return bool(
        str(raw.get("key", "")).startswith("issue:")
        and context.get("is_pull_request")
        and raw.get("authored")
        and not raw.get("owned")
        and raw.get("destination")
        and (not check_state or context.get("state") == "open")
    )


# A run that failed because a deleted app build took its files with it. See desktop-runtime.md.
MISSING_APP_FILE = re.compile(r"No such file or directory: '[^']*\.app/Contents/")
