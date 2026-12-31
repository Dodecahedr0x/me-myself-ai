# Desktop workspace

**Status** — Implemented. This spec is an implementation contract. It covers [US-01 through US-16](../user-stories.md) at the boundary of the dashboard. It also covers US-34 and US-40.

Two specs replace the Home page and the navigation of the first dashboard. They are [inbox, focus card and board](inbox-experience.md) and [a simpler workspace](simpler-workspace.md). The old Home page is now the **Inbox**. The old Tasks page is now **Work → List**.

## Purpose

The user sees all the work of the agents in one workspace. The user can do these things there:

- See what needs a decision, and why each task exists.
- Approve, correct or close a task.
- Read the activity of each connected account.
- Change the connections, projects, rules and settings.

The user can close the dashboard during routine work. A notification tells the user when a task needs them.

```mermaid
flowchart LR
  Page["Dashboard page"] -->|"every 5 seconds: /api/state"| Service["Local service"]
  Page -->|"pages of the log: /api/activity"| Service
  Page -->|"one full task: /api/task"| Service
  Page -->|"each user action: /api/action"| Service
  Service --> Store[("SQLite store")]
  Service -->|"notify lines on standard output"| Host["Desktop app"]
  Host --> Mac["macOS notification"]
  Mac -->|"click"| Page
```

## Appearance

- All pages use neutral white and light grey surfaces, graphite text and green actions. The sidebar is compact.
- Each row shows the task status in words. An amber marker in the margin shows that a row needs a decision.
- The task title and its preview stay together.
- In an activity log, local event times are in one column next to the event descriptions. For earlier days, the log also shows the date.
- At narrow widths, filters and actions can wrap.
- The keyboard focus stays visible on rows, links and controls.

## Activity logs

Each connected account opens its own activity log in time order. A Slack workspace includes its monitored channels. A GitHub account includes its repositories. Each Google address and each enabled desktop chat source has an independent log.

- The app uses stable source IDs. Thus, a new name for an account cannot mix its history with the history of a different account.
- A log includes sync results, observed activity, and the related task or delivery records.
- If the app knows the stored source of an earlier event, it attributes that event to the source.
- When the user opens one log, the full timeline stays available through the connection filter.
- A connection with no recorded activity has its own empty state.
- The user can report missed work from the **Activity** tab.

## Task details and review

Task details show these items:

- The trigger, the available results and the completion evidence.
- The linked activity and the commitments.
- The worktree, if the task has one.

A review shows the full proposed content, the sending account, the destination and the action version. When the user approves, the app submits exactly the version on the screen. If feedback changes a proposal, the new version must have a new review. The user can answer a question locally. A failure shows the recovery options that agree with the recorded delivery state.

```mermaid
stateDiagram-v2
  state "Proposal on the screen, version N" as Shown
  state "Task changed, approval disabled" as Stale
  state "Version N submitted" as Sent
  state "Agent prepares version N+1" as Again
  [*] --> Shown
  Shown --> Sent: User approves version N
  Shown --> Again: User gives feedback
  Shown --> Stale: Task changes
  Stale --> Shown: User opens the latest version
  Again --> Shown: New review
  Sent --> [*]
```

## Connections and other editable records

The user can edit connections, projects, decision rules, delivery settings and Markdown revisions in the workspace. A connection applies to the full workspace. When the user sets up or reconnects an account, the app asks for the provider and the source. The user selects a project on tasks and decision rules, not on connections.

A new connection shows provider sign-in first:

| Provider | Sign-in | Last step before the app saves |
| --- | --- | --- |
| GitHub | The app can use the account of the local GitHub CLI again, or start a browser sign-in. | The user sees the verified account and connects it. |
| Slack | The app accepts a user token. | The user sees the verified account and connects the workspace. |
| Google | The app uses browser consent for the Workspace services. | The user confirms the verified Google account. |

- The user can cancel a sign-in, retry it, or enter the credentials manually.
- The user can edit an existing connection or authenticate it again.
- The GitHub account row expands and shows the sync status of each repository.
- **Browse work** shows pages of open issues, pull requests and review requests. **Review for work** submits a monitored item to discovery.
- The app does not keep passwords or authorization credentials in browser storage.

