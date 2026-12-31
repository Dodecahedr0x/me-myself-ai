# Autonomous personal agent

The goal is an agent that can take care of all the user's tasks from discovery through completion. Email, Slack, and GitHub are its first sources of work. It picks up incoming requests and spots follow-ups in older activity. The dashboard lets the user see what the agent has done, correct its judgment, and help when it gets stuck. As the agent handles familiar work reliably, routine tasks should need no supervision.

For example, a teammate asks for a status update in Slack. The agent finds the linked GitHub issue, reads its latest update, and drafts a reply before the user opens the dashboard. In the initial dry-mode workflow, it waits for confirmation before posting. The longer-term goal is for the user to grant authority for routine replies so the agent can post, verify delivery, and record the outcome on its own.

## Proposed architecture

```mermaid
flowchart LR
    Slack["Slack access token, refresh token or OAuth"] -->|All accessible channels| Connectors[Connectors]
    Mail["Google Workspace or other IMAP mailboxes"] -->|Account activity| Connectors
    GitHub["GitHub CLI"] -->|Repository activity, my open issues and my open PRs| Connectors
    Tasks -->|Rows needing you, grouped failures, shortcut answers| Inbox[Inbox: list and open task]
    Inbox -->|Approve, answer, retry, instruct| Tasks
    Tasks -->|Newly needs you, or dispatched task done| Notify[macOS notification]
    Notify -->|Click opens the task| Inbox
    Tasks -->|Handled while you were away| Inbox
    Inbox <-->|Chat and report requests| HermesCurator
    Inbox -->|Always send replies like this| Trust[Trust: rules per project, kind and action]
    Trust -->|Later matching versions, dry mode off| Executor
    Suggestions -->|Listed under Work| Tasks
    FirstRun[First run: one account] --> Accounts[Connections]
    FirstRun -->|First draft| Inbox
    Setup[Setup guide] -->|Checks agent, accounts, projects, orchestrator| Inbox
    Setup -->|Chosen SSH host| VpsSetup[VPS setup over SSH]
    VpsSetup -->|Install, start, pair| VPS[VPS instance]
    Connectors -->|Per-account history| Activity[Activity log]
    Accounts -->|Choose account and source| SignIn[Workspace account sign-in]
    SignIn -->|Connect Google| Workspace[Bundled Google Workspace extension]
    Workspace -->|Browser consent| Google[Google account chooser]
    Workspace -->|Verified account| Connectors
    SignIn -->|Publisher-configured build| Direct[Google desktop OAuth]
    Direct -->|One consent for Gmail, Calendar, Drive, Tasks and Contacts| Google
    Direct -->|Granted services| Connectors
    SignIn -->|Store credential or profile key| Keychain[macOS Keychain]
    Keychain -->|Account credential| Connectors
    Connectors --> Discovery[Reactive and proactive discovery]
    Chats["Claude and ChatGPT desktop conversations"] --> Suggestions
    Local["Selected folders and active app"] --> Suggestions[Activity suggestions]
    Connectors --> Suggestions
    Suggestions -->|Start suggested work| Tasks
    Discovery -->|Check workspace ignore list| Scope[Eligible projects and repositories]
    Scope -->|Every new item becomes a backlog ticket| Backlog[Backlog]
    Backlog -->|Inspector agent promotes, with a priority| Tasks[Todo: local task queue]
    Tasks <-->|Every ticket by stage, drag to promote or return| Board[Board]
    Tasks -->|Highest priority first, one agent per task| CLI[Claude Code or Codex CLI]
    Projects["Global scope and named projects"] -->|Registered repositories| Clone[Private task clone]
    GitHub -->|Match connected owner/repository to local Git origin| Projects
    Clone --> Worktree
    CLI -->|Save finished local edits, including before a question| Worktree[Task worktree]
    Tasks -->|Parent instructions and completed step results| CLI
    CLI -->|New dependency evidence resumes waiting work| Tasks
    CLI -->|Other preparation| Directory[Private app workspace folder]
    Style[Approved style file] --> CLI
    Interaction[Bundled task-interaction skill] --> CLI
    CLI -->|Results and drafts| Reviewer[Reviewer agent]
    Reviewer -->|Changes requested| Tasks
    Reviewer -->|Passed work| Dashboard[Desktop dashboard]
    Dashboard -->|Choose folder and verify Git access| Worktree
    Dashboard -.->|Optional correction| CLI
    Dashboard -->|Answer a queue question| Tasks
    Dashboard -->|User rules and confirmations| Executor[Action executor]
    Reviewer -->|Passed proposal| Executor
    Executor -->|Authorized write| Sources["Connected Slack, mail or GitHub account"]
    Executor -->|Delivered commitment creates follow-up| Tasks
    HermesCurator[Hermes orchestrator] <-->|App MCP: context and schedule tools| ContextStore[Context store and schedules]
    ContextStore -->|Due schedule| Tasks
    ContextStore -->|Scoped, fresh context| CLI
    Dashboard -->|Corrections, answers, dismissals, chat| Interactions[User interactions]
    Interactions -->|App MCP: pending interactions| HermesCurator
    ContextStore -->|Every change| Learned[Learning history: review and remove]
    Checks[MeMyselfAI fixture tests or maintainer report] --> Findings[Self-improvement findings]
    Findings --> Tasks
    Tasks -->|Issue, fix branch, linked PR and code review| Executor
    Executor -->|Published PR| PRChecks[PR fixture checks on macOS and Linux runners]
    CLI -->|Check needs another kind of machine| Handoff[Handoff to a Mac or Linux instance]
    Handoff -->|Runs the check there| CLI
    Lookup[Linked PRs and fix tasks on every instance] -->|Answers where a fix is, instead of asking| CLI
```

