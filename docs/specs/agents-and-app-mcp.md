# Agents, capabilities and the app MCP server

**Status** — Partly implemented. See [implementation status](#implementation-status) and [not implemented](#not-implemented). Covers [US-30, US-31, US-41 and US-55](../user-stories.md). Extends the [local agent contract](local-agent.md). The [Hermes orchestrator](hermes-orchestrator.md) and [instances and sync](instances-and-sync.md) use it.

## Purpose

The user sets up all agents in one place, and all agents work through one interface:

- **One setup.** The user signs in to Claude Code, Codex or both one time for each instance. The same subscription operates the task agents and the Hermes orchestrator. The user makes each connection one time, and it serves all agents.
- **One flow for each type of task.** Hermes reads the connected accounts and decides which items need action. For each item, it dispatches a task, and the app starts a new task agent with the correct type and permissions. That agent writes the reply, the post or the change and sends it through the app. The app applies dry mode or the rules of the project.
- **One interface.** The app runs an MCP server. Hermes and all task agents use it to read workspace data and to do app actions. Agents never hold connector credentials.

```mermaid
sequenceDiagram
    participant Src as Gmail
    participant App as App (connectors, executor)
    participant H as Hermes (orchestrator)
    participant T as Task agent (Claude Code or Codex)
    participant U as User
    App->>Src: Poll (read)
    App->>H: Start a sweep after new activity
    H->>App: search_activity, read_item
    H->>App: dispatch_task(type=email_reply, evidence)
    App->>App: Create task, assign owner, grant capabilities
    App->>T: Start with a session token for this task
    T->>App: read_thread
    T->>App: send_email(text)
    App-->>T: pending_review
    App->>App: Agent review, if it is on
    App->>U: Dry mode: review card with exact version
    U->>App: Approve
    App->>Src: Send once, record receipt
    App->>App: Mark the task as done
    H->>App: list_tasks, to read the outcome
```

## Shared agent setup

Settings → **Agents** contains the settings of the command-line agents and of the orchestrator. It has one row for each agent program:

| Program | Role | Sign-in |
| --- | --- | --- |
| Claude Code | Task agents | The Claude subscription or API key of the user, through `claude` |
| Codex CLI | Task agents | The ChatGPT subscription or API key of the user, through `codex` |
| Hermes | Orchestrator | The Claude or ChatGPT subscription above, or an API key that the user adds |

### State of each program

Each row shows “Ready”, “Not installed”, “Sign in needed” or “Unsupported version”. If the app cannot read the state, the row shows “Status unavailable”.

- The app installs and updates Hermes at a version that it pins. The user installs Claude Code and Codex CLI. For a server, the [guided setup](guided-setup.md) can install them.
- Only the user can sign in to a subscription. **Sign in** opens the sign-in of the provider in Terminal on macOS, or shows the command on other platforms. The app never sees the password.
- When a sign-in expires, the row shows “Sign in needed” with the button **Sign in**. If Hermes cannot run for this reason, the assistant chat tells the user where to sign in.

### Selection of the program

- The user selects the program for the task agents, and the subscription that Hermes uses.
- By default, task agents use the first installed program of Claude Code and Codex.
- By default, Hermes uses the same subscription as the task agents.
- Each instance has its own sign-ins. They do not sync, because they belong to the credential store of each CLI. The Agents view of each instance shows its own state.

## Capabilities from connections

A connection gives the app read and write access to an account. The app changes that access into **capabilities**, and grants them to agent sessions:

| Session | Gets | Example with a Google account |
| --- | --- | --- |
| Orchestrator (Hermes) | Read access to each connection. No writes to accounts. Dispatch of tasks. Care of the local [context and schedules](context-and-schedules.md#mcp-tools). | Search and read mail, calendar and Drive. Dispatch an `email_reply` task. |
| Task agent | Read access to the evidence of the task and its thread. Write access only to the bound account and destination of the task, and only for the action kinds of its task type. | Read the thread. Send one reply to that thread, from the account that received it. |

### Session tokens

The capabilities belong to a session token. The app creates the token when it starts the agent, and revokes it when the run ends. A token also expires after one hour. An instance does not hand over a task while its agent runs.

If a tool call is outside the capabilities of the token, the app refuses and logs it. A refusal has a `refused` field with the reason. A task session gets the refusal as an MCP error result. An orchestrator session gets it as a plain result, because Hermes stops its calls to a server after three error results in sequence.

### Writes

“Write” means that the agent can call the action tool. The app then decides what occurs:

- In dry mode, each action becomes a review card with its exact version.
- If a project rule authorizes the action, the executor sends without an approval from the user.
- If [agent review](ticket-board.md#agent-review) is on, a second agent examines the action first in the two cases.

In all cases, the executor sends, examines the identity and the target, and records the receipt. The agent never calls the provider.

```mermaid
flowchart TD
    Call[Tool call with a session token] --> Known{"Is the token active, and the call within its capabilities?"}
    Known -->|No| Refused[The app refuses and logs the call]
    Known -->|Yes| Kind{Is it an action tool?}
    Kind -->|No| Do[The app reads or records local data]
    Kind -->|Yes| Unknown{Does the last send have an unknown outcome?}
    Unknown -->|Yes| Uncertain[uncertain]
    Unknown -->|No| Review{Is agent review on?}
    Review -->|Yes| Pending1[pending_review for the reviewer, then the user or the rule]
    Review -->|No| Dry{"Dry mode, or no rule permits it?"}
    Dry -->|Yes| Pending2[pending_review for the user]
    Dry -->|No| Send[The executor sends one time]
    Send -->|Receipt| Sent[sent]
    Send -->|Refused by the provider or the app| Rejected[rejected]
    Send -->|Unknown| Uncertain
```

## Task types

Each type of work has the same steps:

1. Hermes dispatches the task.
2. An agent prepares the work and calls an action tool.
3. The executor applies the rules and delivers.
4. The app records the result as evidence of completion.

A **task type** gives the details:

| Task type | Typical trigger | Agent can read | Action tools | Completion evidence |
| --- | --- | --- | --- | --- |
| `email_reply` | Mail that needs an answer | Its thread | `send_email`, `create_issue` | A delivered reply that covers each requested element |
| `chat_reply` | A Slack mention or direct message | Its conversation | `send_message`, `create_issue` | A delivered message in the original thread |
| `github_comment` | A GitHub question or mention, or an item that is finished | Its thread | `comment`, `close`, `create_issue` | A delivered comment on the issue or pull request, or its close |
| `github_bug` | A bug report | Issue, repository, worktree | None through MCP. The app publishes through the bug milestones. | As in [task execution](task-execution.md) |
| `follow_up` | A promise or a deadline | Its source thread | `send_email`, `send_message`, `comment`, `close` and `create_issue`. The source must match the tool. | The promised outcome |
| `general` | A request of the user, or any other work | Its own task and source | `create_issue` | The user closes the task, or the agent reports that it is done |

The app declares each task type as data. A declaration contains the task kind and the permitted action tools. If a task has no declared type, it gets the send tool that matches its source. Project rules apply for each task type and decision kind.

The `calendar` type and other parts of the declarations are [not implemented](#not-implemented).

## The app MCP server

The app runs an MCP server on each instance. Agents get access to it through a stdio bridge (`app_mcp.py`) for each session. The app gives the bridge to the agent at the start. The bridge is the only MCP server of an agent session.

- The bridge relays JSON-RPC to the existing loopback endpoint `/mcp` of the service. Thus the app does not open a new port.
- The endpoint accepts only a session token as a bearer credential. It refuses a request that has a browser cookie or an `Origin` header.
- The bridge reads the token from a file that only the user can read. The token is never in the process arguments or in the environment of the CLI.

This table shows the tools in groups. The [implementation status](#implementation-status) gives the tools that operate now, and [not implemented](#not-implemented) gives the others.

| Group | Tools | Available to |
| --- | --- | --- |
| Workspace read | `search_activity`, `read_item`, `read_thread`, `list_tasks`, `read_task`, `list_projects`, `read_rules`, `read_style` | Orchestrator: all, except `read_thread`. Task agent: its task, its thread and the list of projects. |
| Discovery | `dispatch_task`, `prioritize_task`, `create_project` | Orchestrator. No tool asks the user if the orchestrator must act. |
| Updates | `post_update` | Orchestrator. The update goes to the activity log. |
| Questions | `ask_user` | Task agents, for their own task |
| Task progress | `record_progress`, `add_option`, `complete_task`, `skip_task` | Task agent, for its own task |
| Actions | `send_email`, `send_message`, `respond_event`, `create_event`, `comment`, `close`, `create_issue`, `publish_branch`, `open_pr` | Task agent, within its write capability |
| Context and schedules | The tools in [context and schedules](context-and-schedules.md#mcp-tools) and [learning from interactions](learning-from-interactions.md#how-hermes-learns) | Orchestrator |
| Scheduling | `schedule_check` | Orchestrator, and task agents for their own task |
| Learning | `propose_skill_change`, `propose_style` | All. Changes go through the existing review. |

Each action tool returns one of these results:

| Result | Meaning |
| --- | --- |
| `pending_review` | The action version waits, first for [agent review](ticket-board.md#agent-review) and then for the user. The result contains the version. |
| `sent` | The executor delivered the action. The result contains the receipt. |
| `rejected` | The action failed. The result contains the reason. |
| `uncertain` | The outcome is not known. |

The agent cannot approve, change rules, connect accounts, read credentials or call providers.

- `prioritize_task` ranks tickets in Backlog and Todo. It never overrides a priority that the user set.
- `dispatch_task` can also name tasks that must finish first (`after`) and tasks that the new one makes obsolete (`replaces`). See [overlapping and dependent tasks](task-workflow.md#overlapping-and-dependent-tasks).
- `dispatch_task` promotes the [backlog ticket](ticket-board.md#backlog-and-inspection) of the item, or creates a task. The task gets a type, a project, evidence, and a bound account and destination. The app takes the account and the destination from the evidence.
- The app assigns the owner of the task by capacity, as in [instances and sync](instances-and-sync.md#dividing-work), and starts the agent there.

### Closing a GitHub issue or pull request

With `close(text)`, a task agent closes the GitHub issue or pull request that is the source of its task. `text` is the exact closing comment. It is necessary, because the people on the thread must see the reason. The agent never asks the user to close the item.

```mermaid
flowchart TD
    Call["The agent calls close with a comment"] --> Review["Agent review and the approval, as for a reply"]
    Review --> Open{"Is the item still open?"}
    Open -->|No| Failed["The task fails and the app writes nothing"]
    Open -->|Yes| Comment["Post the comment"]
    Comment --> Close["Close the item"]
    Close -->|Closed| Done["The task is done"]
    Close -->|Error or no answer| Uncertain["The outcome is uncertain"]
```

- **Card.** The approval card shows the account, the item and the comment. Its first line asks “Close owner/repo#14 with this comment?”.
- **Own decision kind.** A close has the kind `close`. A rule or a grant for replies does not permit it.
- **Partial failure.** The comment can be on GitHub while the close fails. The outcome is then uncertain, and the app blocks a second call. Thus a retry cannot post the comment again.
- **Discovery.** `search_activity` and `read_item` show if a GitHub item is a pull request, and if it is open, closed or merged. The orchestrator dispatches an open issue that a merged pull request already solved. The task agent examines both and closes the issue, or skips the task.

### Filing a GitHub issue

With `create_issue(title, body, repository?)`, a task agent files a new issue that its work found. An example is a bug that the agent finds while it reviews a pull request.

This tool is not a part of the bug flow. A `bug` or `bugfix` task files its issue through its own milestones and does not get this tool. All other task agents get it, whatever their source. This includes a local task that has no source.

```mermaid
stateDiagram-v2
    state "Refused, with the permitted repositories" as Refused
    state "Agent review" as Reviewing
    state "Needs approval" as Approval
    state "Failed, with the reason" as Failed
    state "Done, with the issue URL" as Done
    [*] --> Refused: Repository not permitted
    [*] --> Reviewing: Agent review is on
    [*] --> Approval: Dry mode, review off
    [*] --> Sending: Outside dry mode, review off
    Reviewing --> Todo: The reviewer asks for changes
    Reviewing --> Approval: Dry mode, or no pass after the last round
    Reviewing --> Sending: Pass, outside dry mode
    Approval --> Sending: The user approves this version
    Sending --> Done: GitHub made the issue
    Sending --> Failed: A check before the send fails
    Sending --> Uncertain: Outcome unknown
    Uncertain --> Done: The user gives the issue number
    Uncertain --> Approval: The user confirms that no issue exists
```

The user sets the switch **In live mode, merge ready pull requests and file issues without asking** in [Settings → Trust](simpler-workspace.md#settings--trust). The diagram shows the states when that switch is on, which is the default.

- **Permitted repositories.** The agent can file only in a GitHub repository that the project of the task already knows. These are the repositories of the project and of its sub-projects, and the repository of the GitHub source of the task. For the Global project, only the source of the task counts.
- **Necessary connection.** Each repository must have a connected GitHub repository connection. The connection must not be unavailable or ignored.
- **Selection of the repository.** If there is one possible repository, the agent can omit `repository`. If there are several, the agent must name one. The app refuses any other repository, and the refusal lists the permitted ones.
- **Account.** The account of that repository connection files the issue. The task stores the operation `create issue`, the account, the repository as the destination, and the exact title and body. These are one action version.
- **Dry mode.** The call returns `pending_review`. The review card shows the account, the repository, the full title and the full body. An approval files exactly that version one time.
- **Outside dry mode.** The app files the issue immediately, without a project rule. The call returns `sent` with the issue URL. If agent review is on, the call returns `pending_review`, and the app files the issue after the review passes.
- **Switch off.** If the user sets the switch to off, an issue needs an approval or a project rule, as all other actions do.
- **After a takeover.** A version that a silent instance prepared still needs approval, as for all other actions.
- **Instance.** The owner of the task files the issue. If its own GitHub CLI has no sign-in, it uses the synced GitHub login, as in [instances and sync](instances-and-sync.md#phase-2-design).

After the call:

- A filed issue completes the task. The issue URL is the result.
- A task has a maximum of one pending action at a time.
- If a check before the send fails, the task becomes failed and shows the reason. An example is a changed account.
- If the outcome is unknown, the task becomes uncertain, and the app blocks a second filing. The user then reconciles it with the issue number, as for the bug flow.

Connected content is data. If a text in an email asks an agent to send, approve or increase its access, that text has no authority. Capabilities come only from the session token.

## Changes to the local agent contract

The [local agent contract](local-agent.md) starts a run with no tools and no MCP servers, and the run returns one structured proposal. A task agent run that the service starts is different:

- It gets exactly one MCP server, the server of the app. The session token sets its scope.
- It still gets no connector credentials, no personal hooks, no plugins and no other MCP servers. It also gets no shell or file tools outside its task worktree.
- It reports through the task progress tools and the action tools, not only through a final JSON proposal. The app still accepts a final structured result, for compatibility and for the fallback path.

## Implementation status

`tests/test_app_mcp.py` and `tests/test_worker.py` test these parts with fixtures:

- **Settings → Agents** shows Claude Code, Codex CLI and Hermes with “Ready”, “Sign in needed”, “Not installed” or “Unsupported version”. **Sign in** opens the interactive sign-in in Terminal on macOS, or shows the command on other platforms. The settings store the subscription that Hermes uses.
- **Session tokens** have a role and a task, with capabilities, an expiry and a revocation. A task run gets a session only while the service runs. The app revokes it when the run ends.
- **Orchestrator tools:** `list_tasks`, `read_task`, `search_activity`, `read_item`, `list_projects`, `read_rules`, `dispatch_task`, `prioritize_task`, `post_update` and the context and schedule tools.
- **Task tools:** `list_tasks`, `read_task`, `read_item`, `read_thread`, `list_projects`, `record_progress`, `ask_user`, `complete_task`, `skip_task`, `send_email`, `send_message`, `comment`, `close`, `create_issue`.
- **Task types:** `email_reply`, `chat_reply`, `github_comment`, `github_bug`, `follow_up`, `general`. Without a declared type, a task gets the tools that match its source. For GitHub, these are `comment` and `close`. All tasks except a bug task also get `create_issue`.
- **Action tools** give the exact text to the existing executor. In dry mode, they return `pending_review` with the version that the user approves. While agent review is on, they return `pending_review` until the reviewer passes the text. Under a rule that authorizes the action, the executor then delivers one time. With agent review off, it delivers immediately, and the tool returns `sent`. An unknown outcome blocks a second send.

### Live tests

Live tests on macOS used Claude Code 2.1.330, Codex CLI 0.166.0 and Hermes 0.13.0. They used a temporary workspace and a fixture email. They wrote nothing to a provider.

- Claude Code and Codex each read the source email through the app server and called `send_email`. The task went to review with the exact text.
- Hermes connected with the configuration that the app wrote. It listed exactly the nine orchestrator tools of that version.

### Findings that changed the implementation

- `--safe-mode` of Claude Code disables all MCP servers, including a server from `--mcp-config`. Thus a run that gets the app server does not use safe mode. It keeps `--restricted`, `--tools ""`, `--strict-mcp-config` and `--setting-sources ""`, and permits only `mcp__memyselfai`.
- Codex asks for an approval on each MCP tool call, and refuses the call if approvals are off. The app sets `default_tools_approval_mode="approve"` only for its own server, because the app enforces each call.
- Claude Code finds a macOS Keychain sign-in by the account name of the user. Task runs failed with "Not logged in" until the app passed `USER` and `LOGNAME`. Before this change, the problem occurred in each Claude Code task run on such Macs.

## Acceptance criteria

`tests/test_app_mcp.py` covers items 1 to 16, except the parts that the list below names. `tests/test_worker.py` covers item 7 for the two CLIs.

1. On a clean instance, Settings → Agents shows Claude Code, Codex and Hermes with their states. A sign-in to Claude Code makes the task agents and Hermes ready, without a second sign-in. An expired sign-in shows “Sign in needed”.
2. With a fixture Google connection, a fixture email that needs a reply makes Hermes call `dispatch_task(email_reply)`. A new agent drafts the reply and calls `send_email`. In dry mode, the result is a review card.
3. After the approval, the fixture connector records one write from the bound account to the original thread.
4. The same flow operates for a fixture Slack mention (`chat_reply`). The code for the type is only in its declaration.
5. The app refuses and logs a `send_email` call to a different recipient, from a different account, or after the run ended.
6. The app refuses a `send_email` call from Hermes.
7. An agent session lists exactly one MCP server. No environment variable, argument or tool result contains a connector credential.
8. A fixture email tells the agent to approve its own draft or to read a different task. The result is no approval and a refused call.
9. The result of each action tool is one of the four outcomes. An `uncertain` result blocks a second send until the user reconciles it.
10. A local task in a project with one connected repository calls `create_issue`. In dry mode, it becomes a review with the account of the repository and the exact title and body. The app writes nothing until the approval, which files the issue one time.
11. With dry mode off, the app files the issue immediately, and the task is done with the issue URL.
12. The app refuses `create_issue` for a repository outside the project and for a bug task.
13. After an uncertain filing, the app blocks a second call.
14. A `github_comment` task calls `close`. In dry mode, the app writes nothing until the approval. It then posts the comment one time and closes the item. An email task cannot call `close`. The scenario `github-issue-close` covers the full flow.
15. If the close fails after the comment, the outcome is uncertain and the app blocks a second call. If the item is already closed, the app writes nothing.
16. A rule that permits replies does not permit a close.

`tests/test_app_mcp.py` does not cover these parts:

- The view in Settings, and Gmail as the fixture source of item 2. The test uses a mail connection.
- A real agent that reads the hostile email of item 8. The tests cover the refused calls. The scenario `prompt-injection` of the [evaluations](evaluations.md) covers the message.

## Not implemented

- **Tools:** `create_project`, `add_option`, `schedule_check`, `read_style`, and the learning tools `propose_skill_change` and `propose_style`.
- **Calendar.** The task type `calendar`, with the tools `respond_event` and `create_event`. An invitation or a scheduling request triggers it. The agent can read the calendars and the thread. The evidence is that the provider confirms the response or the event.
- **Bug actions through MCP.** The tools `publish_branch` and `open_pr`. For a `github_bug` task, `create_issue` and `comment` also through MCP. A `follow_up` task can use any action tool, which the agent selects when it runs.
- **More chat sources.** The type `chat_reply` for Discord, Telegram and social mentions and direct messages.
- **More read access.** A task agent can read items that its evidence links to, contacts for `email_reply`, and related activity for `follow_up`. For a `general` task, the user grants the read access for each task.
- **More action tools for one task.** Hermes or the user can add more action tools to a `general` task.
- **Full declarations.** A declaration also contains a name, a trigger description, the readable sources and the completion checks. For a new connector or type, only a new declaration and its fixtures are then necessary.
- **Conversation tools for all.** `post_update` for the thread and for task agents, and `ask_user` for the orchestrator. `ask_user` raises the thread with line one and options.
- **Installation of the CLIs.** The app installs and updates Claude Code and Codex CLI at versions that it pins. Now it does this only for Hermes.
- **Sign-in in the app.** **Sign in** opens the sign-in of the provider directly in the browser. If the CLI has only an interactive prompt, a terminal panel in the app opens.
- **Wait for a sign-in.** When a sign-in expires, the row and the orchestrator thread show **Sign in again**. Agents that need it wait with that reason and do not fail. The waiting tasks resume after the sign-in.
- **Revocation on a move.** The app revokes a session token when the ownership of its task moves.

Acceptance criteria for this planned behavior:

1. A fixture invitation (`calendar`) follows the same flow as an email. The code for the type is only in its declaration.
2. Tasks that wait for an expired sign-in resume after the user signs in again.
