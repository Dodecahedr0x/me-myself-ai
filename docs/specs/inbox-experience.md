# Inbox, focus card and board

**Status** — Implemented in the desktop app, except for the items in [Not implemented](#not-implemented). Covers [US-20, US-21, US-22, US-28, US-46 and US-47](../user-stories.md).

This specification replaces the old inbox of the [desktop workspace](dashboard.md#inbox-view). The other parts of that specification stay in force: the task list, connections, projects, rules, settings and the activity log. The file `inbox.py` contains the rules for the rows, and `tests/test_inbox.py` tests them.

## Purpose

The app operates like an email client for agents. Each task is one row with one agent behind it. A row comes into the inbox only when the agent needs the user. The user can answer it in a few seconds from the keyboard.

Some agents work, wait for a different person, or have a snoozed task. Their rows stay out of the inbox, and the board shows them.

The model comes from [Agentbox](https://github.com/savannahfeder/agentbox), an inbox for coding agents. MeMyselfAI is different in two ways:

- Most rows start from discovery in connected apps. The user does not type them.
- Each external write continues to obey the [dry-mode contract](task-workflow.md).

The license of the Agentbox code is GPL-3.0. Do not copy code or assets from it. Use only its interaction patterns.

```mermaid
stateDiagram-v2
    state "Not in the inbox" as Away
    state "Needs you or Urgent" as Inbox
    state "Put off until a time" as Later
    state "Out of the inbox" as Out
    [*] --> Away: The orchestrator, the inspector or the user starts work
    Away --> Inbox: Proposal, question, last failure, uncertain delivery or unread result
    Inbox --> Away: The user answers, approves, replies or retries
    Inbox --> Later: Later, if the row is not urgent
    Later --> Inbox: The time comes, a run ends or the row becomes urgent
    Inbox --> Out: The user closes, dismisses or marks it done
    Out --> Inbox: Undo, while the task is unchanged
    Out --> Away: Reply to a finished task
```

## Vocabulary

| Term | Meaning |
| --- | --- |
| Row | One task as the inbox or the board shows it. Existing task records become rows without migration. |
| Thread | The conversation between the user and the agents of the task. It contains summaries, questions, replies and proposals in order. Each agent run continues to be a new process. A reply starts a new run, and that run gets the thread as context. |
| Card | A row that is open in focus mode. |
| Option | A next step with a number. The card shows the options that the app and the agent offer. |
| Instance | One copy of the app in operation, on the laptop or on a VPS. See [instances and sync](instances-and-sync.md). |

## Inbox

The inbox lists only the rows that need the user. The order is the one order in [Priority](#priority).

The app never holds discovered work for triage by the user. The orchestrator dispatches it to task agents, as [proactive discovery](proactive-discovery.md) describes. A row comes into the inbox only when its agent needs the user.

### The orchestrator row

The thread of the [orchestrator](hermes-orchestrator.md) stays above the rows on each instance that has one.

- The row shows the first line of substance from the latest message of Hermes. The app ignores headings and lines that contain only a bold label. The row also shows the status of Hermes and its last sweep.
- The row has the label “New” until the user opens it. After that, the label is “Pinned”. The browser keeps this state.
- When the user opens the row, the assistant chat replaces the card. The chat has the thread, its task cards, the quick prompts and the message box.
- **R** moves the focus to the message box. **J** and **K** move between the chat and the rows. Typed text stays in the message box after a refresh.
- When no row needs the user, the app opens the chat by default.

### The two groups

Below the orchestrator row, the rows are in two groups:

1. **Urgent.** A row is urgent in one of these conditions:
   - The user gave it the Urgent tag.
   - A commitment in it is due in less than 24 hours.
   - The result of the delivery is uncertain.
2. **Needs you.** This group contains proposals that wait for approval, questions, failures after the automatic retries, and finished results that the user did not read.

Urgent rows have their own heading. An urgent row shows in the inbox although the user put it off until later.

A finished result is unread when the run of its agent ends and the task is done. Tasks that agents finished before the app had this function do not come into the inbox.

The inbox has a project filter. It has no counters, filter chips or groups by project. When the inbox is empty, it lists [the finished work](simpler-workspace.md#nothing-needs-you).

### The two lines of a row

Line one tells what the agent needs from the user. It is bold and has a maximum of 110 characters. The app selects the text from the state of the task:

| Task state | Line one |
| --- | --- |
| Question | The question. If the agent cannot open the checkout folder, line one asks for access to that folder. |
| Failed | “Failed: ” and the first sentence of the error. |
| Uncertain delivery | “Did this reach #launch? Record what happened.”, with the destination of the write. |
| Proposal or finished result with `ask` | The text that the task agent wrote as `ask`. |
| Proposal without `ask` | “Approve this reply to #launch?”, with the destination of the proposal. Each operation has its own words, for example “Push this fix and open its pull request in owner/repo?”. |
| Finished result without `ask` | “Done: ” and the title. |

Line two shows these items:

- The source with its account.
- The repository or the project.
- The instance where the agent operates.
- The priority tag, when it is not Medium.

These labels let the user tell rows with the same title apart.

A row goes out of the inbox when the user answers, approves, dismisses, snoozes or closes it. It comes back when its agent needs the user again.

## Focus card

When the user opens a row, the app shows one card. The order of the parts depends on the state of the task.

```mermaid
flowchart TD
    Open["The user opens a row"] --> Kind{"Does a proposal wait for approval?"}
    Kind -->|Yes| P1["Proposal, in full"]
    P1 --> P2["Options"]
    P2 --> P3["Summary"]
    Kind -->|No| Q1["Summary"]
    Q1 --> Q2["Why callout"]
    Q2 --> Q3["Options"]
    P3 --> Tabs["Tabs"]
    Q3 --> Tabs
```

- **Line one.** The card shows line one of the row in bold, and the task title adjacent to the status.
- **Summary.** The summary tells what the agent did and found. It uses plain sentences and has a maximum of approximately 200 words. The agent writes it as `summary`. If a finished task has no summary, the card shows the start of its result. **S** hides or shows the summary, and the browser keeps the selection.
- **Why.** A callout shows the error of a failure, an uncertain delivery, or the context of a question.
- **Proposal.** For an external write, this block shows the destination, the sending account, and the full content or the changes to the fields. It also shows the promises, the operation and the action version. While the proposal waits for approval, the block is above the options and the summary ([order](simpler-workspace.md#the-approval-card)). The block is never collapsed. This is the [review contract](dashboard.md).
- **Changes.** If the task has a worktree, the card shows the diff of the worktree against its base, with the new files. The diff opens adjacent to the card in a window that is wider than 1400 pixels. In a narrower window, the user opens the “Changes” tab. The app reads the diff with `git diff`. The limit is 300 KB.
- **Options.** The card shows a maximum of nine options with numbers. A maximum of one option has the label “Recommended”. Below them are **Reply** (R), **Later** (L) and a menu. The menu contains the full details, the priority tags, **Run on…** and the ignore controls.
- **Tabs.** The tabs are Log, Details, Changes, Files and Context. The tabs Changes and Files show only when the task has data for them.

### Options

The app makes the options of each row from the state of the task. Then it adds the options of the agent. Each option has an identifier.

When the user selects an option that acts immediately, the dashboard sends the identifier and the version on the screen. The service finds the identifier in the options of the current task. It refuses a different version. An option that opens a control sends nothing until the user completes that control.

Agents never write an approval option or a close option. The app never reads prose to find one.

| Option | When the app offers it | Effect |
| --- | --- | --- |
| Approve and send this version | A proposal has an account, a destination and a draft. | The app sends exactly the version on the screen. This option is recommended. |
| Always send … like this in a project | The same condition applies, and [the user can grant trust](simpler-workspace.md#granting-it-on-a-card). | The app opens a confirmation. Then it sends this version and trusts later ones. This option is never recommended. |
| A choice from the decision agent | A question has choices. | The app answers with that choice. The decision agent can mark one choice as recommended. |
| Answer in your own words | The task has a question. | The app moves the focus to the reply box. This option is recommended when there are no choices. |
| “Allow folder access” or “Choose the checkout…” | A question blocks the task because of a folder or a checkout. | The app opens the applicable control. |
| Retry | The task failed. | The app starts a new agent. |
| Record what happened | The delivery is uncertain. | The app opens the outcome form. |
| Looks good, mark it done | A finished result is unread. | The app marks it as read. |
| An option of the agent | The task has a proposal or a finished result. | The app sends the task back to its agent with that instruction. Nothing goes out of the instance. |
| Close this task | The task has a proposal, a question or a failure. | The app closes the task and keeps its history. **Z** undoes it. |

The result of the task agent has three optional fields in the [local agent contract](local-agent.md):

| Field | Content and limit |
| --- | --- |
| `ask` | One line. The app cuts it to 110 characters. |
| `summary` | The app cuts it to 2,400 characters. |
| `options` | A maximum of four items of `{label, detail, recommended}`. A label has a maximum of 80 characters. If the agent recommends more than one option, the app keeps only the first recommendation. |

The choices of the decision agent also have the field `recommended`. The bundled task-interaction skill gives the message rules for these fields.

After the user answers a card, its row goes out of the inbox. Then the app opens the row that took its place.

## Sending

When the user approves a write, the app dispatches it immediately through the [connector contract](connectors.md). There is no delay. The task goes to In progress on the board. Then its card shows the receipt or the failure.

The user cannot undo a send. Thus **E** and the option number operate only while the card is on the screen. They operate on an approval only when the card shows the proposal block. In a narrow window that shows the list, they do nothing.

If there are two or more instances, the owner of the task sends the write. The [ownership protocol](instances-and-sync.md#ownership-protocol) describes this. If the user approves on a different instance, that approval syncs to the owner.

```mermaid
sequenceDiagram
    actor User
    participant Screen as Dashboard
    participant Service as Service of this instance
    participant Owner as Owner instance
    participant Provider
    User->>Screen: Press E while the proposal is on the screen
    Screen->>Service: Option identifier and version
    alt The version is not the current version
        Service-->>Screen: Refusal, nothing is sent
    else The versions agree
        Service->>Owner: Approval, through sync if the owner is a different instance
        Owner->>Provider: One write of exactly that version
        Provider-->>Owner: Receipt or failure
        Owner-->>Screen: Task state with the receipt or the failure
    end
```

## Board

**B** changes between the inbox and the board. The [ticket board](ticket-board.md) specification describes the columns, the drags and the agent review. Each card opens in a [window over the board](ticket-board.md#the-ticket-window), and that window contains the focus card. The board shows only [active projects](ticket-board.md#active-projects).

## Starting work

**N** opens a compose box with a project selector. The default project is Global. The user types one task in plain language, or pastes a list.

- If there are two or more lines, and each line starts with a list marker, each item becomes its own task. The markers are `-`, `*`, `•`, `1.`, `1)` and a checkbox. The maximum is 50 items.
- All other text is one task. The first line is its title, and the other lines are its instructions.

New rows start as queued, in the Todo column. They go to the next instance that has capacity.

## Priority

The user gives a task the tag Urgent, High, Medium or Low from the menu of the card or from the palette. A task without a tag has the priority Medium.

A task agent cannot set or increase a priority. The inspector and the orchestrator give new tickets a first priority. That priority sets the order of the queue in a project, as the [ticket board](ticket-board.md#priority) describes. Only a tag from the user puts a row below the Urgent heading, and agents cannot change that tag.

In **Projects**, the arrows put the top-level projects in order. A child project takes the place of its parent. A project without a place comes after the projects that have one.

The inbox and the queue use the same order:

1. Urgent rows.
2. The place of the project.
3. The priority tag.
4. A task that has an answer or an instruction from the user, before new work.
5. The oldest task.

If there are more queued tasks than agent slots, the scheduler starts the tasks in this order.

## Failures

The process of an agent can fail. For example, the CLI exits with an error or gives a result that the app cannot read. The app then retries the run without help from the user, after 30 minutes, 2 hours and 8 hours. Timeouts keep their faster retries.

Only the user can correct some failures. Examples are edits that overlap on a moved branch, a command budget with nothing left, or a full disk. These failures come into the inbox immediately.

Between retries the task is scheduled. The board shows it in the Todo column with its start time, and the reason of the task tells when the next retry is. If the last retry fails, the task becomes Failed and comes into the inbox.

**Retry** starts a new agent immediately and sets the retry count to zero. The service also accepts it while an automatic retry waits. A successful run also sets the count to zero.

```mermaid
stateDiagram-v2
    [*] --> Run
    Run --> Finished: The run is successful, and the retry count goes to zero
    Run --> Scheduled: The agent process fails and a retry is left
    Scheduled --> Run: After 30 minutes, 2 hours or 8 hours
    Scheduled --> Run: Retry, and the retry count goes to zero
    Run --> Failed: The third retry fails, or only the user can correct the failure
    Failed --> Run: Retry starts a new agent
```

## Later

**L** puts the open row off until a time that the user selects. The presets are:

- In 3 hours.
- This evening, at 18:00, while that time is in the future.
- Tomorrow morning, at 09:00.
- Next Monday, at 09:00.
- A custom time in the local timezone of the user.

The app keeps the time in the task. Thus the time stays after a restart, and it syncs with the task.

A row that the user put off goes out of the inbox. On the board it stays in its column, and the card tells until when. The row comes back to Needs you at the selected time. It also comes back when its agent finishes a new run, or when the row becomes urgent. **Bring it back now** ends the wait.

## Undo

**Z** undoes the last change that the user made in this window. It operates on these changes: a close or a mark-done from the options, Later, and a priority change. It does not operate on a close from the **Close task** dialog, which also opens after a drag to Done.

The service keeps the previous values in the task. It restores them only while the task has the version that the change saved. Thus it refuses the undo after an agent or a different instance changed the task. The app never undoes sends, answers or replies.

## Keyboard

| Key | Where | Action |
| --- | --- | --- |
| J / ↓, K / ↑ | Inbox | Move between rows. |
| J / ↓, K / ↑ | Board | Move in a column. In the ticket window, **J** and **K** open the next ticket and the previous ticket. |
| ← → | Board | Move between columns. |
| ↵ | Inbox, board | Open the selected row. |
| esc | All views | Go back one level, from the card to the list. On the board, close the ticket window first, then go to the inbox. |
| 1–9 | Card | Select that option when the card is on the screen. |
| E | Card | Select the recommended option when the card is on the screen. If the option is an approval, the proposal must be on the screen. |
| R | Card | Reply in your own words. On a finished task, the reply sends the task back to its agent. |
| ⌘↵ | Reply box, assistant chat | Send the text. |
| N | All views | Make a new task. |
| L | Card, inbox | Put the row off until later. |
| Z | All views | Undo the last change in [Undo](#undo). You cannot undo a send. |
| S | Card | Show or hide the summary. |
| B | Inbox, board | Change between the list and the board. |
| ⌘K | All views | Open the command palette. |

The command palette contains these commands:

- The options of the open card, its priority, Later and Reply.
- New task, undo and task search.
- Each page by name.
- Notifications on or off.

The user types to filter the list. **↑** and **↓** move in the list, and **↵** starts the command.

Keys with one letter do nothing while a text field or a dialog has the focus. **Esc** goes out of the reply box first. The user can also do each action with the pointer, and the focus stays visible. The Tasks page keeps its letter shortcuts for rows.

## Navigation

The sidebar has [four places](simpler-workspace.md#four-places). The command palette opens each tab in them.

## Notifications

The [notifications](dashboard.md#notifications) section of the desktop workspace describes this function. The Mac app sends one notification for each change of state of a row that needs the user. This includes rows from paired instances. An instance without a desktop app does not send notifications. The user can set notifications to off in Settings or from the palette.

## Acceptance criteria

`tests/test_inbox.py` covers the rules of the service. `tests/test_board.py` covers the priority of agents, and `tests/test_notifications.py` covers the notifications. No test file covers the screen and keyboard results. Examine them in the dashboard with fixture tasks.

1. With fixture tasks in each state, the inbox lists exactly the review, question, uncertain, failed and unread finished rows. Urgent rows come first below their heading. Rows that are in progress, scheduled or put off show only on the board.
2. Each row shows line one with a maximum of 110 characters, the source with its account, the project or repository, and the instance. The user can tell two rows with the same title apart.
3. A review card shows the account, the destination, the full content and the version.
4. When the user selects **Approve** with **E**, the app sends exactly that version, and the fixture connector records one write. The service refuses an option with an older version and sends nothing. **Z** after that does not change the send.
5. The options of an agent never include an approval. The service refuses an option identifier that the row does not offer.
6. When the user selects an option of the agent, the task goes back to its agent with that instruction.
7. A finished run leaves an unread result in Needs you until the user marks it done or replies to it.
8. The orchestrator row is first in the list. When the user opens it, the app shows the chat, and **R** moves the focus to its message box. A task card in the chat opens the card of that task.
9. **1–9**, **E**, **R**, **L**, **N**, **S**, **B**, **Z**, **Esc** and **⌘K** do their actions. Letter keys do nothing while the user types in a field. When a narrow window shows the list, **E** does nothing. The user can also do each action with the pointer.
10. A pasted list of three items in the compose box makes three rows with independent agents.
11. A task in a project with a higher place comes before a High task in a lower project. Urgent comes before the two of them. With one free slot, the task in the top project starts first.
12. The app retries a failed agent run after 30 minutes, 2 hours and 8 hours before the failure comes into the inbox. An overlap that the agent did not resolve comes into the inbox immediately.
13. A row that the user put off goes out of the inbox. It comes back when its agent needs the user again.
14. Undo restores a closed question with its choices. The service refuses the undo after the task changed.
15. The board obeys the acceptance criteria of the [ticket board](ticket-board.md#acceptance-criteria).
16. No row asks the user if an agent must do discovered work.
17. The inbox, the card and the board stay usable in a narrow window.

## Not implemented

- A field for a deadline that a person stated, other than commitments.
- One notification for a batch of changes to the same row.
- Notifications for unread results of tasks that the user made.
- The complete first run below.

### First run

This is the plan for the first run. Some of its parts operate now in a different form. See [first run](simpler-workspace.md#first-run) and [guided setup](guided-setup.md).

1. The app looks for Claude Code and Codex CLI. This part operates now.
2. The app installs the [orchestrator](hermes-orchestrator.md) and connects it to the same Claude or ChatGPT subscription. It asks the user to complete each necessary sign-in step. See [shared agent setup](agents-and-app-mcp.md#shared-agent-setup).
3. The app offers to connect a first source, and mail is the first offer. The user can skip this step.
4. The app asks where agents must operate: **This computer**, **This computer and a VPS**, or **A VPS only**. See [instances and sync](instances-and-sync.md).
5. After the first connection, the orchestrator does a first sweep. It puts the result in its thread: what it read, what it found, and options to accept the tasks that it found.

The plan keeps the explicit sample workspace, which shows the full flow without accounts. The user can load it now from Settings.