The app's own Hermes keeps a shared context store current through the app MCP server and manages recurring tasks. It learns lasting lessons from the user's corrections, answers, dismissals and messages, and every lesson is kept in a learning history the user can review and undo. It cannot send anything. The executor applies dry mode and the user's rules for each project and decision type. A promise in a delivered message creates a task of its own. Each task agent checks its completion criteria and records evidence in the dashboard.

## Planned direction: an inbox for a proactive agent you host

These are drafts, partly implemented. The shared agent setup, the app MCP server, the scheduled Hermes orchestrator, the headless VPS service, and pairing, sync and ownership between instances work today. Splitting work by capacity and handing work over before sleep also work. So do moving coding tasks with their worktrees and automatically taking over from a lost instance. Coordination between instances never asks the user. Only repository writes and sends do. The inbox, focus card and board work too. The connector catalog is still planned. Each spec has a status section.

The dashboard becomes an inbox. Each task is one row with one agent. A row appears only when its agent needs the user, and the user answers with a numbered option from the keyboard. The [board](specs/ticket-board.md), which works today, shows every task by stage. Unlike inboxes for coding agents, most rows come from discovery across mail, chat, social, calendar and code accounts, including proposed projects. A managed Hermes agent runs that discovery as a standing orchestrator. The user can prompt it and get updates from it. Hermes reads connected accounts, and for each item that needs action it dispatches a fresh Claude Code or Codex task agent that writes and sends the reply. Every kind of task follows that same flow. All agents share one setup: the user signs into a Claude or ChatGPT subscription once, and connects each account once. Agents act only through the app's own MCP server, which gives each one the capabilities of its role and task. Dry mode is unchanged. Every external write still needs approval of its exact version, and an approved write is sent immediately.

The app can run on the laptop, on a VPS the user controls, or on both as one workspace. Paired instances sync directly with each other, including logins, with no middleman. Every task, connection and the orchestrator has exactly one owner instance, and only the owner acts on it. Ownership moves only by a handoff from the current owner, so each instance keeps working on what it owns without the others. They split work by capacity through handoffs.

