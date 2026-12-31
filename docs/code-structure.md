# Code structure

This page says where code goes. The [coverage table](specs/README.md) connects each file to the feature it implements.

```mermaid
flowchart TD
    Server["server.py: HTTP, session, routes"] --> Engine
    UI["ui/: dashboard page"] -->|/api| Server
    Agents["Agents over MCP"] -->|app_mcp.py| Engine
    subgraph Engine["engine/: one Engine class, one module per responsibility"]
        Core["core.py: state and scheduler loop"]
        Find["sources.py, discovery.py: from activity to tasks"]
        Prepare["preparation.py, evidence.py, inference.py: a proposal"]
        Review["review.py: agent review"]
        Trust["trust.py: what may run alone"]
        Deliver["delivery.py: the only external writes"]
        Core --> Find --> Prepare --> Review --> Trust --> Deliver
    end
    Engine --> Worker["worker/: agent CLIs, sandbox, worktrees"]
    Engine --> Connectors["connectors.py, google_workspace.py, workspace_bridge.py"]
    Engine --> Sync["sync.py: paired instances"]
    Engine --> Store[("store.py: SQLite")]
```

## The engine

`Engine` is one object, because its parts share one database, one dispatch lock and one scheduler. Each part is a mixin class in its own module. `engine/core.py` puts them together. A method name must be unique across the modules.

| Module | Responsibility |
| --- | --- |
| `core.py` | Startup, shutdown, settings and the scheduler loop. `tick` is a list of named steps. |
| `common.py` | Constants and helpers that several modules use. |
| `projects.py`, `checkouts.py` | Projects and their repositories. Checkouts and GitHub logins shared between instances. |
| `sources.py`, `discovery.py`, `pull_requests.py` | Reads accounts, decides what an event asks for, and tracks the user's issues and pull requests. |
| `overlaps.py` | Lets tasks on one thread take turns, and replaces older replies. |
| `tasks.py` | Creates, saves, resumes and closes tasks. |
| `evidence.py`, `preparation.py`, `inference.py`, `review.py` | Collects the agent's context, prepares a proposal, runs one agent, and has a second agent check it. |
| `trust.py`, `delivery.py` | Decides which writes may run without the user, and sends them. Only `delivery.py` starts an external write. |
| `actions.py`, `task_actions.py`, `project_actions.py`, `connection_actions.py`, `setup.py` | What the user can do in the dashboard. |
| `dashboard.py`, `skills.py`, `capacity.py` | What the dashboard reads, the Markdown instructions, and which instance does the work. |

To add a dashboard operation, write a small handler and add it to the table of its module, for example `TASK_CHANGES` in `task_actions.py`. The table decides whether the operation runs inside the dispatch lock and transaction.

## Prompts

`prompts/` holds every text that the app gives to an agent. `roles.py` has the instructions for each role, `guidance.py` the instructions for one step, and `hermes.py` the text for the orchestrator. Do not write prompt text in other modules.

## The worker

`worker/` runs one agent or one command. Other modules use only the names that `worker/__init__.py` exports.

| Module | Responsibility |
| --- | --- |
| `contract.py`, `validation.py` | The response schema of each role, and the checks on each response, path and edit. |
| `cli.py`, `processes.py` | Runs Claude Code or Codex, and stops running processes when the app quits. |
| `sandbox.py` | Runs a task command without network and outside the user's files. |
| `git.py`, `worktrees.py`, `refresh.py`, `files.py`, `handover.py` | Git access, task worktrees, moving a fix to a new base, file context and edits, and moving a worktree to another instance. |

## The dashboard page

The page has no build step. `ui/index.html` loads plain scripts in order, and they share one global scope, so a script can use only the top-level values of the scripts before it. The folder stays flat, because the server serves only names without a slash.

| Script | Responsibility |
| --- | --- |
| `base.js`, `state.js`, `dialog.js` | Escaping, icons and formatting. The page state and requests. Dialogs. |
| `projects.js`, `tasks.js`, `proposal.js`, `ticket-log.js`, `task-detail.js` | Parts that several pages show. |
| `inbox.js`, `board.js`, `activity.js`, `memory.js`, `connections.js`, `settings.js`, `setup.js`, `assistant.js` | One page or panel each. |
| `shell.js` | Navigation and the page frame. |
| `actions.js` | The table of button actions. |
| `app.js` | Page events, keyboard and startup. It loads last. |

Put each value from the workspace through `esc` before it goes into HTML.

## Rules for new code

- Put code in the module that owns the responsibility. Add a module when a new responsibility appears, not when a file gets long.
- Choose between operations with a table of handlers, not a chain of `if op ==`.
- Give each step of a long function a name that a reader understands without opening it. Aim for a cyclomatic complexity of at most 10 and a cognitive complexity of at most 15. A flat list of checks may be a little over.
- `engine/`, `worker/` and `prompts/` are copied by `scripts/build-app.sh`, `Dockerfile`, `deploy/install-vps.sh` and `vps_setup.py`. A new folder must be added to all four.
