# Desktop workspace

**Status** — Implementation contract. Covers [US-01 through US-16](../user-stories.md) at the dashboard boundary. The [inbox, focus card and board](inbox-experience.md) and [a simpler workspace](simpler-workspace.md) replace its Home page and navigation. Where this spec says Home, read Inbox. Where it says Tasks, read Work → List.

Use neutral white and light grey surfaces, graphite text and green actions throughout the workspace, with a compact sidebar. Task status is written out, with an amber margin marker on rows that need a decision. Keep the task title and preview together. In activity logs, align local event times in a column next to the event description and show the date for earlier days. At narrow widths, filters and actions can wrap. Keyboard focus stays visible on rows, links and controls.

Each connected account opens its own chronological activity log. Slack workspaces include their monitored channels and GitHub accounts include their repositories. Each Google address and enabled desktop chat source has an independent log. Use stable source IDs so renaming an account cannot mix its history with another account. Include sync outcomes, observed activity and related task or delivery records. Previously recorded events can be attributed when their stored source is known. Opening a log preserves access to the full timeline via its connection filter. A connection with no recorded activity has a distinct empty state.

Task details show the trigger, available results, completion evidence, linked activity, commitments, and worktree when present. A review presents the full proposed content, sending account, destination, and action version. Approving submits exactly the version on screen. Changing a proposal through feedback requires another review. A question can be answered locally. Failures expose recovery options consistent with the recorded delivery state.

Connections, projects, decision rules, delivery settings and Markdown revisions are editable from the workspace. Connections are workspace-wide. Setup and reconnection ask for the provider and source. Project selection appears on tasks and decision rules. New connections offer provider sign-in first. GitHub can reuse the local GitHub CLI account or start a browser login. Slack accepts a user token. Google uses browser consent for Workspace services. Before saving, the user sees the verified account and connects their GitHub account, connects the Slack workspace, or confirms their Google account. Users can cancel, retry or enter credentials manually. Existing connections can be edited or reauthenticated. GitHub’s account row expands to show repository sync status. Browse work pages through open issues, pull requests and review requests. Review for work submits a monitored item to discovery. Passwords and authorization credentials stay out of browser storage. A missed-work report is accessible from activity. Activity and source text render as text. Dialogs are keyboard accessible and polling preserves open forms and the proposal the user is reviewing.