```mermaid
flowchart LR
    Sources["Mail, chat, social, calendar, code"] -->|Polled by the connection's owner| Activity[(Synced activity)]
    Activity -->|App MCP: read| Hermes[Hermes orchestrator]
    User[User prompts] --> Hermes
    Hermes -->|Updates| User
    Hermes -->|App MCP: dispatch_task| Tasks[Tasks, one owner each]
    Tasks -->|Handoff by capacity| Laptop[Laptop task agents]
    Tasks -->|Handoff by capacity| VPS[VPS task agents]
    Laptop -->|App MCP: action tools| Executor[Owner's executor]
    VPS -->|App MCP: action tools| Executor
    Executor -->|Dry mode| Inbox[Inbox: needs you]
    Inbox -->|Approved version| Executor
    Executor -->|Send intent, single dispatch| Sources
```

- [Inbox, focus card and board](specs/inbox-experience.md)
- [Agents, capabilities and the app MCP server](specs/agents-and-app-mcp.md)
- [Hermes orchestrator](specs/hermes-orchestrator.md)
- [Proactive discovery and the connector catalog](specs/proactive-discovery.md)
- [Instances, sync and sharing work](specs/instances-and-sync.md)

## Documentation

The first project for this workflow is MeMyselfAI itself. Tasks can test the app, track findings and prepare fixes and reviews in its own repository. [Self-improvement workflow](specs/self-improvement.md)

- [Specifications](specs/README.md) lists every feature with its spec, code, tests and evaluations. [How to write a specification](writing-specs.md) gives the format and language rules.
- [User stories](user-stories.md) describe what the user can delegate and when they might intervene.
- [Task discovery, preparation, and approval](specs/task-workflow.md) is the draft behavioral spec for the first workflow.
- [Ticket board](specs/ticket-board.md) defines how work moves from the backlog through inspection, priority order and agent review to Needs you and Done.
- [A simpler workspace](specs/simpler-workspace.md) defines the four places, the approval card, trust granted from the card, and the one-account first run.
- [Task agents and completion](specs/task-execution.md) defines isolation, follow-ups, and the evidence needed to close bugs and emails.
- [Decision rules, writing style, and trust](specs/delegation-and-style.md) defines when agents may act, how they learn the user's voice, and how the user decides to leave dry mode.
- [Reviewing activity and learning from missed work](specs/activity-and-improvement.md) shows how an in-app report triggers recovery and improves future discovery using Markdown skills.
- [Performance and storage cleanup](specs/performance.md) keeps an idle app cheap and its database small, and gives the benchmark that measures it.
- [Updating the app from GitHub releases](specs/app-updates.md) keeps a copy installed in Applications current without reinstalling it.
- [Fixture checks on pull requests](specs/ci-fixture-checks.md) runs the Python and Node fixture suites on every pull request and push to main.
- [Evaluations](specs/evaluations.md) run full tasks against mock sources, with a mock agent on every pull request, and with your local Claude and Codex subscriptions before a release.
- [Merging ready pull requests](specs/merge-ready-pull-requests.md) proposes merging open pull requests the user wrote or approved once GitHub reports them ready, with approval in dry mode.
- [Guided setup and VPS setup over SSH](specs/guided-setup.md) walks a new user through setup and installs and pairs a VPS from one of their SSH hosts.
- [Shared context and schedules](specs/context-and-schedules.md) shows how the Hermes agent maintains context agents share, cleans stale context and creates or cancels schedules. It also lists planned transcript and collaborator support.
- [Learning from interactions](specs/learning-from-interactions.md) shows how agents learn from what the user does, and how the user sees and removes what they learnt.
- [Code structure](code-structure.md) shows how the code is divided and where new code goes.
- [Repository rules](../AGENTS.md) describe how to take a change from spec to verification.

## Running the desktop implementation

The macOS app includes the task queue, source polling, Claude Code and Codex CLI workers, isolated Git worktrees, review and delivery, project rules, and Markdown revision history. Setup and build commands are in the [README](../README.md). The [desktop runtime](specs/desktop-runtime.md), [dashboard](specs/dashboard.md), [local agent](specs/local-agent.md), and [connector contracts](specs/connectors.md) describe this implementation.

Coverage depends on the connected accounts and their permissions. Slack covers accessible workspace channels. Google covers granted Workspace services and supports reviewed deadline events. GitHub CLI covers the account’s repositories. Catch-up reports show source gaps. Normal discovery resumes from the last successful sync after sleep or downtime.
