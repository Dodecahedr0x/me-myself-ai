# Local desktop runtime

**Status** — Implemented for macOS. Covers [US-04, US-05, US-14, US-15 and US-16](../user-stories.md) at the runtime boundary. [App updates](app-updates.md) specifies how the app installs a new version. [Instances and sync](instances-and-sync.md) specifies the headless Linux service and one workspace on several instances.

## Purpose

The user opens one Mac app and gets the full workspace. The app continues to work while its window is closed. When the user quits, all work stops safely and continues at the next start.

## Processes and data

An AppKit window shows the dashboard in WebKit. The app starts a Python service on a random loopback port. The service uses only the standard library of Python.

```mermaid
flowchart LR
    Window[AppKit window with WebKit] -->|Loopback, session secret| Service[Python service]
    Menu[Menu bar icon] -->|Open, restart, quit| Window
    Service --> Data[(SQLite and Markdown in Application Support)]
    Service --> Keychain[Keychain]
    Service --> Agents[Claude Code or Codex agents]
    Service --> Connector[Google connector over stdio]
    Service --> Providers[Mail, Slack and GitHub]
    Service -->|Notification lines| Window
```

- A secret for each launch starts a local browser session. Each read of the state needs that session. Each change also needs a request token.
- Only one process at a time owns a data directory.
- SQLite contains the projects, source events, tasks, delivery state, project rules, questions and activity history. The database is in the Application Support directory of the user.
- The active workflow and style instructions are also available as Markdown.
- Secrets are in Keychain.
- The app starts empty and in dry mode. The user can load an explicit sample workspace. It has synthetic activity and a delivery sink that is local only. Thus the user can try the approval flow before the first connection.

## Window, menu bar and notifications

When the user closes the window, the scheduler continues to operate. When the user quits the app, the scheduler stops.

The logo of the app is in the menu bar and always shows the state of the services. It is a monochrome template, so it agrees with a light or dark menu bar.

| State | Icon |
| --- | --- |
| The services run. | Full strength. |
| The services start or stop. | Dimmed. |
| The services are stopped. | Dimmed, with a small dot. |

The menu shows the state in words and the state of app updates. It has the commands **Open Dashboard**, **Restart Services**, **Check for Updates…** and **Quit MeMyselfAI**.

