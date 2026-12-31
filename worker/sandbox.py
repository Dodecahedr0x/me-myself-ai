"""Runs a task command inside a kernel-enforced sandbox."""

import contextlib
import os
from pathlib import Path
import selectors
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time

import toolchains

from .errors import WorkerError
from .limits import AGENT_TIMEOUT
from .processes import _tracked
from .validation import _string

MAX_COMMAND_OUTPUT = 12 * 1024


# The inference process holds provider credentials. Commands run separately with
# a fresh environment and a kernel-enforced filesystem and network boundary.
_COMMAND_PROFILE = """
(version 1)
(deny default)
(import "system.sb")
(allow process-exec process-fork sysctl-read)
(allow signal (target same-sandbox))
(allow file-read-metadata)
(allow file-read* file-map-executable
    (subpath "/bin") (subpath "/usr/bin") (subpath "/usr/libexec")
    (subpath "/Library/Developer/CommandLineTools") (subpath "/Applications/Xcode.app")
    (literal "/Library/Preferences/com.apple.dt.Xcode.plist") (literal (param "XCRUN_CACHE"))
    (subpath "/private/var/select") (literal "/private/var/db/xcode_select_link")
    (subpath "/opt/homebrew/bin") (subpath "/opt/homebrew/opt") (subpath "/opt/homebrew/Cellar")
    (subpath "/usr/local/bin") (subpath "/usr/local/opt") (subpath "/usr/local/Cellar"))
(allow file-read* file-write* file-map-executable
    (subpath (param "WORK")) (subpath (param "TEMP")))
(deny file-read* (with errno ENOENT)
    (literal "/opt/homebrew/etc/gitconfig") (literal "/usr/local/etc/gitconfig")
    (literal "/opt/homebrew/etc/openssl@3/openssl.cnf") (literal "/usr/local/etc/openssl@3/openssl.cnf"))
(allow file-read* file-map-executable (subpath (param "TOOLS")))
(allow file-read* file-write* file-map-executable (subpath (param "CACHE")))
(deny file-write* (subpath (param "METADATA")))
(deny file-write-unlink (literal (param "WORK")))
"""

# Only fixed dependency fetches get this. See "Toolchains and dependencies" in docs/specs/local-agent.md.
_NETWORK_PROFILE = """
(allow network-outbound system-socket)
(allow file-read* (literal "/private/etc/resolv.conf") (literal "/private/etc/hosts")
    (literal "/private/etc/services") (literal "/private/etc/protocols") (subpath "/private/etc/ssl")
    (subpath "/private/var/run/resolv.conf") (literal "/etc/resolv.conf"))
(allow mach-lookup (global-name "com.apple.dnssd.service") (global-name "com.apple.trustd")
    (global-name "com.apple.trustd.agent") (global-name "com.apple.SystemConfiguration.configd")
    (global-name "com.apple.SystemConfiguration.DNSConfiguration") (global-name "com.apple.networkd"))
"""


def _sandbox_args(workdir, temp, command, *, tools=None, cache=None, network=False, cwd=None):
    """The kernel-enforced sandbox for a task command: sandbox-exec on macOS, bubblewrap on Linux. Both allow
    reading system toolchains, writing only the task folder and a disposable temp folder, keep the clone's Git
    metadata read-only and deny the network. See "Command sandbox" in docs/specs/local-agent.md."""
    workdir, temp = Path(workdir), Path(temp)
    # Unset folders become an empty path inside the disposable temp folder.
    tools = Path(tools) if tools else temp / "no-tools"
    cache = Path(cache) if cache else temp / "no-cache"
    cwd = Path(cwd) if cwd else workdir
    if sys.platform == "darwin":
        return _seatbelt_args(workdir, temp, command, tools, cache, network, cwd)
    return _bubblewrap_args(workdir, temp, command, tools, cache, network, cwd)


def _seatbelt_args(workdir, temp, command, tools, cache, network, cwd):
    return ["/usr/bin/sandbox-exec", "-D", "WORK=" + str(workdir),
            "-D", "TEMP=" + str(temp), "-D", "METADATA=" + str(workdir / ".git"),
            "-D", "XCRUN_CACHE=" + str(temp.parent / "xcrun_db"),
            "-D", "TOOLS=" + str(tools), "-D", "CACHE=" + str(cache),
            "-p", _COMMAND_PROFILE + (_NETWORK_PROFILE if network else ""),
            "/bin/sh", "-c", ("cd " + shlex.quote(str(cwd)) + " && " if cwd != workdir else "") + command]


