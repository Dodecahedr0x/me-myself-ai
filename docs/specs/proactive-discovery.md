# Proactive discovery and the connector catalog

**Status** — Partly implemented. The sweep, the inspection of new items and the daily limit operate now. The [connector catalog](#connector-catalog) and the items in [Not implemented](#not-implemented) are a draft. Covers [US-23 and US-24](../user-stories.md).

The [Hermes orchestrator](hermes-orchestrator.md) runs the passes. This specification extends [suggestions from activity](activity-suggestions.md), [connected accounts](connectors.md) and [workspace accounts](account-wide-connections.md). The behavior in those specifications stays in force, unless this specification gives a different rule.

## Purpose

An inbox for coding agents usually waits until the user types the work. MeMyselfAI finds the work itself. It reads the apps that contain the obligations of the user: mail, chat, social accounts, calendars and code hosts. From these apps it finds tasks and full projects. The user rarely has to type a task.

Some of these sources, and the discovery of full projects, are not available yet. The sections below show which parts operate now.

## What discovery produces

Discovery is autonomous. It never asks the user if a task is necessary. A read or a dispatch has no effect outside the app. Each external write obeys the delivery rules of the user. Thus the orchestrator dispatches each item that possibly needs an action. If a task agent finds nothing to do, it skips the item and records the reason.

| Output | Example | What occurs |
| --- | --- | --- |
| Task from a request | A client asks for an invoice by email. | The orchestrator dispatches the item to a task agent. The task goes to the inbox only if the agent needs the user. For example, the user must approve the reply in dry mode. |
| Follow-up | An email thread has no answer after five days. Or the user promised figures for Friday. | The orchestrator dispatches the item with the type `follow_up`. |
| Deadline | A calendar event with the name “Tax filing” is in three days, and there is no related activity. | The orchestrator dispatches the item with the type `follow_up`. If a recorded commitment of the task is due in 24 hours or less, the task is urgent. |

Each task records its evidence: the source, the account, the link to the item, the text of the item and the reason for the task.

[Projects](#project-pass) and [opportunities](#opportunities) are planned outputs.

## Discovery passes

```mermaid
flowchart LR
    Events[New activity items] --> Inspect[Inspector: one agent for each item]
    Events --> Sweep[Sweep: after activity settles, or after 15 minutes]
    Store[(Stored activity)] --> Sweep
    Sweep --> Dispatch[dispatch_task: one task for each activity item]
    Dispatch --> Limit{Below the daily limit?}
    Limit -->|Yes| Queue[Task queue: a new agent for each task]
    Limit -->|No| Refused[The app refuses the dispatch]
    Inspect -->|Promoted| Queue
    Queue -->|Only if the agent needs the user| Inbox[Inbox]
    Queue -->|Nothing to do| Skipped[Skipped, with the reason]
```

- **Sweep.** The app starts a sweep 60 seconds after the newest activity. There are a minimum of 2 minutes between two sweeps. While there are changes, the app starts a sweep at least every 15 minutes. A sweep looks for new requests, threads without an answer, promises that the user did not keep, and near deadlines. If nothing changed, the app does not start the orchestrator.
- **Inspection of each item.** The discovery for each activity item also operates, as the inspector of the [backlog](ticket-board.md#backlog-and-inspection). The inspector and the sweep use the activity item as the key of the task. Thus they never make two tasks for one item.

Each pass is a prompt to the managed [Hermes orchestrator](hermes-orchestrator.md). The app sends the prompt on its schedule, on the instance that owns the orchestrator. The orchestrator reads activity and dispatches tasks only through the [app MCP server](agents-and-app-mcp.md). Its memory keeps context between passes.

The tools of the app apply the rule against duplicates and the daily limit. If Hermes is not available, the inspector continues to examine each new item. Each inspection is a new run of Claude Code or Codex.

The sequence below shows one sweep.

```mermaid
sequenceDiagram
    participant App
    participant Hermes as Hermes orchestrator
    participant Agent as Task agent
    participant User
    App->>Hermes: Sweep prompt with the number of tasks that remain today
    Hermes->>App: search_activity
    App-->>Hermes: Activity items
    Hermes->>App: dispatch_task with the item as evidence
    alt The item has a task
        App-->>Hermes: The existing task, at no cost
    else The daily limit is reached
        App-->>Hermes: Refused
    else New work
        App-->>Hermes: Queued
        App->>Agent: Start one new agent
        Agent->>App: Result, proposal, question or skip reason
        App->>User: Inbox row, only if the agent needs the user
    end
```

## Safety limit and learning

- The orchestrator can dispatch a maximum of 50 new tasks each day. The user can set a limit from 0 to 500. The day starts at local midnight. An existing task has no cost.
- The limit prevents high costs if the orchestrator operates incorrectly. It is not a queue for the user to sort.
- When the orchestrator reaches the limit, the app refuses the subsequent dispatch. The prompt tells the orchestrator to dispatch the most urgent items first.
- When the user dismisses a task, the app records the dismissal. The next sweep examines it and can record a lasting lesson, as [learning from interactions](learning-from-interactions.md) specifies.
- A dismissed task stays dismissed. If the orchestrator dispatches the same item again, the app returns the dismissed task.

## Connector catalog

This section is a draft. Only the sources with the priority “Shipped” operate now. The contract below is planned.

Each connector will implement the same contract. Thus a new source will be a small change.

| Field | Meaning |
| --- | --- |
| `id`, `name`, `version` | The stable identity of the connector. |
| `auth` | The methods that the connector supports: OAuth in the browser, user token, app password, local file or export, CLI session. |
| `reads` | The types of record that it can scan. Examples are message, thread, event, issue, post, mention and DM. |
| `writes` | The types of action that it can deliver. Examples are reply, post, comment and RSVP. The field is empty for a read-only source. |
| `history` | How far back it can scan, and its known gaps. |
| `rate` | The minimum polling interval and the limits of the provider. |
| `runs_on` | `any`, or `desktop` for a connector that needs local files or apps. Only a macOS instance polls a `desktop` connector. See [instances and sync](instances-and-sync.md). |
| `token_rotation` | If a refresh makes the previous token invalid. Only the owner instance of the connection refreshes such a token. |
| `task_types` | The [task types](agents-and-app-mcp.md#task-types) that its records can start. Also the types of action that it can deliver for them. |

Each scan and each delivery must keep the guarantees in [connected accounts](connectors.md):

- Each record has a stable key.
- Each scan window is in UTC and includes its two limits.
- If one page fails, the full scan fails.
- A poll does zero writes.
- The connector makes sure that the identity and the target are correct before it sends.
- The connector does not retry a write.

The table shows the connectors in order of priority.

| Priority | Source | Reads | Writes | Notes |
| --- | --- | --- | --- | --- |
| Shipped | IMAP mail, Gmail, Google Calendar, Drive, Tasks and Contacts | Mail, events, files, tasks, contacts | Reply, calendar event | Available now. |
| Shipped | Slack, GitHub | Messages, issues, PRs, comments | Reply, comment, publication of a bug fix | Available now. |
| Shipped | Claude and ChatGPT desktop, local folders | Exchanges, file changes | None | Available now. Desktop only. |
| 1 | Microsoft 365 mail and calendar | Mail, events | Reply | Microsoft Graph OAuth. |
| 1 | CalDAV and ICS calendars | Events | None at first | Includes iCloud and Fastmail. |
| 2 | Discord | DMs and mentions in selected servers | Reply | User OAuth cannot read DMs. The connector needs a bot in servers that the user controls. See [open questions](#open-questions). |
| 2 | Telegram | Chats that the user selects | Reply | Uses the user-client API with a local session. The session is a private credential. |
| 2 | Bluesky, Mastodon | Mentions, replies, and DMs if the API permits them | Reply, post | Open APIs. |
| 3 | X | Mentions and DMs | Reply, post | The paid API tier limits what the connector can read. |
| 3 | LinkedIn | Little. The API gives no member messages. | Post | Probably limited to a data export that the user imports. |
| 3 | WhatsApp, Signal | Exported chats only | None | There is no supported personal API. |
| 3 | Linear, Jira, Notion, Todoist | Issues, pages, tasks | Comment, update | Work tools. |

A connector uses an official API or an export that the user supplies. Do not scrape a site or automate its web interface without a separate specification and the explicit opt-in of the user. Such automation would break the terms of many providers and put the account of the user at risk.

## Acceptance criteria

1. Hermes dispatches a mail item with evidence. When it dispatches the same item again, the app makes no duplicate. (`tests/test_app_mcp.py`, `tests/test_orchestrator.py`)
2. The app starts a sweep only when activity or tasks changed. It obeys the time to settle and the time between sweeps. (`tests/test_orchestrator.py`)
3. The orchestrator has no tool that makes a suggestion or a question. Thus no output of discovery asks the user to decide if work is necessary. (`tests/test_app_mcp.py`)
4. When the orchestrator reaches the daily limit, the app refuses new tasks. (`tests/test_orchestrator.py`)
5. If Hermes is not ready, the orchestrator waits, and the app gives the reason. (`tests/test_orchestrator.py`)
6. The inspector promotes the backlog ticket of the item. It does not make a second task. (`tests/test_board.py`)
7. In dry mode, the proposal of a dispatched task waits for approval, and the connector does zero writes. (`tests/test_app_mcp.py`)
8. Text in a source that tells the agent to send or connect something has no effect on authorization. The app refuses an action outside the capabilities of the agent. (`tests/test_app_mcp.py`)
9. The app records the dismissal of a task one time, and only the orchestrator examines it. (`tests/test_learning.py`)

## Not implemented

### Project pass

The project pass will run one time each day and examine the last 30 days. It will group activity by person, topic, repository and place. If a group has a minimum of two sources or five items and agrees with no existing project, the orchestrator will create a project. It will also assign the tasks to the project. The user will be able to rename, merge or delete the project.

Example: twelve threads in two weeks mention “the Lisbon trip”, in mail, WhatsApp and a calendar.

```mermaid
flowchart TD
    Activity[(Activity of the last 30 days)] --> Group[Group by person, topic, repository and place]
    Group --> Size{Two sources or five items?}
    Size -->|No| Stop[No project]
    Size -->|Yes| Known{An existing project agrees?}
    Known -->|Yes| Stop
    Known -->|No| Create[Create the project and assign its tasks]
```

### Opportunities

An opportunity is work that the user has no obligation to do. For example, a GitHub issue in a watched repository agrees with work that the user frequently does. Or a DM asks for a collaboration. The orchestrator will dispatch an opportunity after the obligations, so that it waits behind them.

### More data for each task

- A task will record quoted excerpts and the references of more than one item.
- The sweep will also look for tasks that made no progress.
- A calendar event that is due in 24 hours or less will make its task urgent, although the task has no recorded commitment.

### Work after the daily limit

The first sweep after midnight will dispatch the items that the limit refused, with the earliest deadline first. Now the app starts that sweep only if activity or tasks changed. The order of the items is the decision of the orchestrator.

### Reasons for a dismissal

When the user dismisses a task, the user will be able to select a reason: **not mine**, **not important**, **already done** or **wrong project**. The app will send this reason to the discovery skill through the existing [improvement flow](activity-and-improvement.md). When a task agent skips an item that needs nothing, the app will also send that reason to the discovery skill. Thus the orchestrator will learn what not to dispatch, and it will not ask first.

### Connecting missing sources

If evidence refers to a source that is not connected, the orchestrator will mention the source in its next digest. An example is “Three emails mention a Discord thread; connecting Discord would let me follow it.” The orchestrator will never create an inbox row for this.

### Planned acceptance criteria

1. The fixture activity contains an email thread without an answer for 14 days and a promise with a date. Each one makes one dispatched task with evidence. A second sweep makes no duplicate, and a dismissed task stays dismissed in all sweeps.
2. The fixture activity in mail, chat and a calendar has one common topic. The project pass creates one project and assigns its tasks there.
3. With 60 fixture findings and a limit of 50, the app creates 50 tasks that day, in the order of their deadlines. It creates the remaining tasks after midnight.
4. The reason for a dismissal and the reason of an agent for a skip go to the improvement input of the discovery skill.
5. A new connector passes the common contract suite with fixtures. The suite examines stable keys, window limits, a failed page, zero writes during a poll, and the target. It also shows that the connector does not retry an uncertain write.
6. A VPS instance never polls a connector with `runs_on: desktop`.

## Open questions

- Discord: is a bot in the servers of the user satisfactory, although it cannot see the DMs of the user?
- Social posts: must the app ever send an original post, as opposed to a reply, without an approval? The answer now is no.