The page shows activity and source text as text, not as page code. The user can operate each dialog from the keyboard. When the page polls, it keeps open forms and the proposal that the user reviews.

The sidebar has a link to [Settings](#settings). The user can approve or decline a style suggestion that waits. An investigation report has a link to each recovered task that is in the queue.

## Context and schedules

The **Context** page shows three things:

- The last time that Hermes used its context tools.
- Each schedule, with its timing, origin, reason and next run. An active schedule has **Cancel**.
- Each context entry, with its kind, project and review state. An entry has **Retire** or **Restore**.

A label tells the user that the app withholds a stale entry from agents. **Settings → Trust** lists the handoff candidates above the rules. See [context and schedules](context-and-schedules.md).

## Assistant chat

The Overview dashboard does not exist now. Its counts, charts and report do not exist ([a simpler workspace](simpler-workspace.md#four-places)). Its chat is the pinned row of the [inbox](inbox-experience.md#inbox). The interface calls the orchestrator “Your assistant”.

**Header.** The header shows these items:

- The status of the orchestrator: “Idle”, “Answering…”, “Paused” or “Needs attention”.
- The time of its last sweep.
- The **Sweep now** control, and **Pause** or **Resume**.
- A red strip with the error, if the app recorded one.

**Thread.** The thread shows the last 30 messages:

- Messages from the user are on the right.
- Replies and digests show as Markdown with links to their tasks. An action card shows for a linked task that needs the user ([message format and actions](hermes-orchestrator.md#message-format-and-actions)).
- Notices from the app are in amber.
- The thread stays at the newest message, unless the user scrolls up to read.

**Message box.** The service accepts one prompt at a time. While the orchestrator prepares an answer, the page shows a typing indicator and does not let the user send. The quick prompts are “What's on my plate?”, “What's stuck?” and “What did you do this week?”. Each one sends a prepared question.

The user sends the text in the box with the button or **⌘↵**. Text in the box stays when the page refreshes.

**Permission limit.** The orchestrator has no tool that can send. A request for work becomes a dispatched task. In dry mode, each write of that task goes through review.

## Responsiveness with a large activity log

The activity log grows without a limit. A busy workspace records tens of thousands of events each day. After one month, one real workspace had 157,000 events, which is 62 MB as JSON. The browser does all its work on one thread. Thus, the page must never receive or draw the full log.

The code is in `store.py` (`activity_page`, `activity_meta`), `engine/dashboard.py`, `server.py` (`/api/activity`) and `ui/activity.js`.

```mermaid
sequenceDiagram
  participant Page as Dashboard page
  participant Service as Local service
  participant Store as SQLite store
  loop Every 5 seconds
    Page->>Service: /api/state
    Service->>Store: Read 50 newest events and only the new rows
    Service-->>Page: Task previews, 50 events, activity_meta
  end
  Page->>Service: /api/activity with filters
  Service->>Store: Read one page on a read-only connection
  Service-->>Page: 200 newest events
  Page->>Service: /api/activity with before
  Service-->>Page: Next 200 older events
  Page->>Service: /api/task for an open task
  Service-->>Page: Full text of one task
```

### State poll

- `/api/state` carries only the 50 newest events, in `activity`. It never sends the full log.
- `/api/state` also carries `activity_meta`. This contains the latest event time for each task, the project names, and the connections in the log.
- To keep `activity_meta` current, the server reads only the rows added after the last poll.
- The poll omits the task fields that the page never shows. They are the file edits (`changes`), the discarded attempts (`discarded`) and the delivery payload. It keeps the commit from the payload.

### Pages of the Activity view

- `/api/activity` returns a maximum of 200 events by default, with the newest first. It filters by search text, connection, project names and task.
- `before` asks for the events that are older than a given event. **Show older events** adds the next page.
- Search starts only after the user stops for 250 ms.
- While a page loads, the user can use the filters, and the previous list stays on the screen.
- Each poll refreshes the newest page. It does not remove the older pages that the user loaded.

### Task previews

- If a text field has more than 400 characters, the poll sends its first 400 characters. The task lists the cut fields in `truncated`.
- Rows, counts and the task search use the preview. Thus, search finds only text in the first 400 characters of a long field.
- The page reads the full task from `/api/task?id=` before it opens the task in the Inbox or in task details. It does the same for an answer form, a feedback form, a proposal review and a delivery outcome.
- A review never shows or approves a preview.
- The page uses the full copy again until the task changes in the poll.
- While the Inbox loads the full copy, the card tells the user.
- A branch proposal with a cut draft keeps its file count and message in `draft_outline`. Thus, its row still shows “Publish N changed files: …”. The proposal preview waits for the full draft and does not show a cut draft.

### Task timelines

- The **Log** tab of a task reads the 500 newest events of that task from `/api/activity?task=`. If older events exist, the tab shows a note.
- The reason under “Why this surfaced” can come from the first Discovery event of the task. The server returns that event with the page.

### Independent reads

Paged reads use their own read-only SQLite connection. Thus, a slow search never holds the lock that agents and sync must have to write.

## Settings

Settings has these tabs: Connections, Projects, [Trust](simpler-workspace.md#settings--trust), Agents, Instances, General and Setup. This section covers Agents, Instances, General and the delivery mode on Trust. The code is in `ui/settings.js` (`settingsPage`, `settingChanged`).

Each control is on its tab and saves when the user changes it. The user does not open a dialog to get to a setting. The tab is part of the address (`#settings?tab=agents`). Thus, links from Setup, the toolbar and the sidebar footer open the correct tab. An unknown tab opens General. The old `?tab=delivery` opens Trust.

| Tab | Contents |
| --- | --- |
| **Trust** (`#policies`) | Two radio cards, **Dry mode** and **Live mode**. Each card tells what can leave without the user. Below them is the list of what the user trusts. |
| **Agents** | The task agent, agent review and the orchestrator. See the list below. |
| **Instances** | This instance and each paired instance, with Rename, Add checkout, Add instance, Join and Remove. If there is a paired instance, “This instance's share” also shows **Tasks on this instance** and **Agent slots**. |
| **General** | A **Notify me** switch for [notifications](#notifications), folder access, and the ignore list with its counts. The user can also load the sample workspace and do app testing. In the Mac app, a row shows the version and looks for [updates](app-updates.md#the-row-in-settings). |

The **Agents** tab has these parts:

- **Task agent.** A radio list has Claude Code and Codex CLI, each with its state and version. If a CLI needs a sign-in, its row has **Sign in** and tells the user how to sign in with the CLI. The selected one has the mark “Prepares tasks”.
- **Missing CLI.** The user can select a CLI that is not installed. The selection is independent of the delivery mode.
- **Privacy note.** A note tells the user that the CLI can send task context to its AI service.
- **Check again.** One control checks each agent again, for example after the user installs a CLI.
- **Agent review.** A switch turns the [reviewer](ticket-board.md#agent-review) on or off. It is on by default.
- **Orchestrator.** The Hermes row shows its state and a **Uses** list for the subscription. It can show **Sign in**, **Open dashboard** and **Retry install**.

**Tasks on this instance** has three values: “Run here first”, “Overflow only” and “Never run agents”.

### Change of the delivery mode

```mermaid
flowchart TD
  A["User selects a delivery mode"] --> B{"Which mode?"}
  B -->|"Dry mode"| C["App saves immediately"]
  B -->|"Live mode"| D["Radio stays on Dry mode and a dialog opens"]
  D --> E{"User confirms?"}
  E -->|"Turn on live mode"| F["App saves live mode"]
  E -->|"Closes the dialog"| G["Dry mode stays"]
```

When the user selects **Live mode**, the app saves nothing yet. The radio stays on Dry mode, and a dialog explains the result:

- Trusted work goes out without a question to the user. This includes matching proposals that already wait.
- Ready merges and new issues also go out, unless their switch is off.

**Turn on live mode** saves the change. If the user closes the dialog, dry mode stays. **Dry mode** saves immediately, because it only adds approvals.

### Other changes

- Each other change saves immediately. A notice confirms it, for example “Codex CLI now prepares tasks.”.
- When the user changes the task agent or the Hermes subscription, the app checks the agent status again.
- If a save fails, the page shows the error from the server. It puts the control back to the saved value.
- **Agent slots** saves when the field loses focus or when the user pushes Enter. It accepts a whole number from 0 to 64. An empty field means the default.
- Text in the **Agent slots** field stays when the page refreshes every five seconds.
- Below 560 pixels, the tabs get closer together. The actions of each row wrap below its text.

## Notifications

This section covers [US-40](../user-stories.md). The user can close the dashboard and still know when work needs them. The code is in `notifications.py`, the tick in `engine/core.py`, `server.py` and `desktop/main.swift`.

```mermaid
flowchart TD
  A["Tick reads all tasks"] --> H{"Desktop app started the service?"}
  H -->|"No"| X["Record nothing, post nothing"]
  H -->|"Yes"| R{"Usable record exists?"}
  R -->|"No"| S["Record the states, post nothing"]
  R -->|"Yes"| O{"Notify me is on?"}
  O -->|"No"| S
  O -->|"Yes"| C{"State differs from the record, and it has a title?"}
  C -->|"No"| S
  C -->|"Yes"| P{"Sample task?"}
  P -->|"Yes"| S
  P -->|"No"| N{"First seen, and created more than 10 minutes before the last check?"}
  N -->|"Yes"| S
  N -->|"No"| W["Record the state, then post one notification"]
```

### When the app notifies

The desktop app posts one macOS notification when a task enters a state that needs the user. It also posts one when a task from the orchestrator (`origin` is `orchestrator`) becomes done.

| Task state | Title |
| --- | --- |
| `review` | “Needs your approval” |
| `question` | “Needs your answer” |
| `question` on an inaccessible checkout | “Needs folder access” |
| `failed` | “Failed: retry or give instructions” |
| `uncertain` | “Check whether it was delivered” |
| `done`, dispatched by the orchestrator | “Finished” |

The body is the task title, with a maximum of 200 characters. It contains nothing from the proposed content.

These tasks do not notify when they finish: tasks that the user started, tasks that a reactive pass created, and skipped tasks. Tasks of the sample workspace never notify.

### One notification for each change of state

- The service records the last known state of each task in `notifications.json` in the data directory. It notifies only when the state of a task differs from that record.
- A new version in the same state posts nothing. An example is an edited draft that is still in review. A dashboard refresh or a restart also posts nothing.
- If a task leaves a state and later comes back to it, the app notifies again. An example is a draft that the user sends back with instructions and that the agent proposes again.
- The service writes the record before it posts the notification. Thus, a crash can lose one notification but never repeats one.
- If the service cannot write the file, its memory still prevents repeats until the next start.
- The identifier of the system notification is the task ID and version. This is a second protection against repeats.

### First start and synced history

- **First start.** Without a record, for example after an update to this version, the service records the current states and does not notify. Thus, existing work does not fill the screen. A state that a task reached while the app was closed notifies on the next start.
- **`since`.** The record also keeps `since`, the time of the last check of this instance. While the instance operates, it refreshes `since` a minimum of once each minute.
- **Tasks that the instance sees for the first time.** Such a task notifies only if its creation time is after `since`, less 10 minutes for sync delay. The service records older tasks from a pair or a sync without a notification. This includes finished tasks of the orchestrator.
- **Later changes.** After the service records a task, a later change of state notifies as usual.
- **Known limit.** The app does not record the time when a task entered its state. Thus, if an older task already needs the user when it first arrives, there is no notification. The task is still in the Inbox.

### Setting

**Settings → General** has a **Notify me** switch. It is on by default, and the app saves it as `notifications` in the settings. When it is off, the service still records the states but posts nothing. Thus, when the user turns it on again, the app does not repeat the changes from that time.

### Which instance notifies

```mermaid
sequenceDiagram
  participant Service as Local service
  participant Host as Desktop app
  participant Mac as macOS
  participant Page as Dashboard page
  Host->>Service: Start with the host process ID
  Service-->>Host: Launch link on standard output
  Service-->>Host: notify line with JSON
  Host->>Mac: Ask for permission, first time only
  Host->>Mac: Post through UserNotifications
  Mac->>Host: User clicks the notification
  Host->>Page: Open this task
```

- Only a service that the desktop app started can notify. The host passes its process ID.
- After the launch link, the service writes each notification to its standard output as a `notify {json}` line. The host reads these lines and posts them with the UserNotifications framework.
- A headless VPS writes nothing.
- The Mac notifies for tasks on each paired instance, because the instances sync their tasks.
- Each Mac keeps its own record. The instances do not sync the record.

### Permission

The first notification asks macOS for permission. If the user declines, macOS shows nothing and the app continues to operate. While the dashboard window has the focus, the host asks macOS to show nothing, because the task is already on the screen.

### Click on a notification

When the user clicks a notification, the dashboard comes to the front and opens the task. If the task needs the user, it opens in the Inbox. If not, it opens in its detail dialog.

If the dashboard does not have the task yet, the task opens after the next refresh. If the user quit the app, macOS starts it again. The task opens when the dashboard is ready.

## Inbox view

The Inbox is the first view. It has the sidebar, the list of rows that need the user, and the open card. For a task with a worktree, it also shows the code changes beside the card. The [inbox, focus card and board spec](inbox-experience.md) defines the rows, options, keys, priority, Later, undo, the board and notifications.

- **Sidebar.** It shows the brand with the [version of the app](app-updates.md#where-the-version-shows), then the [four places](simpler-workspace.md#four-places). Inbox has a badge with the number of rows that need the user. The footer names the task agent and the delivery mode, and has a link to Settings → Trust.
- **Header.** It shows “Inbox”, the number of tasks that need the user, and the number that the user put off. It has **New task**, **Board** and a menu. The menu has the command palette, the ignore list and “All tasks”.
- **Project filter.** **Project** limits the list to one project and its child projects. The browser remembers the choice. If the project does not exist now, the filter goes back to “All projects”.
- **Rows.** They follow the inbox spec, below the pinned Hermes chat. A click on a row opens its card. A click on the Hermes row opens the chat in the position of the card.

**Instruct box.** The box “Reply to the agent…” is at the bottom of the card:

- It sends feedback. If the task waits for an answer, it sends the answer for the version on the screen.
- A reply to a finished task sends the task back to its agent.
- **⌘↵** sends the text.
- Text in the box stays when the page refreshes every five seconds, and when the user goes to a different task.
- If the task cannot take instructions, the box is disabled and shows the reason. Examples are a closed task and an uncertain delivery.

**Narrow windows.**

| Window width | Change |
| --- | --- |
| Below 1400 pixels | The code changes move into a tab on the card. |
| Below 1100 pixels | The card replaces the list and has a **Back to inbox** button. |
| Below 720 pixels | The sidebar becomes a menu. |

## Queue rows and scope

This section applies to **Work → List**, and to the Inbox where the text names it.

- **Labels.** Each List row shows the project, the repository if the app knows it, and the source. Thus, the user can see the difference between two tasks with the same title. The labels wrap in a narrow window and also show in task details.
- **Origin.** A GitHub event identifies its owner and repository. A Slack event identifies its channel, if the app recorded it. An email event identifies the mailbox account that received it. The labels come from the activity that caused the task, even if a later action uses a different account.
- **Local tasks.** A local task shows its project and “Local”. The row shows a repository only if the task itself has one.
- **Icons.** Known sources such as GitHub, Slack and email have icons, each with an accessible name and a hover label. An unknown source shows its text. Each connection control gives the provider name to assistive technology, even when only an icon shows it.
- **Search.** Queue search finds the text of the labels, which includes the name of the owner instance.
- **Instance.** With a minimum of one paired instance, each task row and the open task name the owner instance. Examples are “On vps-8b778b72” and “On dodesbook1 (here)”. This label is plain text, not a link.
- **Instance filter.** List shows the tasks of each paired instance. A filter has “All instances” and then each instance. Without a paired instance, there is no label and no filter.

### Questions and answers

- A question shows one short prompt and a maximum of three short answer buttons. In the List, the buttons are on the row. In the Inbox, the answers are numbered options on the open card.
- The open task shows the context and the meaning of each answer. The user can select an answer in the List or on the task, or write a different one.
- A question that asks for a new fact can have no suggested answers.
- A click records an answer only for the version on the screen. An old choice fails and does not answer a newer question.
- The user can still answer an existing long question while the app prepares its short form.

### Row shortcuts

The List shows shortcut buttons beside each task. The keys operate only while the focus is on that task.

| Key | Action |
| --- | --- |
| **A** | Answer the question, or give folder access |
| **R** | Retry preparation |
| **F** | Give feedback |
| **C** | Open the confirmation that closes the task |
| **V** | Review a proposal |
| **O** | Record a delivery outcome |
| **P** | Move the task to Todo |
| **I** | Open the scope details |

Only the applicable actions show. Each button shows its key on hover and operates with touch. **V** opens the exact version for a separate confirmation. The Inbox has its own keys, which the [inbox spec](inbox-experience.md) defines.

### Ignore list and scope details

- In **Settings → General**, the user edits the ignore list. It has named projects, GitHub repositories (`owner/repo`) and paths of local checkouts. The user can always see and edit the existing entries. A paused task shows its status.
- The [Active projects](ticket-board.md#active-projects) menu of the board edits the same projects.
- The Projects tab shows **Ignore project** beside each named project. The user can remove an explicit exclusion there. If a parent excludes a child project, the child names the parent.
- In the List, the Inbox and the suggestions, a click on a project or repository name opens its details. The details have the applicable ignore or unignore control. A click on the task title opens the task.
- The keyboard can get to each name separately, on narrow and wide screens.
- The details of a GitHub repository have a link to GitHub. A local repository shows its checkout path.
- Task actions and the GitHub repository list also have the applicable exclusion controls.
- Before a change, the app shows the exact project or repository. It also shows the effect on existing and future work.
- A change to one exclusion keeps all the other entries.

### Close a task

**Close task** closes an open task locally and keeps its evidence. A closed task leaves the Inbox and stays available in the “Closed” filter. Old dismissed tasks also stay available. If a delivery is uncertain, the user must record its outcome before they can close the task.

### Folder access

**Settings → General → Folder access** is available even when the queue is empty. If a question comes from an inaccessible checkout, “Allow folder access” on the task opens the same controls. The user can do these things:

- Select the registered folder again in a native picker.
- Open the macOS Files & Folders settings after a denial.
- Check the access after a permission change.

The page shows the path of the checkout. The service makes sure that Git can read it before the page reports success. A successful check wakes the scheduler for the eligible tasks. If the user cancels, selects a different folder, or the check fails, the app keeps the project registrations and the decisions that wait.

### Project groups and repositories

- Filters for a named group include its child projects. The Global filter shows general work. “All projects” shows the full workspace.
- The project editor lists the repositories with a direct link to the project. The user can select a parent for a named project.
- **Add repository** adds a row. In each row, **Choose folder…** opens the macOS directory picker, and the selected path shows in the form.
- The app validates the path when the user saves. The user can replace or clear a selection.
- If the user cancels the picker, the form does not change and keeps its current folder.
- The local browser interface also opens a native picker on the Mac that runs the service.

### Preview of a branch proposal

The review of a fix shows the title, the branches and the exact description of its pull request. It then lists the repository, the branch and the base commit. It also lists the linked issue, the commit message and the changed files. It tells the user that the write waits for approval because it goes to GitHub.

Each file has its own section:

- The section header shows the path, if the file is new or modified, and the counts of added and removed lines. For mode 100755 it also shows “executable”.
- The section has a unified diff against the base revision in the proposal. It shows the removed and added lines with three lines of context. A new file shows only additions.
- If the diff has a maximum of 80 lines, the section starts open. If not, it starts collapsed.
- If the diff has more than 400 lines, the app shortens it, and the section tells the user.
- Below the diff, a collapsed “Full proposed content” section shows the exact replacement and its Git mode. Thus, the exact content stays on the screen.

An older proposal without a diff shows only the full content. The approval applies only to the version on the screen. If the task changes while the preview is open, the page disables the approve button and the server refuses the old version.

A proposal for only a pull request shows its title, branches and exact description. In the task list, the preview shows the file count and the commit message, not raw JSON.

### Task text

Task context shows Markdown headings, lists, emphasis, links, tables and code blocks without a network connection. Raw HTML does nothing, and images make no network requests. The preview of an external write keeps its exact content.

## Behavior that the app does not have now

Earlier versions of this spec described these items. The later specs removed them:

- The Home page and its Connections section, which had exactly one action in each state.
- The cards and chips that counted the tasks by group.
- **Auto-group**. It put two failed tasks with the same error into one group. It also put a decision and a blocked task on one repository into one “2 tasks in <repository>” group.

## Acceptance criteria

These tests cover the rules of the service. The fixture suite does not test the page itself, thus a person must check the other results in the app or in a browser.

| Test file | Subject |
| --- | --- |
| `tests/test_activity_log.py` | Pages and summary of the log |
| `tests/test_http.py` | Limits of `/api/activity`, `/api/task`, and folder selection |
| `tests/test_engine.py` | Task previews, separate account histories, task origin, answers for one version, and provider selection |
| `tests/test_notifications.py` | Notifications |
| `tests/test_task_controls.py` | Ignore list, close, uncertain delivery and folder checks |
| `tests/test_context.py` | Context, schedules and handoff candidates |
| `tests/test_github_account.py`, `tests/test_github_signin.py` | GitHub account, repositories and sign-in |
| `tests/test_account_oauth.py`, `tests/test_signin.py` | Google and Slack sign-in |
| `tests/test_sync.py` | Paired instances |

### Activity log criteria

1. With a log of 150,000 events, `/api/state` stays below 1 MB and answers in much less than one second. A change to Activity or Inbox draws a maximum of 200 events. No fixture test measures this.
2. The Activity filters return the same events as a filter on the full log. This includes the child projects of a group, events attributed to a connection through their task, and Unicode text in search.
3. **Show older events** goes through the full log without repeats or gaps. The control goes away after the oldest event.
4. A task with more than 500 events shows its newest 500 events and tells the user that older events exist.
5. With 900 tasks that have several megabytes of text, the tasks in `/api/state` stay below 3 MB. No fixture test measures this.
6. A task with a long body, result or draft opens with all its text. Its review shows and approves the full draft at the version on the screen.
7. The warning about an old proposal shows only when the task changes. It does not show because the open copy is the full one.

### Settings criteria

8. When the user opens Settings from the sidebar, Connections is selected. Each tab opens its contents, and a reload keeps the tab.
9. If the user selects Live mode and closes the dialog, dry mode is still saved and selected. If the user selects it again and confirms, the sidebar footer shows “Live mode”. Dry mode then saves without a dialog.
10. On Agents, if the user selects the other CLI, the “Prepares tasks” mark moves. The sidebar footer names that CLI, and a reload keeps it. A reload also keeps a changed Hermes subscription.
11. With one CLI installed, Settings → Agents shows the difference between the installed CLI and the missing one. The user can select either one, and a reload keeps the selection. The delivery mode keeps its saved value.
12. After the user installs a CLI and checks again, its status changes. If the check fails, the page still has a control that checks again.
13. With a paired instance, a reload keeps the changes to **Tasks on this instance** and **Agent slots**. The app refuses an invalid slot count with a message.
14. In Setup, **Change agent** opens Agents, and **Change** in the delivery step opens Trust.
15. At a width of 390 pixels, the user can read each tab and get to each control.
16. If the user turns **Notify me** off on General and reloads, it stays off.

### Notification criteria

17. A task that goes from working to review causes exactly one notification, “Needs your approval”, with the task title. More refreshes, an edited draft and a restart cause none.
18. Each state in the table causes its title. A done task from the orchestrator shows “Finished”. A done task that the user created and a skipped dispatched task cause none.
19. If the user sends a draft back with instructions and the agent proposes it again, the app notifies a second time.
20. The first start with no record posts nothing for tasks that already wait. A task that fails while the app is closed notifies on the next start.
21. If a new paired instance brings 40 older tasks, the app posts nothing. Some of these tasks wait, and the orchestrator finished others.
22. A task that the peer created seconds before the sync does notify. A later change of state on one of the older tasks also notifies.
23. With **Notify me** off, the app posts nothing. When the user turns it on again, the app posts nothing for the changes from that time.
24. A service without the desktop host, such as on a VPS, tracks and writes nothing.
25. A click on a notification opens that task in the dashboard, also after the user closed the window.

`tests/test_notifications.py` tests the service rules. Nobody has yet made sure of these results on a screen:

- macOS shows the permission prompt and the banner for the build with an ad-hoc signature.
- A click opens the task.
- After the user quits the app, a click starts it again.

### Queue and task criteria

26. A question shows its short prompt and answers, and the open task explains each answer. A click answers only the version on the screen, and an old choice fails.
27. The user can still answer an existing long question while the app prepares its short form.
28. Known sources show icons with accessible names and hover labels. The user can see and search the names of projects, repositories, workspaces and accounts. Unknown sources show their text.
29. Two tasks with the same title show different project, repository or source labels directly in their rows. Search finds these labels.
30. Pair two engines and create a task on each. Both dashboards list both tasks with the name of the owner. The instance filter shows only the tasks of one instance. **Run on…** still offers this instance only for a task that a different instance owns.
31. A branch review shows each item in [preview of a branch proposal](#preview-of-a-branch-proposal), with sections open or collapsed as given there. If the task changes, the approve button is disabled and the server refuses the old version.
32. Task Markdown shows without a network connection. Raw HTML does nothing, images make no requests, and previews of external writes keep their exact content.
33. The user can add, see and remove an exclusion from each location in [ignore list and scope details](#ignore-list-and-scope-details). All other entries stay.
34. **Close task** moves an open task to the “Closed” filter and keeps its evidence. The app refuses to close a task with an uncertain delivery.
35. A filter for a named group includes its child projects. The Global filter shows only general work.
36. In the project editor, a cancelled picker does not change the form. The app validates each path when the user saves.
37. A task that waits for an answer has **Retry preparation**. Thus, the user can check the current project settings again and does not enter the checkout path as an answer.
38. **Folder access** operates with an empty queue. A successful check wakes the eligible tasks. A cancelled, incorrect or failed check keeps the registrations and decisions.
39. When the user selects a row, the page opens its project, status, source and recorded work. Filters and search change the queue on the screen. Reported failures stay visible.
40. Task details open on the **Actions** tab. The available controls are above the question, the proposed change or the result.
41. “Why it surfaced & context” shows the reason, the task Markdown, the source and the evidence. **Log** shows the [ticket log](ticket-board.md#ticket-log), the feedback and the delivery receipts.
42. The keyboard can move between the task tabs. A change of tab keeps the reviewed version and a warning about an old proposal.
43. The List shows the applicable shortcut buttons beside each task. A row key operates only while the focus is on that task.

### Inbox and sample workspace criteria

44. After the user loads the sample workspace and opens the Inbox, the header count agrees with the fixture tasks that need the user. The open card of a question shows its answers.
45. A number key on the selected question answers it for the version on the screen.
46. A project in **Project** leaves only the rows and the count of that project. The choice stays after a reload.
47. Text in the instruct box stays after a refresh.
48. The card sends only after an approval or a confirmed [grant of trust](simpler-workspace.md#granting-it-on-a-card). Each applies to the version on the screen.
49. With an empty workspace, the empty sections show their empty states. With tasks, recent events and connected accounts, the counts agree with the queue. The links to tasks and activity open the correct views.

### Review, forms and connections criteria

50. For a review, the version, account, target and exact content on the screen are the same as in the submitted approval. An old or failed approval shows the server error. A delivery with an uncertain outcome does not offer to send again.
51. If a different task changes while a form is open, the text and the keyboard focus stay. If a form fails, it shows the error in the form and keeps the text of the user.
52. The user can configure a connection through the provider schema, save a project rule, review a skill, and submit a missed-work report. A new state request shows each successful action.
53. With fixture accounts, the user connects GitHub without the selection of a repository. The user connects Slack without a channel picker, and confirms a Google account with its granted services.
54. Browser links, device codes, one-time app registration, cancel, retry and a new sign-in operate for the providers. Manual setup is available for all three.
55. “Connect Google” opens browser consent. After one Google account is connected, “Add Google account” opens a new account chooser. When the user reconnects one row, the app makes sure that the identity is the original one. Manual registration stays available.
56. In a narrow window, all main views and actions stay available. A keyboard user can open and close a form, move between views, and go back to the control that opened the form.
57. If the user declines a style suggestion, its state changes. In a completed report, a link to a recovered task opens the details of that task.
