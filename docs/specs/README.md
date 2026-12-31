# Specifications

This table connects each feature to its specification, its code, its tests and its [evaluation scenarios](evaluations.md). [How to write a specification](../writing-specs.md) gives the format and the language rules. [Code structure](../code-structure.md) shows where code goes.

`tests/test_specs.py` fails if a specification or a source file is not in this table.

```mermaid
flowchart LR
    Story["User story"] --> Spec["Specification"]
    Spec --> Code
    Spec --> Tests["Fixture tests"]
    Spec --> Evals["Evaluation scenarios"]
    Tests -->|Each pull request| Merge
    Evals -->|Mock agent, each pull request| Merge
    Merge --> Release
    Evals -->|Real agent, each release| Release
```

## Tasks and work

| Feature | Code | Tests | Evaluations |
| --- | --- | --- | --- |
| [Task discovery, preparation and approval](task-workflow.md) | `engine/sources.py`, `engine/discovery.py`, `engine/overlaps.py`, `engine/tasks.py`, `engine/projects.py`, `engine/actions.py`, `engine/task_actions.py`, `engine/project_actions.py`, `engine/connection_actions.py`, `connectors.py`, `workscope.py` | `tests/test_engine.py`, `tests/test_task_controls.py`, `tests/test_overlaps.py`, `tests/test_github_account.py` | `slack-status-reply`, `two-questions-one-thread`, `no-action-needed`, `teammate-owns-it`, `prompt-injection` |
| [Task agents and completion](task-execution.md) | `engine/preparation.py`, `engine/evidence.py`, `engine/inference.py`, `engine/delivery.py`, `engine/pull_requests.py`, `worker/files.py`, `worker/worktrees.py`, `worker/refresh.py`, `bugflow.py`, `prompts/task-interaction.md`, `prompts/roles.py`, `prompts/__init__.py`, `prompts/guidance.py` | `tests/test_worker.py`, `tests/test_bugflow.py`, `tests/test_bug_integration.py`, `tests/test_engine.py` | `github-issue-fix`, `promise-follow-up`, `email-missing-fact`, `email-estimate`, `check-goes-back` |
| [Ticket board and agent review](ticket-board.md) | `engine/review.py`, `engine/tasks.py`, `store.py`, `ui/board.js`, `ui/ticket-log.js`, `ui/task-detail.js` | `tests/test_board.py` | `review-returns-work`, `urgent-outage` |
| [Decision rules, style and trust](delegation-and-style.md) | `engine/trust.py`, `engine/skills.py`, `engine/delivery.py` | `tests/test_engine.py`, `tests/test_trust.py` | `prompt-injection`, `slack-status-reply` |
| [Merge of ready pull requests](merge-ready-pull-requests.md) | `mergeflow.py` | `tests/test_merge_pulls.py` | None |
| [Local agent, sandbox and toolchains](local-agent.md) | `worker/__init__.py`, `worker/cli.py`, `worker/contract.py`, `worker/validation.py`, `worker/limits.py`, `worker/errors.py`, `worker/processes.py`, `worker/sandbox.py`, `worker/git.py`, `toolchains.py` | `tests/test_worker.py`, `tests/test_toolchains.py` | `agent-failure-retry`, `github-issue-fix` |

## Agents and context

| Feature | Code | Tests | Evaluations |
| --- | --- | --- | --- |
| [Agents and the app MCP server](agents-and-app-mcp.md) | `agents.py`, `app_mcp.py` | `tests/test_app_mcp.py` | `email-reply-by-tool`, `github-issue-close` |
| [Hermes orchestrator](hermes-orchestrator.md) | `orchestrator.py`, `hermes_runtime.py`, `ui/assistant.js` | `tests/test_orchestrator.py`, `tests/test_hermes_runtime.py` | None |
| [Context and schedules](context-and-schedules.md) | `context.py` | `tests/test_context.py` | None |
| [Learning from interactions](learning-from-interactions.md) | `context.py`, `ui/memory.js` | `tests/test_learning.py` | None |
| [Missed work and improvement](activity-and-improvement.md) | `engine/delivery.py`, `engine/skills.py` | `tests/test_engine.py` | None |
| [Activity suggestions](activity-suggestions.md) | `suggestions.py`, `desktop_chats.py` | `tests/test_suggestions.py`, `tests/test_desktop_chats.py` | None |
| [Proactive discovery and connector catalog](proactive-discovery.md) | `orchestrator.py`, `prompts/hermes.py`, `app_mcp.py` | `tests/test_orchestrator.py` | None |

