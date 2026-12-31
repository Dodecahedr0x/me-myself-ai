"""Fresh CLI inference and file preparation for a single app-owned task.

Other modules and the tests use the package's names, for example worker.run_agent. Three helpers are also
replaced on the package in tests and evaluations, so submodules call them as worker._fetch_remote,
worker._replace_file and worker._git (the last in git._location only)."""

import shutil  # noqa: F401
import subprocess  # noqa: F401
import sys  # noqa: F401

from prompts import INSTRUCTIONS  # noqa: F401

from .cli import (  # noqa: F401
    DESKTOP_CLI_DIRS, MCP_NAME, PROVIDERS, _executable, build_prompt, cli_inventory, default_provider,
    run_agent,
)
from .contract import _SCHEMAS  # noqa: F401
from .errors import AgentTimeout, CheckoutTimeout, CommandBudgetSpent, WorkerError, WorkerStopped  # noqa: F401
from .files import (  # noqa: F401
    _replace_file, apply_worktree_edits, apply_worktree_files, worktree_context,
)
from .git import (  # noqa: F401
    _fetch_remote, _git, _location, _network_env, checkout_origin, checkout_remote, normalize_origin,
)
from .handover import MAX_BUNDLE, export_worktree, import_worktree  # noqa: F401
from .limits import (  # noqa: F401
    AGENT_TIMEOUT, MAX_CONTEXT, MAX_EDIT_FILE, MAX_EDITS, MAX_FILE, MAX_FILES, MAX_INPUT, MAX_NAMED_CONTEXT,
    MAX_NAMED_FILE, MAX_OUTPUT, MAX_SAVED_CONTEXT, MAX_SAVED_EDITS,
)
from .processes import _tracked, stop_all, stopping  # noqa: F401
from .refresh import refresh_worktree  # noqa: F401
from .sandbox import _sandbox_args, run_command  # noqa: F401
from .validation import PROJECT_DOTFILES, _validate, _validate_files  # noqa: F401
from .worktrees import (  # noqa: F401
    check_checkout_root, clone_checkout, prepare_worktree, resume_worktree, set_aside_worktree, worktree_head,
)
