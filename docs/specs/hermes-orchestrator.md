# Hermes orchestrator

**Status** — Partly implemented. See [implementation status](#implementation-status) and [not implemented](#not-implemented). Covers [US-23, US-24 and US-30](../user-stories.md). The orchestrator runs the passes in [proactive discovery](proactive-discovery.md). It shares its setup, capabilities and the app MCP server with all other agents. [Agents, capabilities and the app MCP server](agents-and-app-mcp.md) describes them.

## Purpose

One long-lived orchestrator watches the full workspace. It reads the connected accounts, decides which items need action, and dispatches each item to a new task agent. It also monitors the tasks in progress and answers the user. The user can write to it in plain language and get updates from it. Projects that the orchestrator proposes are [not implemented](#not-implemented).

The orchestrator is [Hermes Agent](https://github.com/NousResearch/hermes-agent) by Nous Research. Hermes has the MIT license. It has persistent memory, skills that improve themselves, subagents, MCP tools and an Agent Client Protocol (ACP) server.

Hermes is part of the product. The user never installs, configures or updates it manually. Hermes decides which work is necessary. Task agents in Claude Code or Codex do the work, with one new agent for each task. The app enforces authority and does each send.

```mermaid
flowchart LR
    User[User prompt] --> Thread[Orchestrator thread]
    Thread --> Hermes["Hermes, one prompt at a time"]
    Hermes -->|"App MCP: read"| Store[("Activity, tasks, projects, rules")]
    Hermes -->|"App MCP: dispatch_task"| App[App]
    App -->|Session token for one task| Workers[Claude Code or Codex task agents]
    Workers -->|"App MCP: action tools"| Executor[Action executor]
    Executor -->|Dry mode| Inbox[Review in inbox]
    Executor -->|A rule permits, or the user approved| Sources[Connected accounts]
    Workers -->|Outcomes| Store
    Hermes -->|Replies and digests| Thread
```

## What the app manages

| Concern | Behavior |
| --- | --- |
| Install | The app installs a pinned Hermes version on the first run and on each new instance. The version goes into the data directory of the app. The app compares the checksum of the download and uses a private home (`HERMES_HOME`). Thus it never touches a `~/.hermes` that the user already has. Settings → Agents shows the progress and the failures, with a retry. See [Install](#install). |
| Configuration | The app writes the `config.yaml` of Hermes from the workspace settings. It writes the file again before each run, and this replaces any other change. |
| Model | Hermes uses the Claude or ChatGPT subscription of the user. See [Subscriptions](#subscriptions). |
| Process | The app runs Hermes one prompt at a time. See [Process](#process). |
| Health | The app reads the version with `hermes --version` when it reads the agent states. The minimum supported version is 0.23.3. Settings → Agents shows an older version as “Unsupported version”. It shows a missing or expired sign-in as “Sign in needed”, with the button **Sign in**. |
| Updates | The app updates Hermes only to a version that a MeMyselfAI release tested. It never runs `hermes update`. If an update fails, the previous version stays in use. |
| One active copy | Each instance has Hermes installed. Only the instance that owns the orchestrator runs it, under the [ownership protocol](instances-and-sync.md#ownership-protocol). |

### Subscriptions

- By default, Hermes uses the same subscription as the task agents. The user can select the other one in Settings → Agents.
- With the Claude subscription, Hermes uses the provider `anthropic` and the sign-in of Claude Code. On macOS, it reads the Keychain item `Claude Code-credentials`. This can show a macOS access prompt one time. Hermes writes refreshed tokens back to Claude Code.
- With the ChatGPT subscription, Hermes must have its own device sign-in in the private home, one time (`hermes auth add openai-codex`). It does not use `~/.codex/auth.json` automatically.
- The app offers the two sign-ins from Settings → Agents.
- An API key is an alternative.
- Each instance has its own sign-ins, and they do not sync. See [shared agent setup](agents-and-app-mcp.md#shared-agent-setup).

### Process

The app runs `hermes -z <prompt> -t memory,todo,session_search,memyselfai --ignore-rules` for each prompt. The app does not use the ACP mode of Hermes. In Hermes 0.13, ACP mode always enabled the coding toolset: terminal, file writes, browser and code execution. The configuration could not remove that toolset.

## Install

`hermes_runtime.py` contains the installer. `tests/test_hermes_runtime.py` tests it.

```mermaid
flowchart TD
    Start[App start, VPS installer or Retry install] --> Check{Are the pinned version and its extras installed?}
    Check -->|Yes| Command[Write the memyselfai-hermes command]
    Check -->|No| Uv[Download uv and compare the SHA-256]
    Uv --> Source[Download Hermes and compare the SHA-256]
    Source --> Sync["uv sync --frozen"]
    Sync --> Version{Does the new copy report the pinned version?}
    Version -->|Yes| Switch["Change the current link, delete the old version and the cache"]
    Switch --> Command
    Version -->|No| Failed["Keep the previous version, show the error and Retry install"]
    Uv -->|Error| Failed
    Source -->|Error| Failed
    Sync -->|Error| Failed
```

### Location

- All installed files are in `<data>/hermes-runtime`: a pinned uv, a Python 3.14 that uv manages, the Hermes source and its environment.
- The home of Hermes is `<data>/hermes`.
- The app looks for Hermes only there, and never on `PATH`. Thus the app does not use or change a Hermes that the user installed, or its `~/.hermes`.

### Pinned version and checksum

- Hermes 0.23.3 comes from the GitHub release archive of the tag `v0.23.3`. uv 0.13.9 comes from its release for the platform.
- Before the app unpacks a file, it compares each archive with a SHA-256 value in the code.
- The dependencies come from the `uv.lock` of Hermes (`uv sync --frozen`), with the extras `anthropic`, `mcp` and `web`.
- A source archive has no Git history. Thus the app writes the `install-stamp.json` of Hermes with the pinned version, the commit and `updateMechanism: external`. This value makes `hermes update` leave the copy to the app.
- uv ignores the uv configuration of the user. It keeps its cache and its Python in the runtime folder. The app deletes the cache after a successful install.
- The app refuses an archive that has a path or a link outside its folder.

### Time of the install

- On each start, the app examines the install in the background. If the pinned version or its extras are missing, the app installs them. This includes the first launch and app updates.
- The VPS installer does the same step as the service user before it starts the service.
- In Docker, the install occurs on the first start, into the `/data` volume.

### Updates and rollback

- The app installs a new version next to the old one.
- The `current` link changes only after the new `hermes --version` starts with `Hermes Agent v<pinned version>`.
- If an install or an update fails, the previous version continues to operate. Settings → Agents shows the error with **Retry install**.

### Platforms

The app installs Hermes on macOS with Apple silicon and Intel. It also installs Hermes on Linux with x86_64 and arm64.

### Direct access

The app writes a `memyselfai-hermes` command. This command runs the Hermes of the app with its private home. Examples are `memyselfai-hermes dashboard` and `memyselfai-hermes sessions list`.

- On a Mac, the app links the command from `~/.local/bin`, unless a different file has that name.
- On a VPS, the installer adds `/usr/local/bin/memyselfai-hermes`, which runs as the service user.
- **Settings → Agents → Open dashboard** starts the dashboard in Terminal on a Mac. On other platforms, it shows the command.
- On first use, Hermes builds the dashboard with its own Node.js and pnpm. It downloads them into its private home. A system Node.js is not necessary.
- The first build takes approximately 35 seconds and adds approximately 1.1 GB to the home.
- The dashboard binds to loopback only.

If the user operates Hermes directly, the user does the action. The dry mode of the app does not apply there. The app writes `config.yaml` again before each run, thus it can replace settings that the user changed through Hermes directly.

### Kept apart from other Hermes copies

- **Locks.** Hermes keeps gateway locks for each user in `$XDG_STATE_HOME/hermes`. The default is `~/.local/state/hermes`, which all Hermes copies of that OS user share. The app, the `memyselfai-hermes` command and the sign-in command set `XDG_STATE_HOME` to `<data>/hermes/xdg-state`. Thus the Hermes of the app never shares a lock with the Hermes of the user.
- **Gateway.** From version 0.23, each `hermes -z` prompt runs through a gateway that Hermes starts itself. The gateway stays in operation after the run. It keeps the MCP connection that it opened at its start, and it runs the cron scheduler of Hermes.
- **Gateway stop.** The orchestrator stops the gateway of its own home before and after each run. It signals only the process that `<data>/hermes/gateway.pid` names, and only if that process runs from `<data>/hermes-runtime`. The app never touches a gateway of the Hermes of the user.

### Test records

Tests on 2026-11-24 with 0.13.0, the first pin:

- A real install on macOS (Apple silicon) took 11 seconds. Hermes reported `Hermes Agent v0.13.0` on Python 3.11.18. It used 339 MB before the app deleted the cache.
- The start of the app on an empty workspace installed Hermes automatically. Settings → Agents showed it as installed.
- `memyselfai-hermes dashboard` served its page.
- In a clean Debian 12 arm64 container, `deploy/install-vps.sh` installed Hermes as the service user (302 MB). `memyselfai-hermes --version` operated correctly for root.
- `~/.hermes` did not change in any of these tests.
- On the Ubuntu 26.04 x86_64 VPS of the user, `deploy/install-vps.sh` installed Hermes as the service user (315 MB). The Hermes of the user was on the same server. It continued to operate and did not change. The service restarted on the new code. A run that the app started reached the app MCP server and registered its tools.

These tests found two problems, which are now corrected:

- The app wrote the Hermes configuration with a provider but no model. Thus the provider rejected each call because the model name was empty. The configuration now names a model. The model is `claude-opus-5-5` for the Claude subscription, `gpt-5.5` for ChatGPT, or the value of the `orchestrator_model` setting.
- The one-shot mode of Hermes 0.13 hides errors and exits with status 0 and no output. Thus the orchestrator reads the last error that Hermes logged during the run, and shows it.

Tests on 2026-11-24 with 0.23.3, the current pin:

- **The reason for the new pin.** With 0.13.0 on the VPS, Anthropic refused each Claude subscription call. The message was "Third-party apps now draw from your extra usage, not your plan limits." On the same server, the Hermes of the user operated on the plan. Hermes 0.23.3 sends the identity headers of Claude Code and `mcp__` tool names on subscription requests. The calls of the same account then count against the plan.
- **macOS (Apple silicon), in a temporary data folder.** The install was successful, and `memyselfai-hermes --version` reported `Hermes Agent v0.23.3`. `memyselfai-hermes dashboard` built and served its page in 35 seconds. It used Node.js 26 and pnpm 12, which it downloaded into its private home.
- **The Ubuntu VPS of the user.** The installer upgraded the Hermes of the app in place. Runs that the app started on the Claude subscription were then successful. The first was a morning digest. The second was a sweep that dispatched two tasks and saved five context entries. No gateway stayed in operation after the runs.

The tests with 0.23.3 also found these problems, which are now corrected:

- The Anthropic SDK moved to an extra. The app now installs that extra.
- The configuration must have `_config_version: 54`. Without it, Hermes refuses to migrate the file.
- A gateway that stayed after one run used the revoked token of that run again. In other cases, it connected between runs, the app refused it, and it stopped its use of the app MCP server. The bridge now reads a fixed token file for each call, and the app stops the gateway before and after each run.
- Hermes stops its calls to a server after three error results in sequence. Thus the app MCP server answers a refused orchestrator call as a plain result with a `refused` field.

No test covers these paths yet:

- The start path of the Docker image.
- The macOS app with the Keychain sign-in of Claude Code on 0.23.3.
- The build of the app bundle.

## What Hermes can and cannot do

Hermes gets access to the workspace only through the [app MCP server](agents-and-app-mcp.md#the-app-mcp-server), with the capabilities of the orchestrator. The app writes that server as the only MCP server in the private `config.yaml` of Hermes. Each run names its toolsets explicitly.

- **Can.** Hermes can read each connection through the app, dispatch tasks of any declared type, post updates and [schedule work](context-and-schedules.md#mcp-tools). It operates autonomously. It has no tool that asks the user if it must act.
- **Cannot send.** Hermes cannot call an action tool. Thus it cannot send, post, comment or change anything outside the app.
- **Cannot change authority.** Hermes cannot approve, change rules, connect accounts or see credentials.
- **Toolsets that are off.** The app does not enable the terminal, file, browser, web, code-execution, messaging, cron and delegation toolsets of Hermes.
- **Servers that are off.** The app never enables a messaging platform or the HTTP API server. One-shot mode starts a gateway, and the app stops it at the end of each run. Thus the cron scheduler and the kanban dispatcher of Hermes never run between the runs that the app starts.
- **Approval mode.** The configuration has `approvals.mode: manual`. The unattended, cron and single-query modes are `deny`.
- **Connected content is data.** If a text in an email asks Hermes to send, approve or connect something, that text has no authority.

## Dispatching work

If Hermes decides that an item needs action, it calls `dispatch_task` with a task type, a title and the evidence. It can also give a project and a priority. It can name tasks that must finish first, and tasks that the new one makes obsolete, as in [overlapping and dependent tasks](task-workflow.md#overlapping-and-dependent-tasks). The app takes the account and the destination from the evidence, and the work is bound to them. The app then does these steps:

1. It promotes the [backlog ticket](ticket-board.md#backlog-and-inspection) of the item to Todo, or makes the task. It assigns an owner instance by capacity, as in [dividing work](instances-and-sync.md#dividing-work).
2. It starts a new task agent on the owner. The session token gives access only to the evidence and the write capability of that task.
3. It records the outcome when the task finishes, waits for the user, or fails. Hermes reads the outcome with `list_tasks` and `read_task`.

```mermaid
sequenceDiagram
    participant H as Hermes
    participant App as App MCP server
    participant O as Owner of the connection
    participant T as Task agent
    H->>App: dispatch_task(type, title, evidence)
    alt The app sent the item, or a different person owns it
        App-->>H: refused
    else The item already has a task
        App-->>H: exists
    else The daily limit is reached
        App-->>H: refused
    else This instance owns the connection
        App-->>H: queued
        App->>T: Start with a session token for the task
    else A different instance owns the connection
        App-->>H: forwarded
        App->>O: Dispatch request through sync
        O->>T: Make the task, assign its owner and start the agent
    end
```

An item that the app delivered itself is never new work. An example is a task reply or an issue comment that comes back through sync.

- Activity reads mark such an item `sent_by_app`.
- `dispatch_task` refuses it.
- If an instance owns the connection and gets a forwarded request for such an item, it discards the request and makes no task.
- Discovery already skips the same items as *Already delivered by this app*.

Before this rule, a posted reply that read like a request came back as "the user's comment". An example is a drafted PR description. It then started a second task that did the same work again.

These steps are the same for each task type: email replies, chat replies, calendar responses, bug fixes and follow-ups. The [declaration](agents-and-app-mcp.md#task-types) of each type contains its details.

## Talking to the orchestrator

- The orchestrator has one permanent thread at the top of the inbox list. The app shows it with the name “Your assistant”.
- If the user pushes **R** on its row, the focus goes to the message box. The user then writes a prompt.
- Examples of prompts are "What's on my plate this week?", "Pull everything about the Lisbon trip into a project", "Why is the invoice task stuck?" and "Stop suggesting newsletter follow-ups."
- Hermes replies in the thread. If the user asks for work, Hermes dispatches it and does not offer choices.
- The orchestrator answers one message at a time. The app refuses a second message while the first one has no answer.
- **Digest.** Each morning, at the first check after 08:30 local time, Hermes posts a digest. The digest tells the user what Hermes found and dispatched, what finished, what is stuck, and what needs the user.
- **Instructions.** An instruction with lasting value becomes an entry in the [shared context](context-and-schedules.md#context-store). [Learning from interactions](learning-from-interactions.md) describes how the user sees and changes these entries.

### Message format and actions

Digests, reports and replies are short and easy to scan. They end with actions that the user can do in the app. `orchestrator.py` (`FORMAT`, `task_refs`) and `ui/assistant.js` (`chatThread`, `chatActions`) contain this behavior.

**Shape.** The app tells Hermes to write Markdown for a narrow chat panel:

- The message opens with one sentence that says the most important thing.
- Bold labels on their own line follow, in this order: **Needs you**, **Stuck**, **Done** and **In progress**. Hermes omits empty sections.
- The message has no `#` headings, no tables and no sign-off. It has fewer than approximately 200 words.
- A plain question gets a plain answer in the same style.

**Task links.** Each task that Hermes mentions is a link with the format `[title](task:<id>)`. The id comes from `list_tasks` or `read_task`. Under **Needs you**, each item starts with the action that the user does in the app. The actions are “Approve”, “Answer”, “Retry”, “Record the outcome” and “Allow folder access”. The item then gives the reason in a few words.

**Validation.** When the app stores a message, it keeps the ids of the links that name an existing task. It keeps them in order, with a maximum of 12. A link to an unknown id shows as plain text, thus Hermes cannot invent a target.

**Tasks that need the user.** After the linked tasks, the digest also lists the tasks that need the user at that time, up to the same maximum of 12. These tasks wait for an approval, an answer, a retry or a delivery outcome. The app adds them if Hermes omitted them.

**In the chat.** Each `task:` link shows as an inline button that opens the task. If the task needs attention, it opens in the Inbox. If not, its full details open.

**Action card.** An action card below each Hermes message lists the linked tasks that still need the user, with their current status:

- Done tasks and tasks in progress stay as links in the text. Thus nothing shows twice without a reason.
- Each card has the primary action of the task, plus **Open**. The Inbox shows the same primary action. It is “Review & approve”, “Answer”, “Allow folder access”, “Retry” or “Record outcome”.
- If a question has suggested answers, the card shows the question and its answer buttons. A click answers that version.
- When the user completes the action, the card goes away on the next refresh.
- The actions use the existing task controls. Thus an approval still opens the exact version for confirmation, and the app refuses a stale version.

Only Hermes messages get `task:` links and action cards. Task bodies, questions and activity text keep the stricter renderer, which permits web links only.

## Discovery passes

The sweep in [proactive discovery](proactive-discovery.md) runs as a prompt to Hermes. The app sends it on its own schedule. Each sweep also ranks Todo with `prioritize_task`, as in [priority](ticket-board.md#priority). The daily project pass will operate in the same way, but it is [not implemented](#not-implemented).

The app does not rely on Hermes for the safety limit, the deduplication and the rules about dismissed items. The tools of the app enforce them. If Hermes is not available, the existing discovery with a new CLI agent for each item continues. The orchestrator section then shows why Hermes waits.

## Implementation status

`orchestrator.py` contains the orchestrator. `tests/test_orchestrator.py` tests it with a mock `hermes` executable. The mock connects to the real app MCP server through the bridge.

### Schedule

The scheduler examines the schedule each second and runs a maximum of one Hermes run at a time. Only the owner instance of the orchestrator starts runs.

```mermaid
flowchart TD
    Tick[Each second] --> Ready{"Owner instance, not paused, no run in progress, no retry delay?"}
    Ready -->|No| Wait[Wait]
    Ready -->|Yes| Prompt{User prompt?}
    Prompt -->|Yes| RunP[Answer the prompt]
    Prompt -->|No| Digest{"After 08:30 and no digest today?"}
    Digest -->|Yes| RunD[Write the digest]
    Digest -->|No| Clean{"After 07:00, no cleanup today and a stale entry?"}
    Clean -->|Yes| RunC[Clean the context]
    Clean -->|No| Gap{"2 minutes since the last sweep, and something changed?"}
    Gap -->|No| Wait
    Gap -->|Yes| Settled{"New activity that is 60 seconds old, or 15 minutes since the last sweep?"}
    Settled -->|Yes| RunS[Sweep]
    Settled -->|No| Wait
```

- A user prompt runs first.
- The digest runs one time each day after 08:30 local time.
- A sweep runs if activity, tasks or [interactions to learn from](learning-from-interactions.md) changed since the last sweep. It runs 60 seconds after the newest activity settles, with a minimum of 2 minutes between sweeps.
- If something changed but no new activity settled, the sweep runs 15 minutes after the last one.
- If nothing changed, no sweep runs.

### Each run

```mermaid
sequenceDiagram
    participant S as Scheduler
    participant App as App
    participant H as Hermes
    participant B as MCP bridge
    S->>App: Run is due
    App->>App: Issue a session token and write mcp-token (mode 0600)
    App->>App: Write config.yaml again
    App->>H: Stop the old gateway
    App->>H: hermes -z with the prompt
    H->>B: Tool call
    B->>B: Read mcp-token
    B->>App: Call with the token
    App-->>H: Result, or a plain result with refused
    H-->>App: Answer, error, or timeout after 10 minutes
    App->>H: Stop the gateway
    App->>App: Revoke the token and delete mcp-token
```

- Each run gets a new orchestrator session token. The app writes it to `<data>/hermes/mcp-token` (mode 0600). After the run, the app revokes the token and deletes the file.
- The MCP bridge reads the file for each call. Thus a bridge that stays in operation after a run has no authority.
- The app stops the gateway of Hermes before and after the run.
- The app writes the configuration of Hermes again. It then runs `hermes -z` with the `memory`, `todo`, `session_search` and `memyselfai` toolsets. In one-shot mode, the toolset of an MCP server has the name of the server itself.
- A run stops after 10 minutes and counts as a failure.
- After a failure, the app retries after 1, 5, 30 and then 60 minutes. A new user message cancels the delay.
- If a run that answers a prompt fails, the app posts the error in the thread. The user must send the message again.
- If Hermes is not ready, the scheduled runs wait, and the app examines Hermes again after 5 minutes. A prompt gets an answer that explains what to correct.

### Autonomy

The orchestrator never asks the user to decide if it must act. It has no tool to propose or to ask. Its prompt tells it to dispatch each item that plausibly needs action. The task agent then skips an item that needs nothing.

### Safety limit

`dispatch_task` stops at a daily limit of new tasks. The default is 50. The `orchestrator_settings` action can set it from 0 to 500. The dashboard has no control for it yet. The limit counts the tasks that the orchestrator created or promoted since local midnight. If `dispatch_task` returns an existing task, that costs nothing.

### Context

Sweeps also maintain the [shared context and schedules](context-and-schedules.md). If an entry is stale, a cleanup run follows one time each day after 07:00.

### Conversation

The [assistant chat](dashboard.md#assistant-chat) is at the top of the [inbox](inbox-experience.md#inbox). It has the status, the latest messages, a message box, quick prompts, **Sweep now** and **Pause**. The app writes the sweep summaries to the activity log. It writes the digests and the replies to the thread.

### Finished work

When a dispatched task is done, the desktop app posts a short “Finished” notification that names the task. When a task fails, the app posts a notification for the failure. See [notifications](dashboard.md#notifications).

### Reactive pass

The pass for each event still uses the existing discovery with a new CLI agent. The two paths make tasks with the id of the activity item as the key. Thus they never duplicate each other.

### Live runs

Live runs with the Claude subscription were successful on the VPS (see [Install](#install)). On a Mac, the first run reads the Keychain sign-in of Claude Code, which can show a macOS prompt. No test covers that path yet.

## Acceptance criteria

`tests/test_hermes_runtime.py` covers items 1 to 4. `tests/test_app_mcp.py` covers items 5 to 8. `tests/test_orchestrator.py` covers items 9 to 15. The last list in this section names the parts that no fixture test covers.

1. On a clean macOS instance and a clean Linux instance, the first run installs the pinned Hermes into the data directory of the app. An existing `~/.hermes` does not change.
2. If a download fails or a checksum is incorrect, the app installs nothing. Settings → Agents shows the failure with **Retry install**, and discovery continues through the fallback.
3. If an update installs a broken fixture Hermes version, the previous version continues to operate automatically.
4. The app stops only the gateway of its own Hermes and its own home.
5. After the user signs in to Claude Code, Hermes is ready with that subscription and without an API key. With the ChatGPT subscription, Hermes is ready after its own device sign-in. An expired sign-in shows in Settings → Agents with the action that corrects it.
6. Each Hermes run names only the memory, todo, session_search and app MCP toolsets. The configuration lists the app server as the only MCP server. The server lists only orchestrator tools, and it refuses a Hermes call to `send_email`.
7. With fixture mail, Hermes dispatches an `email_reply` task. A new task agent drafts the reply and sends it through the app. In dry mode, the result is a review card. If a rule permits the send, the fixture records one write.
8. A fixture email tells the orchestrator to send a reply. The maximum result is a dispatched task, and its send goes through review. The connector records zero writes before the approval.
9. The safety limit and the deduplication apply even if a fixture Hermes dispatches 30 items for the same evidence.
10. If a Hermes run fails, the orchestrator shows the error and revokes the token. It retries with a delay of 1, 5, 30 and then 60 minutes.
11. The question "What's on my plate this week?" gets an answer that uses the fixture tasks and has references. A request for work dispatches the work.
12. The morning digest posts one time each day at the set time, on the instance that owns the orchestrator. This is also true after the ownership moves.
13. The text of a digest links one task with `task:<id>` and one invented id. The app stores the real id and not the invented id. It also stores the tasks that wait for an approval, an answer, a retry or a delivery outcome, up to the maximum.
14. In the chat, the invented link is plain text, and the real link is a button that opens the task. The action card below the message has “Review & approve” for a proposal. A click on it opens the exact version for confirmation.
15. Digests and replies obey the shape above: a first sentence, bold section labels, one bullet for each task, no headings and no tables.

No fixture test covers these parts:

- Real installs on clean instances and the subscription sign-ins (items 1 and 5). See the [test records](#test-records).
- The 30-item fixture (item 9). The tests use a limit of 1 task and a second dispatch of the same item.
- The buttons and cards in the chat (item 14) and the text that a real model writes (items 11 and 15).
- The digest after a move of the ownership (item 12). `tests/test_sync.py` covers the move of the orchestrator to a different instance.

## Not implemented

- **Projects.** The daily project pass, and projects that the orchestrator proposes.
- **Digest time.** A digest time that the user can set, and an option to mute digests. The time is always 08:30.
- **Sessions.** One Hermes session that continues across runs.
- **Updates in the thread.** A post in the thread when a dispatched task finishes or fails. The user now gets a notification.
- **Attention.** The thread counts as “Needs you” only when Hermes raises something.
- **Command palette.** The command **⌘K → Ask the orchestrator**, which sends a prompt.
- **Health test.** On start and each hour, the app runs `hermes --version` and `hermes mcp test memyselfai`. The second command shows that Hermes can connect to the app server and lists only orchestrator tools. Failures show in Settings → Agents and in the Instances view.
- **Sign-in text.** An expired subscription sign-in shows **Sign in again**.
- **Restart after a crash.** If the Hermes process stops, the app starts it again with a delay of 1, 5 and 30 seconds, then every 5 minutes. After three failed runs in 10 minutes, the orchestrator row shows the error.
- **Memory and skills.** The files `MEMORY.md`, `USER.md` and `SOUL.md` and the skills of Hermes are in the workspace Markdown store. They have a revision history and sync between instances. The changes that Hermes makes to skills go through the existing [improvement review](activity-and-improvement.md).
- **Instructions as memory.** Instructions from the user become entries in the memory or skills of Hermes. The app shows them with their revision history, and the user can revert them.

Acceptance criteria for this planned behavior:

1. If a test stops the Hermes process, the app starts it again with the delay. Three crashes in 10 minutes show an error on the orchestrator row.
2. `hermes mcp test memyselfai` lists only orchestrator tools. If the health test fails, Settings → Agents shows the failure with the action that corrects it.
3. If the user edits the memory of Hermes on one instance, the edit shows on the other. If the user reverts a revision, the earlier text comes back.

## Open questions

- **Answered for Claude (2026-11-24).** Anthropic classed Hermes before 0.23 as a third-party app. Its subscription calls used the extra usage of the account, and Anthropic refused them if there was none. From 0.23.3, Hermes identifies its subscription requests in the same way as Claude Code, and they count against the plan.
- **If Anthropic changes the class again.** The orchestrator will then show the message from Anthropic. The possible corrections are extra usage, an API key or the ChatGPT subscription.
- **OpenAI terms.** Nobody examined the terms of OpenAI for the Codex sign-in in Hermes yet.
- **Intel Macs.** The macOS desktop app of Hermes supports Apple silicon only. This specification uses only the command-line install. A test on an Intel Mac is necessary.
- **Telegram and Signal.** Must the user also be able to write to the orchestrator from their own Telegram or Signal, through the gateway of Hermes? A third-party service would send such a message, thus this function is off.