def _bubblewrap_args(workdir, temp, command, tools, cache, network, cwd):
    bwrap = shutil.which("bwrap", path="/usr/bin:/bin:/usr/local/bin")
    if not bwrap:
        raise WorkerError("Task commands on Linux need bubblewrap. Install it with apt-get install bubblewrap, "
                          "then retry.")
    # A fresh user, network, PID, IPC and UTS namespace. Only /usr and the dynamic loader's links are visible
    # from the host, so the service's home, data folder, credentials and other processes are not.
    args = [bwrap, "--unshare-all", *(["--share-net"] if network else []), "--die-with-parent", "--new-session",
            "--ro-bind", "/usr", "/usr"]
    for name in ("bin", "sbin", "lib", "lib32", "lib64"):
        path = Path("/" + name)
        if path.is_symlink():
            args += ["--symlink", os.readlink(path), str(path)]
        elif path.is_dir():
            args += ["--ro-bind", str(path), str(path)]
    for path in ("/etc/alternatives", "/etc/ld.so.cache", "/etc/ld.so.conf", "/etc/ld.so.conf.d", "/etc/ssl/certs",
                 "/etc/ca-certificates", "/etc/localtime", "/opt",
                 *(("/etc/resolv.conf", "/etc/hosts", "/etc/nsswitch.conf", "/etc/services", "/etc/protocols",
                    "/etc/ssl/openssl.cnf") if network else ())):
        args += ["--ro-bind-try", path, path]
    args += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
             "--bind", str(temp), str(temp), "--bind", str(workdir), str(workdir)]
    if (workdir / ".git").exists():
        args += ["--ro-bind", str(workdir / ".git"), str(workdir / ".git")]
    if tools.is_dir():
        args += ["--ro-bind", str(tools), str(tools)]
    if cache.is_dir():
        args += ["--bind", str(cache), str(cache)]
    return args + ["--chdir", str(cwd), "/bin/sh", "-c", command]


def _command_env(temp, tools, cache, network):
    installed = toolchains.bin_paths(tools) if tools else []
    fallback = toolchains.fallback_paths(tools) if tools else []
    env = {"HOME": str(temp), "TMPDIR": str(temp),
           "PATH": ":".join([*installed, "/opt/homebrew/bin:/usr/local/bin", os.defpath, *fallback]),
           "LANG": "en_US.UTF-8", "OPENSSL_CONF": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_TERMINAL_PROMPT": "0", **(toolchains.cache_env(tools, cache) if tools and cache else {})}
    if network:
        env.pop("OPENSSL_CONF")
    return env


def _output_until(process, selector, deadline):
    """The tail of the output until the process ends or the deadline passes, then stop its whole group.
    Returns the output, whether it was cut and whether the process ran out of time."""
    output = bytearray()
    truncated = False
    selector.register(process.stdout, selectors.EVENT_READ)
    try:
        while time.monotonic() < deadline:
            if not selector.select(max(0, deadline - time.monotonic())):
                break
            chunk = os.read(process.stdout.fileno(), 32768)
            if not chunk:
                process.wait(timeout=max(0, deadline - time.monotonic()))
                break
            output.extend(chunk)
            if len(output) > MAX_COMMAND_OUTPUT:
                truncated = True
                del output[:-MAX_COMMAND_OUTPUT]
        timed_out = process.poll() is None or time.monotonic() >= deadline
    except subprocess.TimeoutExpired:
        timed_out = True
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
    return output, truncated, timed_out


def run_command(workdir, command, *, tools=None, cache=None, network=False, cwd=None, timeout=None):
    """Run a local preparation command, retaining the tail of its combined output. Installed toolchains in tools
    come first on PATH, read-only, and the task's dependency cache is writable. Only fixed dependency fetches
    set network."""
    _string(command, "local command", limit=8192)
    workdir = Path(workdir).resolve(strict=True)
    if cache:
        Path(cache).mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="memyselfai-command-") as scratch:
        temp = Path(scratch).resolve()
        args = _sandbox_args(workdir, temp, command, tools=tools, cache=cache, network=network, cwd=cwd)
        env = _command_env(temp, tools, cache, network)
        try:
            process = subprocess.Popen(args, cwd=workdir, env=env, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as exc:
            raise WorkerError("Could not launch the sandbox for this task command.") from exc
        deadline = time.monotonic() + (timeout or AGENT_TIMEOUT)
        with process, _tracked(process), selectors.DefaultSelector() as selector:
            output, truncated, timed_out = _output_until(process, selector, deadline)
        text = output.decode("utf-8", errors="replace")
        if args[0].endswith("bwrap") and process.returncode == 1 and text.startswith("bwrap: "):
            # bubblewrap itself failed before the command ran, for example under a container's seccomp policy.
            raise WorkerError("Could not start the Linux sandbox for this task command: " + text.strip()[:200])
        return dict(exit_code=process.returncode, timed_out=timed_out, truncated=truncated, output=text)
