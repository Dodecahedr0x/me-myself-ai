# Inbox, focus card and board

**Status** — Implemented in the desktop app, except where marked *planned*. Covers [US-20, US-21, US-22, US-28, US-46 and US-47](../user-stories.md). It replaces the inbox described in the [desktop workspace](dashboard.md#inbox-view). Task list, connection, project, rule, settings and activity-log behavior in that spec stays in force. The row rules live in `inbox.py`, and `tests/test_inbox.py` checks them.

Not built yet: a stated-deadline field other than commitments, dragging a found task to Queued, and the first-run steps below.

## Intent

The app should feel like an email client for agents. Each task is one row with one agent behind it. A row reaches the inbox only when the agent needs the user. The user can answer it in a few seconds from the keyboard. Agents that are working, waiting on someone else, or snoozed stay out of the inbox. The board shows them.

This model is taken from [Agentbox](https://github.com/savannahfeder/agentbox), an inbox for coding agents. MeMyselfAI differs in two ways. Most rows start from discovery in connected apps instead of being typed by the user. Every external write still follows the [dry-mode contract](task-workflow.md). Agentbox code is GPL-3.0. Copy no code or assets from it. Reuse only interaction patterns.

## Vocabulary

| Term | Meaning |
| --- | --- |
| Row | One task as shown in the inbox or on the board. Existing task records become rows without migration. |
| Thread | The conversation between the user and the task's agents: summaries, questions, replies and proposals in order. Each agent run is still a fresh process. A reply starts a new run with the thread as context. |
| Card | A row opened in focus mode. |
| Option | A numbered next step an agent offers at the end of its message. |
| Instance | One running copy of the app, on the laptop or a VPS. See [instances and sync](instances-and-sync.md). |

## Inbox

The inbox lists only rows that need the user, in the one order described under [Priority](#priority). The [orchestrator](hermes-orchestrator.md) thread is pinned above them on every instance that has one. Its row shows the first line of substance from Hermes' latest message, skipping headings and lone bold labels, with Hermes' status and last sweep. It is marked **New** until the user opens it, which is remembered in the browser, and **Pinned** otherwise. Opening it shows the assistant chat in place of the card: the thread, with its task cards, quick prompts and the message box. **R** focuses the message box, J and K move between it and the rows, and a typed message survives the refresh. When nothing needs the user, the chat opens by default. Below it, the rows fall under two headings:

1. **Urgent.** A row is urgent when the user tagged it Urgent, a commitment in it is due within 24 hours, or the delivery outcome is uncertain. Urgent rows sit under their own heading, and an urgent row shows even while put off until later.
2. **Needs you.** Proposals waiting for approval, questions, failures after automatic retries, and finished results the user has not read yet.

A finished result is unread when its agent's run ends with the task done. Tasks finished before this change do not reach the inbox. The inbox has a project filter. It has no counters, filter chips or grouping. When it is empty, it lists [what was handled](simpler-workspace.md#nothing-needs-you).
Discovered work never waits for triage. The orchestrator dispatches it to task agents, as described in [proactive discovery](proactive-discovery.md). A row reaches the inbox only when its agent needs the user.

Each row shows two lines. Line one is what the agent needs from the user, in bold, in under 110 characters. The task agent writes it as `ask`. Without one, the app writes it from the task: the question, "Approve this reply to #launch?", "Failed: " and the first sentence of the error, or "Done: " and the title. Line two is the source with its account, the repository or project, the instance where the agent runs, and the user's priority tag when it is not Medium. Rows with the same title stay distinguishable by these labels.

Rows leave the inbox when the user answers, approves, dismisses, snoozes or closes them. A row comes back when its agent needs the user again.

## Focus card

Opening a row shows one card:

- **Line one** — the row's line one, in bold, with the task title beside the status.
- **Summary** — what the agent did and found, in plain sentences, at most about 200 words. The agent writes it as `summary`; a finished task without one shows the start of its result. The **S** key hides or shows it, and the choice is remembered.
- **Why** — a failure's error, an uncertain delivery, or the context of a question, in a callout.
- **Proposal** — for an external write: destination, sending account, full content or field changes, promises, and the operation and action version. While it waits for approval it comes first, above the options and the summary ([order](simpler-workspace.md#the-approval-card)). This block is never collapsed. This is the existing [review contract](dashboard.md).
- **Changes** — for a task with a worktree, the worktree's diff against its base, with new files, opens beside the card in windows at least 1400 pixels wide. Narrower windows show it in a **Changes** tab. It is read with `git diff` and is limited to 300 KB.
- **Options** — up to nine numbered next steps, at most one marked recommended. Beneath them: **Reply** (R), **Later** (L), and a menu with full details, the priority tags, **Run on…** and the ignore controls.
- **Tabs** — Activity, Details, Changes, Files and Context, as before.

The app builds each row's options from the task's state, and adds the agent's own options. Every option has an id, and picking one sends that id with the version on screen. The service resolves the id against the current task and refuses a different version. Agents never write an approval or a close option, and the app never parses prose for them.

| Option | Offered when | Effect |
| --- | --- | --- |
| Approve and send this version | Review with account, destination and draft present | Sends exactly the displayed version. Recommended. |
| Always send … like this in a project | Same, when [trust can be granted](simpler-workspace.md#granting-it-on-a-card) | Opens a confirmation, then sends this version and trusts later ones. Never recommended. |
| A choice from the decision agent | Question with choices | Answers with that choice. The decision agent may mark one recommended. |
| Answer in your own words | Question | Focuses the reply box. Recommended when there are no choices. |
| Allow folder access, Choose the checkout… | Blocked question | Opens the existing control. |
| Retry | Failed | Starts a fresh agent. |
| Record what happened | Uncertain delivery | Opens the existing outcome form. |
| Looks good, mark it done | Unread finished result | Marks it read. |
| An agent option | Review or finished result | Sends the task back to its agent with that instruction. Nothing leaves the instance. |
| Close this task | Review, question or failure | Closes the task and keeps its history. Z undoes it. |

The task agent's result gains three optional fields in the [local agent contract](local-agent.md): `ask` (one line, cut to 110 characters), `summary` (cut to 2,400 characters) and `options` (up to four of `{label, detail, recommended}`, labels up to 80 characters, the first recommended one kept). Decision choices gain `recommended`. The bundled task-interaction skill gives the message rules these fields follow.

After the user answers a card and the row leaves the inbox, the row that took its place opens.

## Sending

Approving a write dispatches it immediately, with no delay, through the [connector contract](connectors.md). The card moves to Working, then shows the receipt or the failure. A send cannot be undone, so **E** and the option number act only while the card is on screen, and act on an approval only when its proposal block is rendered. In a narrow window showing the list, they do nothing. With several instances, the task's owner sends, as described in the [ownership protocol](instances-and-sync.md#ownership-protocol). An approval made on another instance syncs to the owner.

## Board

**B** switches between the inbox and the board. The [ticket board](ticket-board.md) spec defines its columns, drags and agent review. Any card opens in a [window over the board](ticket-board.md#the-ticket-window), which holds the focus card. Only [active projects](ticket-board.md#active-projects) show.

## Starting work

**N** opens a compose box with a project picker, defaulting to Global. The user types one task in plain language, or pastes a list. When there are two or more lines and every line starts with a list marker (`-`, `*`, `•`, `1.`, `1)` or a checkbox), each item becomes its own task, up to 50. Any other text is one task: the first line is its title and the rest its instructions. New rows start Queued and go to the next instance with capacity.

## Priority

The user tags a task Urgent, High, Medium or Low from the card's menu or the palette. Untagged tasks count as Medium. A task agent cannot set or raise a priority. The inspector and the orchestrator give new tickets a starting priority, which orders the queue within a project, as in the [ticket board](ticket-board.md#priority). Only a tag the user set puts a row under Urgent, and agents cannot change it. Under **Projects**, the arrows put top-level projects in order. A child project takes its parent's place, and a project not yet ordered comes after the ordered ones.

One order serves both the inbox and the queue. Urgent comes first, then the project's place, then the tag, then a task with an answer or instruction from the user ahead of new work, then the oldest. When there are more queued tasks than agent slots, the scheduler starts tasks in this order.

## Failures

A run whose agent process fails, for example when the CLI exits with an error or returns an unreadable result, is retried on its own after 30 minutes, 2 hours and 8 hours. Timeouts keep their faster retries. Failures only the user can resolve, such as overlapping edits on a moved branch, a spent command budget or a full disk, reach the inbox at once. Meanwhile the task sits in Waiting on the board, with the next retry in its reason. After the last retry fails, the task is Failed and reaches the inbox. Retry starts a fresh agent at once, including while an automatic retry is waiting, and resets the count. A successful run resets it too.

## Later

**L** puts the open row off until a chosen time. Presets: in 3 hours, this evening (18:00, while it is still ahead), tomorrow morning (09:00), next Monday (09:00), or a custom time in the user's local timezone. The time is stored on the task, so it holds after a restart and syncs like the task. A row put off sits in Waiting and returns to Needs you at that time. It also returns when its agent finishes another run, or when it becomes urgent. **Bring it back now** ends the wait.

## Undo

**Z** undoes the user's last close, Done drag, mark-done, Later or priority change in this window. The service keeps the previous values on the task and restores them only while the task is still at the version the change saved, so it refuses once an agent or another instance changed the task. Sends, answers and replies are never undone.

## Keyboard

| Key | Where | Action |
| --- | --- | --- |
| J / ↓, K / ↑ | Inbox | Move between rows. In the board's ticket window, **J** and **K** open the next and previous ticket. |
| ← → | Board | Move between columns |
| ↵ | Inbox, board | Open the selected row |
| esc | Anywhere | Go back one level: diff, card, list. On the board, close the ticket window first. |
| 1–9 | Card | Pick that option, when the card is on screen |
| E | Card | Pick the recommended option, when the card is on screen. When it is an approval, the proposal must be on screen. |
| R | Card | Reply in your own words. On a finished task, the reply sends it back to its agent. |
| ⌘↵ | Compose, reply | Send |
| N | Anywhere | New task |
| L | Card, inbox | Later |
| Z | Anywhere | Undo the last dismiss, snooze or close. Sends cannot be undone. |
| S | Card | Show or hide the summary |
| B | Inbox, board | Switch list and board |
| ⌘K | Anywhere | Command palette: the open card's options, priority, Later and Reply, new task, undo, every page by name, task search, and notifications on or off. Type to filter, ↑ ↓ and ↵ to run. |

Single-letter keys do nothing while a text field or dialog has focus. Esc leaves the reply box first. All actions are also reachable by pointer, and focus stays visible. The Tasks page keeps its row letter shortcuts.

## Navigation

The sidebar has [four places](simpler-workspace.md#four-places). The command palette reaches every tab in them.

## Notifications

Implemented as described in [notifications](dashboard.md#notifications): the Mac app notifies once per state change for rows that need the user, including rows from paired instances, and a headless instance does not notify. The user can turn notifications off in Settings or from the palette. *Planned:* batching per row, and notifying for unread results the user filed themselves.

## First run

*Planned.*

1. The app checks for Claude Code and Codex CLI, as today.
2. It installs the [orchestrator](hermes-orchestrator.md) and has it use the same Claude or ChatGPT subscription, asking the user to complete any sign-in step. See [shared agent setup](agents-and-app-mcp.md#shared-agent-setup).
3. It offers to connect a first source, starting with mail. Skipping is allowed.
4. It asks where agents should run: **This computer**, **This computer and a VPS**, or **A VPS only**. See [instances and sync](instances-and-sync.md).
5. After the first connection, the orchestrator runs a first sweep. It posts the outcome in its thread: what it read, what it found, and options to accept the found tasks.

An explicit sample workspace still demonstrates the whole flow without accounts.

## Acceptance criteria

- With fixture tasks in every state, the inbox lists exactly the review, question, uncertain, failed and unread finished rows. Urgent rows come first under their heading. Working, scheduled and put-off rows appear only on the board.
- Each row shows line one under 110 characters, source with account, project or repository, and instance. Two rows with the same title are distinguishable.
- Opening a review card shows the account, destination, full content and version. Picking **Approve** with E sends exactly that version, and the fixture connector records one write. A pick naming an older version is refused, and nothing is sent. **Z** afterwards does not affect the send.
- An agent's options never include an approval, and the service refuses an option id the row does not offer.
- Picking an agent option sends the task back to its agent with that instruction.
- A finished run leaves an unread result in Needs you until it is marked done or replied to.
- The orchestrator row is first in the list. Opening it shows the chat, and **R** focuses its message box. A task card linked in the chat opens that task's card.
- **1–9**, **E**, **R**, **L**, **N**, **S**, **B**, **Z**, **Esc** and **⌘K** perform their actions. Letter keys are inert while typing in a field. With the list showing in a narrow window, **E** does nothing. Every action is also reachable by pointer.
- Pasting a three-item list into compose creates three rows with independent agents.
- A project higher in the order comes before a High task in a lower project. Urgent beats both. With one free slot, the task in the top project starts first.
- A failed agent run is retried after 30 minutes, 2 hours and 8 hours before it reaches the inbox. An unresolved overlap reaches the inbox at once.
- A row put off until later leaves the inbox and returns when its agent needs the user again. Undo restores a closed question with its choices, and is refused once the task changed.
- The board meets the acceptance criteria of the [ticket board](ticket-board.md#acceptance-criteria).
- No row asks the user whether discovered work should be done.
- A narrow window keeps the inbox, card and board usable.