The app posts a macOS notification when a task needs the user or when a dispatched task is complete. See [notifications](dashboard.md#notifications).

## Quit and restart

When the user quits, the app shows that it stops the services, and it waits until the service exits.

1. The service hands idle work to a paired instance that it saw in the last minute. It skips all other instances. This step has a time limit of 20 seconds.
2. The service stops each agent and each task command immediately. It does not wait for them to complete.
3. The service exits. If it does not exit in 30 seconds, the app stops it by force.

An interrupted agent run is not a failure. Its task stays in the state “working”, and the service puts it in the queue again at the next start.

An offline paired instance does not delay the quit. The service stops a connection to an instance after 5 seconds without an answer. After the connection is made, the exchange has a limit of 30 seconds.

```mermaid
stateDiagram-v2
    [*] --> Starting: The app opens
    Starting --> Running: The dashboard loads
    Starting --> Stopped: The service cannot start
    Running --> Stopping: The user quits
    Running --> Starting: Restart Services
    Running --> Stopped: The service exits
    Stopped --> Starting: Restart Services or Try Again
    Stopping --> [*]: The service exits, or 30 seconds pass
```

A copy in Applications updates itself from GitHub releases and restarts with the new version. See [app updates](app-updates.md).

## The runtime copy

A user can start the app from a build in a temporary checkout. A different program can delete that checkout while the app operates. Agentbox does this with the worktrees of completed tasks. For this reason, the service operates from a copy.

```mermaid
flowchart TD
    Launch[The app starts the service] --> Seal{Signature seal in the bundle?}
    Seal -->|No| Place[Run in place]
    Seal -->|Yes| Lock{Is the workspace lock free?}
    Lock -->|No| Busy[Report that the workspace is open and exit]
    Lock -->|Yes| Same{Is the copy of this build complete?}
    Same -->|Yes| Copy[Run from the copy]
    Same -->|No| Make[Copy Resources and Helpers, then remove older copies]
    Make -->|Success| Copy
    Make -->|Failure| Bundle[Run from the bundle and log the reason]
```

- At launch, the service copies Resources and Helpers from the bundle into `app-runtime/<build>` in the data directory. It operates from that copy.
- The hash of the code signature seal identifies the build.
- A new build replaces the copy, and the service removes older copies.
- The service refreshes the copy only if no other process holds the workspace lock. If a different process holds the lock, the service starts from the bundle, reports that the workspace is open and exits.
- A folder without a signature seal, such as a source checkout, operates in place.
- If the copy fails, the service operates from the bundle and logs the reason.

A task can fail because a file in an app bundle is missing. After a restart, the service puts such a task in the queue again.

## Polls and sync windows

While the app operates, it polls each connected source one time each minute. There is one exception. If a GitHub account has more than 12 repositories, the interval for each repository is 5 seconds multiplied by the number of repositories.

- **First connection.** The app scans the last three hours. If the first read of a Gmail account finds nothing from other people, the app reads a longer period. See [first run](simpler-workspace.md#first-run).
- **Normal sync.** The scan starts at the last successful cursor. For mail, Slack and GitHub connections, one scan has a maximum of three hours. The app repeats the scan until it reaches the current time.
- **Google accounts.** Each service of a Google account has its own cursor. A normal scan of a Google service never goes back more than three hours. Thus the app does not read older Google activity after a longer stop.
- **Report of a miss.** The app always uses the fixed interval of three hours from the [recovery specification](activity-and-improvement.md#report-a-miss).

At intervals, the app examines stored activity that caused no task again, to find follow-ups. It does not examine an unchanged closed item again.

The app stores the identity of each event and each receipt. Thus a retry cannot make a duplicate delivery without a warning. If the result of a write is uncertain, the user must record the outcome before a new try.

## Agents and the AI CLI

In the app, the user can:

- create tasks, and connect projects to Git repositories
- examine the edits in a worktree
- answer questions, and approve one version of a draft
- change instructions
- select an AI CLI and configure connections
- set decision rules for each project
- report a miss.

Each inference role starts the selected Claude Code or Codex CLI locally. The CLI uses its configured AI service to process the task context that the app supplies. If the selected program or its login is not available, the app keeps the work. It also shows the error and a retry action. An external message always uses the account and the destination of its source event.

Settings shows if each supported CLI is installed. At the first launch, or after an upgrade from a workspace that used a model setting, the app selects a CLI:

1. If Claude Code is installed, the app selects it.
2. If only Codex is installed, the app selects Codex.
3. If none is installed, the app suggests Claude Code.

The upgrade changes the saved setting in place. It keeps the delivery mode, the tasks, the drafts and the history. After the user selects a provider, each subsequent run uses it until the user changes it.

The user can reject a suggestion for the writing style or restore the revision before an active one. The investigation of a miss has links to the recovered tasks.

## Work on bugs

For a bug task, the executor shows each of these operations as a separate proposal:

1. It creates the issue.
2. It publishes a branch with its exact file replacements.
3. It opens the linked pull request.
4. It notifies the reporter.

Before the notification, the executor makes sure that these items are correct: the open issue, the approved revision, the repository, the branch and the mergeability.

A coding agent prepares limited edits of text files. It runs local builds and tests in the private clone of its task. The app records each command, its output and its exit status in the activity of the task. The [local agent contract](local-agent.md) specifies the permissions for files and the network.

A source thread can contain a link to a GitHub issue or pull request. The task agent can read that item and its recent comments through the workspace GitHub connection for that exact repository. The app records the read, or the gap in coverage, in the activity log. Such an explicit read does not make the time window of a recovery scan longer.

## Google connector

The macOS build contains the published Google Workspace extension v0.0.8 and a Node.js runtime. The build script compares the checksum of the runtime. The Python service starts the connector over stdio and calls specified tools for the connected account. Each profile keeps its encrypted credentials in a directory that is private to the app. Between sessions, its encryption key is in Keychain. See the [connector release](https://github.com/gemini-cli-extensions/workspace/releases/tag/v0.0.8).

## Acceptance criteria

The tests use isolated temporary data, deterministic model fixtures and local delivery adapters. They send no messages to live accounts.

1. A read of the state without a session fails. A change without the request token fails. The launch secret operates one time. (`tests/test_http.py`)
2. Two approvals of one version at the same time cause one delivery. (`tests/test_engine.py`)
3. After a crash, an uncertain write waits until the user records the outcome. (`tests/test_engine.py`)
4. Work that belongs to another person stops before delivery. (`tests/test_engine.py`)
5. After the user answers a question, the task continues, and independent work continues before the answer. (`tests/test_engine.py`)
6. The user can approve and restore a Markdown revision. A report of a miss recovers work in more than one project. (`tests/test_engine.py`)
7. At a quit, the service stops all agents immediately, and it does not record a failure. (`tests/test_worker_stop.py`)
8. After the deletion of the app build, the service continues to operate from its copy. A new build replaces the old copy, and an unsigned folder operates in place. (`tests/test_launch_service.py`)
9. After a restart, a task that failed because of missing app files goes to the queue again. (`tests/test_engine.py`)
10. An upgrade of the CLI setting keeps the delivery mode and the drafts. The next run uses the selected provider. (`tests/test_engine.py`)
11. A Slack request with a link to a project issue reads that issue before the agent writes a draft. (`tests/test_engine.py`)
12. Four separate approvals complete a bug task and notify the reporter. (`tests/test_bug_integration.py`)
13. A restart deletes abandoned Google profiles and keeps the connected profile. (`tests/test_workspace_bridge.py`)