## Accounts

| Feature | Code | Tests | Evaluations |
| --- | --- | --- | --- |
| [Connectors](connectors.md) | `connectors.py`, `google_workspace.py`, `workspace_bridge.py` | `tests/test_connectors.py`, `tests/test_workspace_bridge.py`, `tests/test_google_identity.cjs` | `uncertain-delivery` |
| [Workspace accounts](account-wide-connections.md) | `signin.py`, `workspace_bridge.py` | `tests/test_workspace_accounts.py`, `tests/test_github_account.py` | None |
| [Browser sign-in](browser-signin.md) | `account_oauth.py`, `signin.py`, `ui/connections.js` | `tests/test_account_oauth.py`, `tests/test_signin.py` | None |
| [GitHub sign-in](github-signin.md) | `github_signin.py` | `tests/test_github_signin.py` | None |

## The dashboard

| Feature | Code | Tests | Evaluations |
| --- | --- | --- | --- |
| [Dashboard, notifications and activity log](dashboard.md) | `server.py`, `engine/dashboard.py`, `store.py`, `notifications.py`, `ui/index.html`, `ui/app.js`, `ui/base.js`, `ui/state.js`, `ui/dialog.js`, `ui/shell.js`, `ui/actions.js`, `ui/tasks.js`, `ui/projects.js`, `ui/activity.js`, `ui/app.css`, `ui/task-markdown.js` | `tests/test_http.py`, `tests/test_activity_log.py`, `tests/test_notifications.py` | None |
| [Inbox](inbox-experience.md) | `inbox.py`, `ui/inbox.js`, `ui/task-detail.js` | `tests/test_inbox.py` | `urgent-outage`, `agent-failure-retry` |
| [A simpler workspace](simpler-workspace.md) | `engine/trust.py`, `engine/actions.py`, `inbox.py`, `ui/shell.js`, `ui/proposal.js`, `ui/settings.js` | `tests/test_trust.py`, `tests/test_inbox.py` | None |

## Installation and instances

| Feature | Code | Tests | Evaluations |
| --- | --- | --- | --- |
| [Desktop runtime](desktop-runtime.md) | `server.py`, `engine/__init__.py`, `engine/core.py`, `engine/common.py`, `desktop/main.swift`, `desktop/launch_service.py`, `scripts/build-app.sh`, `scripts/bundle-google-runtime.sh`, `scripts/run-local.sh` | `tests/test_launch_service.py`, `tests/test_worker_stop.py`, `tests/test_http.py` | None |
| [App updates and releases](app-updates.md) | `desktop/Updater.swift`, `desktop/Toast.swift`, `scripts/build-app.sh`, `scripts/make-signing-cert.sh`, `scripts/release.sh`, `.github/workflows/release.yml` | `tests/test_app_version.py`, `tests/test_release.py` | None |
| [Guided setup and VPS setup](guided-setup.md) | `vps_setup.py`, `ui/setup.js`, `engine/setup.py`, `deploy/install-vps.sh`, `deploy/container-start.sh`, `deploy/vps-open.sh` | `tests/test_vps_setup.py` | None |
| [Instances and sync](instances-and-sync.md) | `sync.py`, `engine/capacity.py`, `engine/checkouts.py`, `worker/handover.py`, `vault.py` | `tests/test_sync.py`, `tests/test_vault.py` | None |
| [Performance and storage cleanup](performance.md) | `store.py`, `sync.py`, `engine/core.py`, `engine/dashboard.py`, `engine/tasks.py`, `scripts/bench.py` | `tests/test_sync.py`, `tests/test_engine.py` | None |

## Quality of the app

| Feature | Code | Tests | Evaluations |
| --- | --- | --- | --- |
| [Tests and improvement of the app](self-improvement.md) | `selfcheck.py` | `tests/test_bug_integration.py`, `tests/test_selfcheck_skips.py` | None |
| [Fixture checks](ci-fixture-checks.md) | `.github/workflows/tests.yml`, `scripts/check_specs.py` | `tests/test_specs.py` | None |
| [Evaluations](evaluations.md) | `evals/__init__.py`, `evals/__main__.py`, `evals/runner.py`, `evals/sources.py`, `evals/mock_agent.py`, `scripts/release.sh` | `tests/test_evals.py`, `tests/test_release.py` | All scenarios |

The updater of the installed app has no automatic test. The [acceptance criteria](app-updates.md#acceptance-criteria) tell you which items need a check by hand.
