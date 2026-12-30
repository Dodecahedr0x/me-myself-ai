# Ticket board

**Status** — Implemented, except where [Not implemented](#not-implemented) says otherwise. Covers [US-48 and US-52](../user-stories.md). It replaces the board planned in [inbox, focus card and board](inbox-experience.md#board). The flow is inspired by [OpenAI Symphony](https://github.com/openai/symphony), which runs one coding agent per Linear ticket. No code is copied from it.

## Intent

Work moves across a board like tickets in Linear. Connected accounts fill the backlog. Agents judge which tickets are worth doing, do them in priority order, and check each other's work. The user watches the board, and is needed only in one column: **Needs you**.

```mermaid
stateDiagram-v2
    [*] --> Backlog: Account activity
    [*] --> Todo: You, a promise you made, or a schedule
    Backlog --> Todo: Inspector promotes, with a priority
    Backlog --> NotPromoted: Inspector finds nothing to do
    NotPromoted --> Backlog: New activity on the item
    NotPromoted --> Todo: You or the orchestrator promote it
    Todo --> InProgress: Highest priority first
    InProgress --> AgentReview: Proposal or result ready
    InProgress --> HumanReview: Question or failure
    AgentReview --> Todo: Changes requested
    AgentReview --> HumanReview: Passed, needs approval
    AgentReview --> InProgress: Passed, a live-mode rule sends it
    AgentReview --> Done: Passed, local result
    HumanReview --> Todo: You give feedback or answer
    HumanReview --> InProgress: You approve, the app sends
    InProgress --> Done: Delivered
```

## Columns

| Column | Task statuses | What moves a ticket on |
| --- | --- | --- |
| Backlog | `backlog` | An inspector agent |
| Todo | `queued`, `scheduled` | A free agent slot, by priority |
| In progress | `working`, `sending` | The task agent, or the delivery |
| Agent review | `reviewing` | A reviewer agent |
| Needs you | `review`, `question`, `failed`, `uncertain` | The user |
| Done | `done` in the last 7 days | — |

Tickets that are closed, dismissed, paused or not promoted are off the board, and so is every ticket of a project that is [not active](#active-projects). The Backlog column links to them in the Tasks list. Tasks from before this feature need no migration.

## Backlog and inspection

- Every activity item read from a connected account that the user did not write becomes a `backlog` ticket at once, with the item's title, text, account and link. The ticket's id is the item's id, so the same item never makes two tickets.
- A fresh **inspector** agent reads the item, its thread and the discovery guidance, as [discovery](proactive-discovery.md) already did. It promotes the ticket to Todo with a clear title, project, reason and priority. Otherwise the ticket becomes `skipped` with `declined` set, and its reason is kept.
- Declined items are inspected again every four hours, as before. New activity on a declined item puts it back in the backlog.
- If inspection fails, the ticket stays in the backlog and is retried after five minutes.
- The user's own messages make no ticket. Promises found in them still become follow-up tasks, in Todo.
- The orchestrator's `dispatch_task` promotes a backlog or declined ticket to Todo. It counts against the daily limit. For a ticket already past the backlog it returns the existing task, as before.
- Work the user created, accepted from suggestions, promised or scheduled starts in Todo.

## Priority

Priorities are Urgent, High, Medium and Low. A ticket without one counts as Medium. They are the tags defined in the [inbox spec](inbox-experience.md#priority), with one order for the inbox, the board and the queue.

- When an agent slot frees up, the app starts waiting agent reviews first, because they finish started work. Then it follows the inbox order: urgent by the user, the user's project order, the priority, answered tickets, the oldest. The slot limit is unchanged.
- The inspector sets the first priority. The orchestrator can change it on tickets in Backlog and Todo with `prioritize_task`, and each sweep asks it to rank Todo.
- A priority the user sets wins. Agents cannot change it afterwards. An agent's Urgent orders the queue but does not put a row under Urgent in the inbox.
- Changing a priority never invalidates a proposal or interrupts a running agent.

## Agent review

When a task agent finishes with a proposal or a local result, the ticket goes to `reviewing`. A fresh **reviewer** agent, not the one that did the work, gets the request, the source item, the proposal or result, the changed files, the commands the app recorded, and earlier review rounds. It cannot edit, send or run anything. It answers `pass` or `changes`, with a summary and a list of required changes.

- **Pass.** A proposal goes to Needs you. In live mode, the normal [delivery rules](delegation-and-style.md) decide whether it is sent without the user. A local result goes to Done, and waits in the inbox as an unread result.
- **Changes requested.** The ticket goes back to Todo with the list in `required_changes`. The earlier proposal or result is kept in `previous_attempt`, and the task keeps its worktree and edits. A new agent continues from there, and the next review checks the list.
- **Limit.** After three reviews that request changes in a row, the ticket goes to the user. A proposal goes to Needs you with the open points shown. A result becomes a failure that lists them.
- **Reviewer unavailable.** A failed review is retried twice, a minute apart. Then the ticket moves on, marked as not reviewed.
- A proposal that did not pass, or was not reviewed, is never sent automatically, whatever the rules say.
- A review covers one version. If the ticket changes meanwhile, the verdict is dropped.
- Not reviewed: calendar events, new issues and pull request forms the app fills in, the closing check after a delivery, samples, and the app's own checks and reports, which have their own steps.
- **Settings → Agents → Agent review** turns this off. Work then goes straight to Needs you or Done, and tickets already waiting move on without a verdict. Such a ticket still needs approval.

Agent review never replaces the [dry-mode contract](task-workflow.md). It can only hold work back. It cannot approve or send.

## The board

- The board is the first tab of [Work](simpler-workspace.md#four-places). Columns scroll sideways when they do not fit. Each has a status mark, a name and a count.
- A card shows the source and place, the title, the priority, and one line on what is happening: an agent at work, the reviewer's summary, or what the user must do. **Changes requested** marks a returned ticket.
- Within a column, cards follow the inbox order. Done sorts newest first. A card put off until later stays in Needs you and says until when.
- Clicking any card opens the [ticket window](#the-ticket-window) over the board.
- **B** switches between the board and the inbox. ← → move between columns, **J** and **K** within one, and **↵** opens the selected card.
- Filters: search, and instance when paired. [Active projects](#active-projects) decides which projects show.
- Dragging a card moves it only where the user has authority:

| Drag | Effect |
| --- | --- |
| Backlog to Todo | Promotes it without waiting for inspection |
| Agent review or Needs you to Todo | Opens feedback, which sends it back |
| Any column to Done | Asks, then closes the ticket |
| Anything else | Refused with a short explanation |

No drag approves or sends. Every drag has a button in the task's details.

## The ticket window

A ticket opens in a window over the board, in every column. The board stays behind it, and nothing navigates to the inbox.

- The top names the source and place, the ticket's position in its column, previous and next, and close. **Esc**, close, or a click outside goes back to the board with the focus on that ticket's card.
- The left side holds what the [focus card](inbox-experience.md#focus-card) holds: the ask, the full proposal, the numbered options, the agent's summary, then the log, details and context. A ticket that needs nothing from the user starts with one line on what is happening, then the log. The right side holds the status, priority, project, place, instance, age, the last agent review, and the ticket's other actions.
- The reply box stays at the bottom while the agent can take a reply. A reply not yet sent is kept when the window closes.
- The option keys, **E**, **R**, **L**, **S** and **Z** work as on the focus card, with the same rule that a proposal is approved only while it is on screen in full. **J** and **K** move to the next and previous ticket in the column.
- Once the user has answered, sent it back, put it off or closed it, the window closes. If that fails, it stays open and says why.
- The window follows the ticket while an agent changes it. It closes when the ticket leaves the board.
- In a narrow window it fills the screen.

## Active projects

**Active projects**, beside the search, lists every named project with a switch, and says how many open tickets it has. It is the workspace [ignore list](task-workflow.md) for projects, shown the other way round, so it is saved, synced and enforced where that list is.

- The board shows only tickets of active projects, including finished ones. Agents do not discover, prepare, review or send work for the others.
- Switching a project off covers its sub-projects, whose switches then say which project turned them off, and its repositories, wherever they are used.
- A ticket being worked on when its project is switched off is paused, and the result of that run is dropped. A request already handed to a provider can finish. A delivery whose outcome is uncertain stays in the inbox until the user records it.
- A paused ticket keeps its proposal, question or failure. Switching the project back on returns it to the same column with the same text, as a new version. An approval given before the pause does not carry over, and a proposal only the user may send stays that way. Other tickets go back to the backlog, or to Todo for a fresh agent.
- New activity on a paused ticket's source retires the kept proposal or question, so the ticket returns to Todo instead.
- Items with no project are always shown, because agents must read them to sort them. An item sorted into a project that is off pauses there.
- Repositories on the ignore list are not switches. When there are any, the menu says how many and links to the list.

## Ticket log

Each ticket has a **Log**, so the user can find out what went wrong without reading files on disk. It is a tab in the ticket's details and in the Inbox's open task.

- It lists everything recorded for the ticket, oldest first, with the time to the second: stage changes, inspection, each agent run, commands and their exit codes, files edited, tool calls to the app, reviews with the changes requested, priority changes, the user's actions, handoffs and deliveries.
- An agent run shows its role and CLI when it starts. Its result, failure or stop shows how long it took.
- When the CLI fails, the entry keeps the end of its own output, up to 4 KiB, next to the app's message. Credentials the app passed to the CLI and text shaped like a token are replaced with "[removed]". The ticket's error message stays short.
- A run cut short because the ticket changed is logged as stopped, with the reason. It is not a problem.
- Long entries show one line and open to the full text. **Problems** shows only failures, refusals, failed commands and requested changes, with a count. **Copy log** copies the whole log as text.
- A failed ticket has a **View log** button beside its other actions.
- The log updates while it is open, and open entries stay open.
- It is the existing activity history, so older tickets have one too, and paired instances share it. It shows the latest 500 entries.

### Saved instructions

Each agent run on a ticket keeps the exact text the agent received: its role instructions, the rules, the ticket, the source messages and the files supplied. When a run continues after a command, the last text is kept, because it repeats the earlier ones.

- **Show full instructions** on the "started" entry loads and shows it, with **Copy instructions**. **Copy log** leaves it out.
- It is stored compressed on the instance that ran the agent and is never synced, because it contains the user's messages. Another instance says where it is instead.
- The newest 20 runs per ticket are kept, for at most 30 days.
- Runs from before this feature have none.

## Several instances

The owner of a ticket inspects, works on and reviews it, under the [ownership protocol](instances-and-sync.md#ownership-protocol). A backlog ticket moves with its connection, so the instance that reads an account also inspects its tickets. A ticket in agent review that is taken over from a silent instance goes back to Todo.

## Acceptance criteria

Verified in `tests/test_board.py` unless noted.

- Ingesting an item creates one `backlog` ticket before any agent runs. An item the user wrote creates none.
- An inspector that finds work promotes the same ticket with its priority. One that does not leaves it `skipped`, `declined`, with the reason. New activity returns it to the backlog.
- A failed inspection leaves the ticket in the backlog.
- With one slot, an urgent ticket created last starts before older medium ones, and a waiting review starts before both.
- A user's priority survives inspection and `prioritize_task`. Setting it leaves the version unchanged.
- A finished proposal is `reviewing` first. A pass puts the same text in Needs you and nothing is sent. In live mode with an allowing rule, it is sent only after the pass.
- Requested changes put the ticket in Todo with the list and the earlier attempt. The next agent receives both. A later pass clears the list.
- After three rounds, a proposal waits for the user and is not sent, even in live mode. A result fails with the open points.
- A reviewer that keeps failing hands over a proposal marked as not reviewed, which is not sent automatically.
- A reply submitted through the app MCP server is reviewed the same way.
- With agent review off, work goes straight to Needs you or Done.
- `dispatch_task` promotes backlog and declined tickets once, and counts them against the limit.
- A failing CLI leaves an "Agent failed" entry on the ticket with the CLI's output and no credential. A successful app tool call, a refused one, and a run stopped by a change to the ticket each leave an entry. The `tests/test_worker.py` suite covers the captured output.
- Requested changes appear in the log in full.
- The saved instructions equal what the CLI receives. The 21st-newest run's and those older than 30 days are removed. Another instance's are reported as not here (`tests/test_http.py`).
- Switching a project off pauses its tickets and starts no agent for them. Switching it on returns a proposal, a question, a failure and a ticket in agent review to their columns unchanged, with a higher version. The version approved before is refused. A proposal that was not reviewed is still not sent automatically in live mode.
- A new message in a paused ticket's thread, or a change to its source item, sends it to Todo without the earlier proposal when the project is switched on.
- Checked in a browser with fixture data: every column's card opens the window and leaves the address on the board; Esc, close and a click outside return to the board; previous and next, the keys, a reply draft kept after closing; each project switch, a sub-project, and a narrow window.
- Checked by hand in a browser with fixture data: the log's order, Problems, opening an entry, Copy log and View log; columns, cards, filters, each drag, a narrow window.

## Not implemented

- Editing the columns, and moving tickets to Linear or reading them from it.
