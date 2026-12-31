# Ticket board

**Status**: Implemented, with the exceptions in [Not implemented](#not-implemented). Covers [US-48 and US-52](../user-stories.md). This board replaces the board that [inbox, focus card and board](inbox-experience.md#board) planned.

[OpenAI Symphony](https://github.com/openai/symphony) gave the idea for the flow. Symphony runs one coding agent for each Linear ticket. This app contains no code from Symphony.

## Purpose

Work moves across a board, as tickets do in Linear. Connected accounts fill the backlog. Agents decide which tickets have value, do them in priority order, and examine the work of other agents. The user can look at the board at all times. The board needs the user in one column only: **Needs you**.

```mermaid
stateDiagram-v2
    state "Not promoted" as NotPromoted
    state "In progress" as InProgress
    state "Agent review" as AgentReview
    state "Needs you" as NeedsYou
    [*] --> Backlog: Account activity
    [*] --> Todo: The user, a promise or a schedule
    Backlog --> Todo: Inspector promotes, with a priority
    Backlog --> NotPromoted: Inspector finds nothing to do
    NotPromoted --> Backlog: New activity on the item
    NotPromoted --> Todo: The user, the orchestrator or a new inspection promotes it
    Todo --> InProgress: Highest priority first
    InProgress --> AgentReview: Proposal or result ready
    InProgress --> NeedsYou: Question or failure
    AgentReview --> Todo: Changes requested
    AgentReview --> NeedsYou: Passed, needs approval
    AgentReview --> NeedsYou: Three reviews in a row requested changes
    AgentReview --> InProgress: Passed, a live-mode rule sends it
    AgentReview --> Done: Passed, local result
    NeedsYou --> Todo: The user gives feedback or an answer
    NeedsYou --> InProgress: The user approves, the app sends
    InProgress --> Done: Delivered
```

## Columns

| Column | Task statuses | What moves a ticket to the next column |
| --- | --- | --- |
| Backlog | `backlog` | An inspector agent |
| Todo | `queued`, `scheduled` | A free agent slot, by priority |
| In progress | `working`, `sending` | The task agent, or the delivery |
| Agent review | `reviewing` | A reviewer agent |
| Needs you | `review`, `question`, `failed`, `uncertain` | The user |
| Done | `done` in the last 7 days | Nothing |

The board does not show tickets that are closed, dismissed, paused or not promoted. It also does not show the tickets of a project that is [not active](#active-projects). The Backlog column gives the number of tickets that are not promoted, and links to them in the Tasks list. It is not necessary to migrate tasks from before this feature.

## Backlog and inspection

The app reads activity items from the connected accounts. Each item that the user did not write becomes a `backlog` ticket immediately. The ticket has the title, text, account and link of the item. The ID of the ticket is the ID of the item, thus the same item never makes two tickets.

A new **inspector** agent then reads the item, its thread and the discovery guidance, as in [discovery](proactive-discovery.md). The inspector has two possible results:

- **There is work to do.** The inspector promotes the ticket to Todo, with a clear title, a project, a reason and a priority.
- **There is nothing to do.** The ticket becomes `skipped` with `declined` set. The app keeps the reason.

These rules also apply:

- An inspector examines each declined item again every four hours. A GitHub item that is closed or merged is an exception: the app waits for [new activity](task-workflow.md#discovery-checks-each-version-once).
- New activity on a declined item puts the ticket back in the backlog.
- If the inspection fails, the ticket stays in the backlog. The app tries again after five minutes.
- The messages of the user make no backlog ticket. A promise in such a message still becomes a follow-up task in Todo.
- An open pull request that the user wrote gets a task by [a different rule](task-workflow.md#your-own-pull-requests).
- The `dispatch_task` tool of the orchestrator promotes a backlog ticket or a declined ticket to Todo. This promotion counts against the daily limit. For a ticket that already left the backlog, the tool returns the existing task.
- Work starts in Todo if the user created it, accepted it from the suggestions, promised it or scheduled it.

## Priority

The priorities are Urgent, High, Medium and Low. A ticket without a priority counts as Medium. The priorities are the tags that the [inbox specification](inbox-experience.md#priority) defines. The inbox, the board and the queue use the same order.

When an agent slot becomes free, the app starts the agent reviews first, because they finish work that already started. The app then obeys this order:

1. Tickets that the user set to Urgent.
2. The project order of the user.
3. The priority.
4. Tickets with an answer from the user.
5. The oldest ticket.

The board does not change the slot limit.

- The inspector sets the first priority.
- The orchestrator can change the priority of tickets in Backlog and Todo with `prioritize_task`. Each sweep tells the orchestrator to rank Todo.
- A priority from the user wins. Agents cannot change it afterwards.
- A priority of Urgent from an agent changes the order of the queue. It does not put a row below Urgent in the inbox.
- A change of priority never makes a proposal invalid. It never interrupts an agent that runs.

## Agent review

When a task agent finishes with a proposal or a local result, the ticket goes to `reviewing`. A new **reviewer** agent then examines the work. The reviewer is never the agent that did the work.

The reviewer gets this information:

- the request and the source item
- the proposal or the result
- the changed files
- the commands that the app recorded
- the earlier review rounds.

The reviewer cannot edit, send or run anything. Its answer is `pass` or `changes`, with a summary and a list of the necessary changes.

```mermaid
flowchart TD
    Finish["A task agent finishes"] --> Kind{"Does this kind of work get a review?"}
    Kind -- No --> On["The ticket goes to Needs you or Done"]
    Kind -- Yes --> Review["A reviewer agent examines one version"]
    Review -- "Review failed" --> Retry{"Two retries done?"}
    Retry -- "No, wait one minute" --> Review
    Retry -- Yes --> Marked["The ticket moves on, marked as not reviewed"]
    Review -- "The ticket changed" --> Drop["The app drops the verdict"]
    Review -- pass --> Outcome{"Proposal or local result?"}
    Outcome -- Proposal --> Rules["Needs you, or delivery by the live-mode rules"]
    Outcome -- "Local result" --> Done["Done, unread in the inbox"]
    Review -- changes --> Third{"Third such review in a row?"}
    Third -- No --> Todo["Todo, with the list of changes"]
    Todo --> Finish
    Third -- Yes --> User["Needs you, with the open points"]
```

- **Pass.** A proposal goes to Needs you. In live mode, the usual [delivery rules](delegation-and-style.md) decide if the app sends it without the user. A local result goes to Done, and stays in the inbox as an unread result.
- **Changes requested.** The ticket goes back to Todo with the list in `required_changes`. The app keeps the earlier proposal or result in `previous_attempt`. The task keeps its worktree and its edits. A new agent continues from there, and the next review examines the list.
- **Limit.** After three reviews in a row that request changes, the ticket goes to the user. A proposal goes to Needs you and shows the open points. A result becomes a failure that lists the open points.
- **Reviewer unavailable.** The app retries a failed review two times, with one minute between them. The ticket then moves on, marked as not reviewed.
- **No automatic delivery.** The app never sends a proposal automatically if the proposal did not pass, or if no reviewer examined it. The rules cannot change this.
- **One version.** A review is for one version. If the ticket changes during the review, the app drops the verdict.

Some work gets no review:

- calendar events
- new-issue forms and pull-request forms that the app fills in
- the last check after a delivery
- samples
- the checks and the reports of the app itself, which have their own steps.

**Settings → Agents → Agent review** stops this function. Work then goes directly to Needs you or Done. Tickets that already wait for a review move on without a verdict. A proposal from such a ticket still must have an approval.

Agent review never replaces the [dry-mode contract](task-workflow.md). It can only hold work back. It cannot approve or send.

## The board

The board is the first tab of [Work](simpler-workspace.md#four-places). The columns scroll horizontally if they do not fit. Each column has a status mark, a name and a count.

- A card shows the source and the place, the title, the priority, and one line about the current state. That line tells that an agent does the work, gives the summary of the reviewer, or tells the user what to do.
- **Changes requested** marks a ticket that a reviewer returned.
- The cards in a column are in the inbox order. In Done, the newest card is first.
- A card that the user put off until later stays in Needs you and shows the time when it returns.
- A click on a card opens the [ticket window](#the-ticket-window) over the board.
- The filters are the search, and the instance if the app is paired. [Active projects](#active-projects) controls which projects the board shows.

| Key | Effect |
| --- | --- |
| **B** | Changes between the board and the inbox |
| **←** and **→** | Go to the column on the left or on the right |
| **J** and **K** | Go to the next or the previous card in the column |
| **↵** | Opens the selected card |

The user can drag a card only to a column where the user has authority:

| Drag | Effect |
| --- | --- |
| Backlog to Todo | The app promotes the ticket and does not wait for the inspection |
| Agent review or Needs you to Todo | The app opens a feedback form, which sends the ticket back |
| Any column to Done | The app asks for a confirmation, then closes the ticket |
| All other drags | The app refuses the drag and gives a short explanation |

A ticket with an uncertain delivery is an exception. The user cannot drag it to Todo, because the user must record the outcome first.

A drag never approves or sends. For each drag, the details of the task have a button with the same effect.

## The ticket window

A ticket from any column opens in a window over the board. The board stays behind the window. The app does not go to the inbox.

- **Top.** The top shows the source and the place, the position of the ticket in its column, and buttons for previous, next and close.
- **Close.** The **Esc** key, the close button or a click outside the window goes back to the board. The focus goes to the card of that ticket.
- **Left side.** The left side has the content of the [focus card](inbox-experience.md#focus-card). This content is the ask, the full proposal, the numbered options and the summary of the agent. The log, the details and the context come next. If the ticket needs nothing from the user, one line about the current state comes first, and then the log.
- **Right side.** The right side shows the status, priority, project, place, instance and age. It also shows the last agent review and the other actions of the ticket.
- **Reply box.** The reply box stays at the bottom while the agent can get a reply. The app keeps an unsent reply when the window closes.
- **Keys.** The option keys, **E**, **R**, **L**, **S** and **Z** operate as on the focus card. The user can approve a proposal only while the full proposal is on the screen. **J** and **K** go to the next and the previous ticket in the column.
- **After an action.** The window closes after the user answers the ticket, sends it back, puts it off or closes it. If the action fails, the window stays open and gives the reason.
- **Updates.** The window shows the changes that an agent makes to the ticket. It closes when the ticket leaves the board.
- **Narrow window.** In a narrow app window, the ticket window fills the screen.

## Active projects

The **Active projects** menu is adjacent to the search. It lists each named project with a switch and the number of open tickets. The menu shows the workspace [ignore list](task-workflow.md#excluding-work-and-closing-tasks) for projects in the opposite sense: an active project is a project that is not on the list. Thus the app saves, syncs and applies the switches as it does the ignore list.

```mermaid
flowchart TD
    Off["The user switches a project off"] --> Pause["The app pauses its tickets and starts no agent"]
    Pause --> News{"New activity on the source?"}
    News -- Yes --> Retire["The app retires the proposal or question that it kept"]
    News -- No --> Kept["The proposal, question or failure stays"]
    Retire --> On1["The user switches the project on"]
    Kept --> On2["The user switches the project on"]
    On1 --> Fresh["Todo, for a new agent"]
    On2 --> Same["The same column and text, with a new version"]
```

- **Effect.** The board shows only tickets of active projects. This is also true for finished tickets. Agents do not discover, prepare, review or send work for the other projects.
- **Children.** When the user switches a project off, its sub-projects and its repositories are also off. The switch of each sub-project names the project that turned it off. The repositories are off in each place that uses them.
- **Work in progress.** If an agent works on a ticket when its project goes off, the app pauses the ticket and drops the result of that run. A request that a provider already has can finish. A delivery with an uncertain outcome stays in the inbox until the user records the outcome.
- **Return.** A paused ticket keeps its proposal, question or failure. When the user switches the project on, the ticket returns to the same column with the same text, as a new version. Other tickets go back to the backlog, or to Todo for a new agent.
- **Approval.** An approval from before the pause is not valid for the new version. If only the user could send a proposal before the pause, this stays true.
- **New activity.** New activity on the source of a paused ticket retires the proposal or the question that the app kept. The ticket then returns to Todo.
- **No project.** The board always shows items without a project, because agents must read them to sort them. If an agent sorts an item into a project that is off, the app pauses the item there.
- **Repositories.** Repositories on the ignore list are not switches. If there are any, the menu gives their number and a link to the list.

## Ticket log

Each ticket has a **Log**. With it, the user can find the cause of a problem without the files on the disk. The log is a tab in the details of the ticket and in the open task of the Inbox.

The log lists everything that the app recorded for the ticket, with the oldest entry first. Each entry has the time to the second. The entries are:

- changes of stage, the inspection and changes of priority
- each agent run
- commands and their exit codes
- edited files
- calls to the tools of the app
- reviews, with the changes that they requested
- the actions of the user
- handoffs and deliveries.

These rules apply to the entries:

- When an agent run starts, its entry shows the role and the CLI. The entry for its result, failure or stop shows the duration of the run.
- When the CLI fails, the entry keeps the end of the CLI output next to the message of the app. The limit is 4 KiB.
- In that output, the app replaces credentials with "[removed]". This includes the credentials that the app gave to the CLI, and text with the shape of a token. The error message of the ticket stays short.
- If a run stops because the ticket changed, the log shows the run as stopped, with the reason. This is not a problem.
- A long entry shows one line and opens to the full text.
- **Problems** shows only failures, refusals, failed commands and requested changes, with a count.
- **Copy log** copies the full log as text.
- A failed ticket has a **View log** button adjacent to its other actions.
- The log updates while it is open. The entries that the user opened stay open.
- The log is the existing activity history. Thus older tickets also have a log, and paired instances share it. It shows the latest 500 entries.

### Saved instructions

For each agent run on a ticket, the app keeps the exact text that the agent received. The text contains the role instructions, the rules, the ticket, the source messages and the supplied files. When a run continues after a command, the app keeps the last text only, because that text repeats the earlier ones.

- **Show full instructions** on the "started" entry loads the text and shows it. **Copy instructions** copies it. **Copy log** does not include it.
- The instance that ran the agent stores the text in compressed form. The app never syncs the text, because it contains the messages of the user. A different instance tells the user where the text is.
- The app keeps the newest 20 runs for each ticket, for a maximum of 30 days.
- Runs from before this feature have no saved text.

## Several instances

The owner of a ticket inspects it, works on it and reviews it, as the [ownership protocol](instances-and-sync.md#ownership-protocol) tells. A backlog ticket moves with its connection. Thus the instance that reads an account also inspects the tickets of that account. If an instance becomes silent, a different instance takes its tickets over. A ticket in agent review then goes back to Todo.

```mermaid
sequenceDiagram
    participant A as Instance A
    participant B as Instance B
    Note over A: A owns a connection and its backlog tickets
    A->>B: Move the connection and its backlog tickets
    Note over B: B reads the account and inspects its tickets
    Note over B: B starts an agent review, then becomes silent
    A->>A: Take over the ticket
    Note over A: The ticket goes back to Todo on A
```

## Acceptance criteria

The tests are in `tests/test_board.py`, unless an item names a different one.

1. When the app reads an item, it makes one `backlog` ticket before any agent runs. An item that the user wrote makes no ticket.
2. An inspector that finds work promotes the same ticket, with its priority. An inspector that finds no work leaves the ticket `skipped` and `declined`, with the reason. New activity returns the ticket to the backlog.
3. A failed inspection leaves the ticket in the backlog.
4. With one slot, an urgent ticket that is the newest starts before older medium tickets. A ticket that waits for a review starts before all of them.
5. A priority from the user stays after an inspection and after `prioritize_task`. The version does not change when the user sets the priority.
6. A finished proposal is `reviewing` first. A pass puts the same text in Needs you, and the app sends nothing. In live mode, with a rule that permits it, the app sends the proposal only after the pass.
7. Requested changes put the ticket in Todo with the list and the earlier work. The next agent receives both. A later pass clears the list.
8. After three rounds, a proposal waits for the user. The app does not send it, also not in live mode. A result fails with the open points.
9. If the reviewer continues to fail, the user gets a proposal that is marked as not reviewed. The app does not send it automatically.
10. A reply that an agent submits through the app MCP server gets the same review.
11. With agent review off, work goes directly to Needs you or Done.
12. `dispatch_task` promotes backlog tickets and declined tickets one time, and counts them against the limit.
13. A CLI that fails leaves an "Agent failed" entry on the ticket, with the output of the CLI and no credential. `tests/test_worker.py` examines the captured output.
14. A successful call to an app tool leaves an entry. A refused call and a run that a ticket change stopped also leave an entry.
15. The log shows the requested changes in full.
16. The saved instructions are equal to the text that the CLI receives. The app removes the 21st-newest run, and runs older than 30 days. An instance reports the instructions of a different instance as not available there (`tests/test_http.py`).
17. When a project goes off, the app pauses its tickets and starts no agent for them. When it goes on, a proposal, a question, a failure and a ticket in agent review return to their columns. Their text is the same and their version is higher.
18. After a pause, the app refuses an approval of the earlier version. In live mode, it still does not automatically send a proposal that no reviewer examined.
19. While a project is off, a new message can arrive in the thread of a paused ticket, or its source item can change. When the project goes on, the ticket goes to Todo without the earlier proposal.
20. A backlog ticket moves to a different instance only with its connection (`tests/test_sync.py`).
21. A person did a check of the ticket window in a browser with fixture data:
    - A card from each column opens the window, and the address stays on the board.
    - **Esc**, the close button and a click outside return to the board.
    - Previous, next and the keys operate, and a reply draft stays after the window closes.
    - Each project switch, a sub-project and a narrow window operate correctly.
22. A person did a check of the log and the board by hand in a browser with fixture data:
    - The log has the correct order, and **Problems**, **Copy log** and **View log** operate. An entry opens.
    - The columns, the cards, the filters, each drag and a narrow window operate correctly.

## Not implemented

- The user cannot edit the columns.
- The app cannot move tickets to Linear or read them from Linear.