The sidebar links to [Settings](#settings), which lets the user select Claude Code or Codex CLI independently of delivery mode. Both choices are available even if their executable is missing. Settings shows each CLI's status, explains how to sign in using the CLI, and explains that the CLI may send supplied task context to its configured AI service. The user can recheck installation after installing a CLI. A pending style suggestion can be approved or declined. An investigation report links to each recovered task available in the queue.

**Context** shows when Hermes last used its context tools, every schedule with its timing, origin, reason and next run (with **Cancel**), and every context entry with its kind, project and review state (with **Retire** or **Restore**). Stale entries are labeled as withheld from agents. **Settings → Trust** lists handoff candidates above the rules. [Context and schedules](context-and-schedules.md)

## Assistant chat

The Overview dashboard is gone, with its counts, charts and report ([a simpler workspace](simpler-workspace.md#four-places)). Its chat is the pinned row of the [inbox](inbox-experience.md#inbox).

- The header shows the assistant's status (Idle, Answering…, Paused or Needs attention), when it last swept, **Sweep now** and **Pause**/**Resume**. A recorded error shows in a red strip.
- The thread shows the last 30 messages: yours on the right, replies and digests rendered as Markdown with their task links and an action card per linked task ([message format and actions](hermes-orchestrator.md#message-format-and-actions)), and the app's own notices in amber. It stays scrolled to the newest message unless you scrolled up to read.
- While it is answering, a typing indicator shows and sending is disabled, because the service accepts one prompt at a time. Quick prompts ("What's on my plate?", "What's stuck?", "What did you do this week?") send a ready-made question. The box sends with the button or **⌘↵**, and typed text survives the refresh.
- The assistant has no tool to send anything. A request for work becomes a dispatched task, and its writes go through review in dry mode.

## Responsiveness with a large activity log

The activity log grows without limit. A busy workspace records tens of thousands of events a day, and one real workspace held 157,000 events (62 MB as JSON) after a month. The browser runs every render on one thread, so the page must never receive or draw the whole log. Implemented in `store.py` (`activity_page`, `activity_meta`), `engine.py`, `server.py` (`/api/activity`) and `ui/app.js`.

- **The state poll stays small.** `/api/state` carries only the 50 newest events (`activity`), plus `activity_meta`: the latest event time per task, the project names and the connections that appear in the log. The server keeps `activity_meta` up to date by reading only rows added since the last poll. The poll never sends the full log. Tasks in the poll leave out the fields the page never shows: the file edits (`changes`), discarded attempts (`discarded`) and the delivery payload apart from its commit.
- **The Activity view reads pages from the server.** `/api/activity` returns up to 200 events, newest first, filtered by search text, connection, project names and task. `before` asks for the events older than a given event. **Show older events** appends the next page. Search waits until typing pauses. While a page loads, the filters stay usable and the previous list stays on screen. Polling refreshes the newest page without dropping older pages the user has already loaded.
- **Tasks in the poll carry previews.** Every text field longer than 400 characters is cut to its first 400 characters, and the task lists the cut fields in `truncated`. Rows, counts, grouping and Tasks search use the preview, so search matches only the first 400 characters of long text. Opening a task in the Inbox, its details, an answer or feedback form, a proposal review or a delivery outcome reads it in full from `/api/task?id=` first. A review never shows or approves a preview. The full copy is reused until the task changes in the poll. While the Inbox loads it, the detail pane says so. A branch proposal whose draft was cut keeps its file count and message in `draft_outline`, so its row still reads "Publish N changed files: …", and a proposal preview waits for the full draft instead of showing a cut one.
- **Task timelines load per task.** A task's Activity tab reads that task's 200 newest events from `/api/activity?task=`, and shows a note when older events exist. **Why it surfaced** uses the task's first Discovery event, which the server returns with the page.
- **Reads leave the writers alone.** Paged reads use their own read-only SQLite connection, so a slow search never holds the lock that agents and sync need to write.

### Acceptance criteria

- With a log of 150,000 events, `/api/state` stays under 1 MB and answers in well under a second, and switching to Activity or Inbox draws at most 200 events.
- The Activity filters return the same events as filtering the full log, including child projects of a group, events attributed to a connection through their task, and Unicode text in search.
- **Show older events** pages through the whole log without repeats or gaps, and disappears after the oldest event.
- A task with more than 200 events shows its newest 200 events and says that older events exist.
- With 900 tasks whose text runs to several megabytes, the tasks in `/api/state` stay under 3 MB. Opening a task with a long body, result or draft shows all of it, and its review shows and approves the full draft at the version on screen. A stale-proposal warning appears only when the task changes, not because the open copy is the full one.

## Settings

Settings holds Connections, Projects, [Trust](simpler-workspace.md#settings--trust), Agents, Instances, General and Setup as tabs. This section covers Agents, Instances, General and the delivery choice on Trust. Each control sits on its tab and saves when it changes, so no dialog stands between the user and a setting. The tab is part of the address (`#settings?tab=agents`), so links from Setup, the toolbar and the sidebar footer open the right one. An unknown tab opens General, and the old `?tab=delivery` opens Trust. Implemented in `ui/app.js` (`settingsPage`, `settingChanged`).

| Tab | Contents |
|---|---|
| **Trust** (`#policies`) | Dry mode and Live mode as two radio cards, each saying what it lets leave without you, then what is trusted. |
| **Agents** | *Task agent*: Claude Code and Codex CLI as a radio list with their state, version and **Sign in** when needed. The chosen one is marked *Prepares tasks*. A note says the CLI may send task context to its AI service. One **Check again** rechecks every agent. **Agent review** turns the [reviewer](ticket-board.md#agent-review) on or off; it is on by default. *Orchestrator*: the Hermes row with its state, a **Uses** subscription picker, **Sign in**, **Open dashboard** and **Retry install**. |
| **Instances** | This instance and every paired one, with Rename, Add checkout, Add instance, Join and Remove. With a paired instance, *This instance's share* adds **Tasks on this instance** (Run here first, Overflow only, Never run agents) and **Agent slots**. |
| **General** | A **Notify me** switch for [notifications](#notifications), folder access, the ignore list with its counts, loading the sample workspace, and app testing. |

- Choosing **Live mode** saves nothing yet. The radio stays on Dry mode and a dialog explains that trusted work goes out without asking, including matching proposals already waiting, and that ready merges and new issues do too unless their switch is off. **Turn on live mode** saves it. Closing the dialog keeps dry mode. Choosing **Dry mode** saves at once, because it only adds approvals.
- Every other change saves immediately and confirms in a notice, such as "Codex CLI now prepares tasks.". Changing the task agent or the Hermes subscription rechecks agent status.
- A failed save shows the server's error and puts the control back to the saved value.
- Agent slots save when the field loses focus or on Enter. It accepts a whole number from 0 to 64, or empty for the default. Typing in it survives the five-second refresh.
- Under 560 pixels the tabs tighten and each row's actions wrap under its text.

### Acceptance criteria

- Open Settings from the sidebar. Connections is selected. Each tab opens its contents, and reloading keeps the tab.
- Choose Live mode, then close the dialog: dry mode is still saved and selected. Choose it again and confirm: the sidebar footer says Live mode. Choose Dry mode: it saves without a dialog.
- On Agents, choose the other CLI. The *Prepares tasks* mark moves, the sidebar footer names it, and a reload keeps it. Change the Hermes subscription and reload: it is kept.
- With a paired instance, change Tasks on this instance and Agent slots, then reload: both are kept. An invalid slot count is refused with a message.
- Setup's **Change agent** opens Agents and its delivery **Change** opens Trust.
- At 390 pixels wide every tab is readable and every control is reachable.
- On General, turn **Notify me** off and reload: it stays off.

## Notifications

Covers [US-40](../user-stories.md). The user can leave the dashboard closed and still hear when work needs them. Implemented in `notifications.py`, the tick in `engine.py`, `server.py` and `desktop/main.swift`.

- **When.** The desktop app posts one macOS notification when a task enters a state that needs the user, and when a task the orchestrator dispatched (`origin` is `orchestrator`) becomes done. The states and what the notification says:

  | Task state | Title |
  |---|---|
  | `review` | Needs your approval |
  | `question` | Needs your answer |
  | `question` on an inaccessible checkout | Needs folder access |
  | `failed` | Failed: retry or give instructions |
  | `uncertain` | Check whether it was delivered |
  | `done`, dispatched by the orchestrator | Finished |

  The body is the task title, at most 200 characters, and nothing from the proposed content. Tasks the user started, tasks a reactive pass created, and skipped tasks do not notify when they finish. Sample workspace tasks never notify.
- **Once per state change.** The service records the state each task was last seen in, in `notifications.json` in the data directory. It notifies only when a task's state differs from that record. A new version in the same state, such as an edited draft still in review, a dashboard refresh or a restart, posts nothing. A task that leaves a state and later returns to it, such as a draft sent back with instructions and proposed again, notifies again. The record is written before the notification is posted, so a crash can lose one notification but never repeats one. If the file cannot be written, memory still prevents repeats until the next start. The system notification's identifier is the task id and version, as a second guard.
- **First start.** With no record yet, for example after updating to this version, the current states are recorded without notifying, so existing work does not flood the screen. States reached while the app was closed notify on the next start.
- **Synced history.** The record also keeps `since`, the time this instance last checked, refreshed at least once a minute while it runs. A task seen for the first time notifies only if it was created after `since`, less 10 minutes for sync delay. Older tasks that first arrive by pairing or sync, including finished orchestrator tasks, are recorded silently. Once recorded, a later state change notifies as usual. A task's state-entry time is not tracked, so an older task that first arrives already needing the user stays silent; it is still in the Inbox.
- **Setting.** Settings → Workspace has a **Notify me** switch, on by default, saved as `notifications` in settings. When it is off, states are still recorded but nothing is posted, so turning it back on does not replay what happened meanwhile.
- **Which instance.** Only a service started by the desktop app notifies. The host passes its process id, and the service then writes each notification to its standard output as a `notify {json}` line after the launch link. The host reads these lines and posts them with the UserNotifications framework. A headless VPS writes nothing. The Mac notifies for tasks on any paired instance, because tasks sync. Each Mac keeps its own record, which is not synced.
- **Permission.** The first notification asks macOS for permission. If the user declines, nothing is shown; the app keeps working. The notification is not shown while the dashboard window is focused, since the task is already on screen. It still goes to Notification Center.
- **Clicking.** Clicking a notification brings the dashboard forward and opens the task: in the Inbox when it needs the user, otherwise in its detail dialog. If the task has not reached the dashboard yet, it opens after the next refresh. If the app was quit, macOS relaunches it and the task opens once the dashboard has loaded.

### Acceptance criteria

- A task that moves from working to review produces exactly one notification titled "Needs your approval" with the task title. Further refreshes, an edited draft and a restart produce none.
- Each state in the table produces its title. A done task dispatched by the orchestrator says "Finished". A done task the user created and a skipped dispatched task produce none.
- A draft sent back with instructions and proposed again notifies a second time.
- The first start with no record posts nothing for tasks already waiting. A task that fails while the app is closed notifies on the next start.
- Pairing an instance that brings 40 older tasks, some waiting and some finished by the orchestrator, posts nothing. A task created on the peer seconds before it synced does notify, and so does a later state change on one of the older tasks.
- With **Notify me** off, nothing is posted. Turning it on again posts nothing for changes made while it was off.
- A service without the desktop host, such as on a VPS, tracks and writes nothing.
- Clicking a notification opens that task in the dashboard, including after the window was closed.

Verified by `tests/test_notifications.py`. Not yet verified on screen: that macOS shows the permission prompt and the banner for the ad-hoc signed build, that clicking opens the task, and the relaunch-on-click path after quitting.

## Inbox view

The Inbox is the landing view. It has the sidebar, the list of rows that need the user and the open card, plus the code changes beside the card for a task with a worktree. The [inbox, focus card and board spec](inbox-experience.md) defines rows, options, keys, priority, Later, undo, the board and notifications.

- **Sidebar.** Brand, then the [four places](simpler-workspace.md#four-places). Inbox carries a badge with the number of rows that need the user. The footer names the agent provider and the delivery mode and links to Settings → Trust.
- **Header.** "Inbox", how many tasks need the user and how many are put off, **New task**, **Board**, and a menu with the command palette, the ignore list and All tasks. **Project** narrows the list to one project, including its child projects. The choice is remembered in the browser. A project that no longer exists falls back to All projects.
- **Rows** follow the inbox spec, below the pinned Hermes chat. Clicking a row opens its card, and clicking the Hermes row opens the chat in the card's place.
- **Instruct box.** At the foot of the card, "Reply to the agent…" sends feedback, or the answer when the task is waiting for one, against the version on screen. A reply to a finished task sends it back to its agent. **⌘↵** sends. Typed text survives the five-second refresh and switching between tasks. The box is disabled with a reason when the task cannot take instructions, such as a closed task or an uncertain delivery.
- **Narrow windows.** Under 1400 pixels the changes move into a tab on the card. Under 1100 pixels the card replaces the list, with a **Back to inbox** button. Under 720 pixels the sidebar becomes the existing menu.

## Acceptance criteria

- A question in Home or Tasks shows one short prompt and up to three short answer buttons. Opening the task shows the context and what each answer means. A user can select an answer from either view or enter their own. Questions requesting a new fact may have no suggested answers. Clicking a choice records an answer only for the version shown. A stale choice fails without answering a newer question. Existing long questions remain answerable while the app prepares a compact presentation.

- Home, Tasks and supporting activity use recognizable icons for known sources such as GitHub, Slack and email. Icons have accessible names and hover labels. Task rows keep project, repository, workspace and account names visible and searchable. Unknown sources display their text. Connection controls name the provider for assistive technology even when its icon supplies the visual label.

- A branch publish review lists the repository, branch, base commit, linked issue, commit message and changed files, and says the write waits for approval because it goes to GitHub. Each file has its own section headed by its path, whether it is new or modified, its added and removed line counts, and **executable** for mode 100755. Inside is a unified diff against the base revision recorded in the proposal: removed and added lines with three lines of context, with a new file shown as all additions. A file's section starts open when its diff has at most 80 lines and collapsed otherwise. A diff longer than 400 lines is shortened, and the section says so. Below the diff, a collapsed **Full proposed content** section shows the exact replacement and its Git mode, so the exact content remains on screen. Older proposals without a diff show only the full content. Approval stays bound to the displayed version: if the task changes while the preview is open, the approve button is disabled and the server rejects the old version. A pull request review shows its title, branches and exact description. The task list preview names the file count and commit message instead of raw JSON.
- Task context renders Markdown headings, lists, emphasis, links, tables and fenced code offline. Raw HTML is inert, images make no network requests, and outbound approval previews retain their exact content.
- In Settings the user can edit the ignore list of named projects, GitHub repositories (owner/repo), and local checkout paths. Existing scopes remain visible for editing. A paused task shows its status. The board's [Active projects](ticket-board.md#active-projects) menu edits the same projects.
- Home and Projects show **Ignore project** beside each named project. An explicit exclusion can be removed there. A child covered by a parent identifies the parent. In both task queues and suggestions, clicking a project or repository name opens its own details with the applicable ignore or unignore control. The task title opens the task independently. The names are individually keyboard accessible on narrow and wide screens. The queue’s **I** shortcut opens scope details. GitHub repository details include a link to GitHub, and local repositories show their checkout path. Task actions and the GitHub repository list also offer applicable exclusion controls. Before applying a change, show the exact project or repository and the effect on existing and future work. Changing one exclusion preserves all other entries.
- **Close task** in task details retires an open task locally and preserves its evidence. Closed tasks are available in the Closed filter and leave the Home queue. Legacy dismissed tasks remain accessible. An uncertain delivery must be reconciled before closure.

- On Home and Tasks, two tasks with the same title can be distinguished by their labeled project, repository when known, and source directly in the row. These labels wrap in a narrow window and appear in task details. A GitHub event identifies its owner/repository, a Slack event its channel when recorded, and an email event its originating mailbox account. Source information comes from the triggering activity even if a later action uses another account. A local task shows its project and Local. Only show a repository associated with the task itself. Queue search matches the displayed context.

- **Instance on every row.** With at least one paired instance, every task row in Inbox and Tasks and the open task name the instance that owns it, such as "On vps-8b778b72" or "On dodesbook1 (here)". The label is plain text, not a scope link. Tasks lists the tasks of every paired instance, and an instance filter (All instances, then each instance) narrows it to one. Search matches the instance name. Without a paired instance, no label or filter appears. Verify: pair two engines, create a task on each, and check that both dashboards list both tasks with the owner's name, that the filter shows only one instance's tasks, and that **Run on…** still offers this instance only for a task another instance owns.

- Task and activity filters for a named group include its child projects. The Global filter shows general work and All projects shows the complete workspace. The project editor lists its directly linked repositories and lets the user choose a parent for a named project. **Add repository** adds another row. For each row, **Choose folder…** opens the macOS directory picker. The chosen repository path appears in the form and is validated when the user saves. Users can replace or clear an existing selection. Cancelling preserves the form, including its current folder. The local browser interface also opens a native picker on the Mac running the service.
- Connect Google opens browser consent. After one Google account is connected, Add Google account opens a fresh account chooser. Reconnecting a particular row verifies its original identity. Manual registration remains available.

- Load the sample workspace and open Inbox. The cards and chips count the fixture tasks by the groups above. A question row shows its answer buttons and row shortcuts. Pressing a number key on the selected question answers it for the displayed version. Two failed tasks with the same error collapse into one group while Auto-group is on and separate when it is off. A decision and a blocked task on the same repository collapse into one "2 tasks in <repository>" group, a task on another repository stays alone, and turning Auto-group off separates them. Choosing a project in **Project** leaves only that project's rows and counts, and the choice survives a reload. Typing in the instruct box survives a refresh. Approve is the only path to send and still confirms the displayed version.
- Check Home with an empty workspace and with tasks, recent events and connected accounts. Empty sections show their empty states. In a populated workspace the counts match the queue, task and activity links open the corresponding views, and the Connections section offers exactly one action in either state.
- Selecting a row opens its project, status, source and recorded work. Filters and search update the displayed queue. Reported failures remain visible.
- Opening a task selects **Actions** and puts the available controls above the question, proposed change or result. **Why it surfaced & context** shows the reason, task Markdown, source and supporting evidence. **Log** shows the [ticket log](ticket-board.md#ticket-log), feedback and delivery receipts. The tabs support keyboard navigation. Switching tabs preserves the reviewed version and any stale-proposal warning.
- Home and Tasks offer shortcuts beside each task. Focus the row and press **A** to answer, **R** to retry preparation, **F** to give feedback, **C** to open the close confirmation, **V** to review a proposal or **O** to record a delivery outcome. Only applicable actions appear. The icon buttons show their keys on hover and work with touch. Review opens the exact version for a separate confirmation. Row shortcuts apply only while focus is on that task.
- A task waiting for an answer offers **Retry preparation** so the user can recheck its current project settings without entering the checkout path as an answer.
- **Settings → Workspace → Folder access** is available even when the queue is empty. A question caused by an inaccessible checkout opens the same controls from **Allow folder access** on the task. The user can choose the registered folder again in a native picker, open macOS Files & Folders settings after a denial, or check access after changing a permission. Show the selected checkout path and verify Git can read it from the service before reporting success. A successful check wakes the existing scheduler for eligible tasks. Cancellation, choosing another folder and a failed check preserve project registrations and pending decisions.
- For a review, compare the displayed version, account, target and exact content with the submitted approval version. A stale or failed approval displays the server error. Delivery with an uncertain outcome offers no resend.
- Open a form while another task changes. Typed text and keyboard focus survive the refresh. A form submission reports failure inline and preserves the user's entry.
- A connection can be configured through the provider schema. A project rule can be saved, a skill reviewed, and a missed-work report submitted. A fresh state request reflects each successful action.
- With fixture accounts, connect GitHub without selecting a repository, connect Slack without a channel picker, and confirm a Google account with its granted services. Verify browser links, device codes, one-time app registration, cancellation, retry and reauthentication. Manual setup remains reachable for all three providers.
- A narrow window keeps all main views and actions accessible. A keyboard user can open and dismiss a form, navigate views and return to the invoking control.
- With one CLI installed, check that Settings → Agents distinguishes the installed and missing providers. Choose either provider and reload. The selected provider persists and the delivery mode retains its saved value. Recheck after installation and verify that the status updates. A failed availability check offers a retry.
- Decline pending style guidance and observe its updated state. Open a completed report and follow a recovered task link to the matching task detail.
