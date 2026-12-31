"""Git commands: isolated ones for app-owned clones, and network ones with the user's own setup."""

import base64
import os
from pathlib import Path
import re
import subprocess

import worker

from .errors import CheckoutTimeout, WorkerError


def _git(repo, *args, env=None):
    try:
        proc = subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-C", str(repo), *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=60,
            env={
                "PATH": os.defpath,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_AUTHOR_NAME": "MeMyselfAI", "GIT_AUTHOR_EMAIL": "memyselfai@localhost",
                "GIT_COMMITTER_NAME": "MeMyselfAI", "GIT_COMMITTER_EMAIL": "memyselfai@localhost",
                **(env or {}),
            },
        )
    except subprocess.TimeoutExpired as exc:
        raise CheckoutTimeout(f"Git timed out accessing {repo}. Check for a macOS folder access request, then retry.") from exc
    except OSError as exc:
        raise WorkerError("Git could not be started. Check the Git installation, then retry.") from exc
    if proc.returncode:
        if b"permission denied" in proc.stderr.lower() or b"operation not permitted" in proc.stderr.lower():
            raise WorkerError(f"Git cannot access {repo}. Check MeMyselfAI's folder permissions, then retry.")
        raise WorkerError(
            "Git could not prepare the isolated checkout. Check the repository and task branch."
        )
    return proc.stdout


def _location(repo, flag):
    value = os.fsdecode(worker._git(repo, "rev-parse", flag)).rstrip("\n")
    return (repo / value).resolve(strict=True)


def _succeeds(repo, *args):
    try:
        _git(repo, *args)
    except WorkerError:
        return False
    return True


_NETWORK_ENV = {"GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": "file:git:http:https:ssh"}


def _network_env(remote, token=None):
    """The user's environment for a network Git command. A synced GitHub login, when given, is sent as an HTTP
    header for https://github.com only, through the environment so it never appears in arguments or config."""
    env = {**os.environ, **_NETWORK_ENV}
    if token and str(remote).startswith("https://github.com/"):
        basic = base64.b64encode(("x-access-token:" + token).encode()).decode()
        env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http.https://github.com/.extraheader",
                   GIT_CONFIG_VALUE_0="AUTHORIZATION: basic " + basic)
    return env


def _fetch_remote(clone, remote, ref, target, token=None):
    """Fetch one ref from the user's real remote with their own Git setup and credentials. Reads only."""
    if not remote:
        return False
    try:
        proc = subprocess.run(["git", "-C", str(clone), "fetch", "--quiet", "--no-tags", "--", remote,
                               f"+{ref}:{target}"], capture_output=True, timeout=120, stdin=subprocess.DEVNULL,
                              env=_network_env(remote, token))
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


def normalize_origin(url):
    """github.com/owner/repo for SSH, HTTPS and scp-like remote URLs."""
    url = url.strip()
    if url.startswith("/") or url.startswith("file://"):
        path = url[len("file://"):] if url.startswith("file://") else url
        path = path.rstrip("/")
        return "file://" + (path[:-4] if path.endswith(".git") else path)
    match = re.fullmatch(r"(?:[\w.+-]+@)?([\w.-]+):(?!//)(.+)", url)
    if match:
        host, path = match.groups()
    else:
        match = re.fullmatch(r"[a-z+]+://(?:[^@/]+@)?([^/:]+)(?::\d+)?/(.+)", url)
        if not match:
            return ""
        host, path = match.groups()
    path = path.strip("/")
    if path.endswith(".git"):
        path = path[:-4]
    return (host + "/" + path).casefold()


def checkout_origin(path):
    try:
        return normalize_origin(os.fsdecode(_git(Path(path), "remote", "get-url", "origin")))
    except (WorkerError, OSError):
        return ""


def checkout_remote(path):
    try:
        return os.fsdecode(_git(Path(path), "remote", "get-url", "origin")).strip()
    except (WorkerError, OSError):
        return ""
