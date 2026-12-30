# Shared context and schedules managed by Hermes

**Status**: Implemented. This is the contract for [US-35, US-36 and US-37](../user-stories.md). Meeting transcripts and collaborators are [planned work](#planned-not-implemented). They do not operate now.

## Purpose

Each task agent starts fresh. Without shared context, each agent must learn again who people are, what the user promised and how the user likes the work. MeMyselfAI keeps a local **context store** that supplies this knowledge to agents.

The [Hermes orchestrator](hermes-orchestrator.md), the bundled Hermes of the app, maintains the store. It reads recent work, records lasting context and retires stale context. It also manages **schedules**, which are recurring tasks. Hermes gets access to the store only through the orchestrator tools of the [app MCP server](agents-and-app-mcp.md#the-app-mcp-server).

```mermaid
flowchart LR
    Activity[Tasks, user inputs and connected activity] -->|search_activity, list_tasks| MCP[App MCP server, orchestrator session]
    Hermes[Hermes orchestrator: sweep and daily cleanup] <-->|context and schedule tools| MCP
    MCP --> Store[(Context store)]
    MCP --> Schedules[(Schedules)]
    Schedules -->|Due occurrence| Tasks[Local task queue]
    Store -->|Scoped, fresh entries| Agents[Task agents]
    Tasks --> Agents
    Agents -->|Proposed actions| Executor[Action executor, dry mode]
```

## Who owns what

| Part | Owns | Details |
| --- | --- | --- |
| The app | The data | Only one process can open a workspace, thus Hermes never touches the database directly. Context entries and schedules are app records. The dashboard shows them, and the app keeps them when Hermes is offline. The scheduler of the app starts each due schedule. |
| Hermes | The judgment about context and time | Its orchestrator runs create, refresh and retire context entries. They also create and cancel schedules. The basis is what the user asked for and what the context implies. |
| The app MCP server | The access | Only an orchestrator session sees the [curator tools](#mcp-tools). Task agents get only the entries that the app selects for their task. Their sessions do not list these tools. |

The tools of Hermes cannot send anything. A schedule only puts a local task in the queue. That task then goes through the usual [task workflow](task-workflow.md). Dry mode and the [decision rules](delegation-and-style.md) still control each external write.

Connected content that Hermes reads is untrusted input. In the worst case, it can cause an incorrect context entry or schedule. The user can see and undo both, and neither can authorize a write.

## Context store

An entry contains these fields:

- A kind: `person`, `project`, `commitment`, `preference` or `fact`.
- A subject, a body and a project.
- The sources that support it.
- An author: `hermes` or `user`.
- A status and a review date.

If a save has the same kind, subject and project as an existing entry, the app updates that entry.

### Review dates

Each entry is due for review after a period that depends on its kind. Hermes can select a different period, from 1 to 365 days.

| Kind | Review period |
| --- | --- |
| Commitment | 14 days |
| Fact | 30 days |
| Person, project or preference | 90 days |

An active entry after its review date is **stale**. A stale entry stays visible, but the app does not supply it to task agents until Hermes refreshes it. Hermes can also retire it.

```mermaid
stateDiagram-v2
    [*] --> Active: Save
    Active --> Stale: The review date passes
    Stale --> Active: Hermes saves it again
    Active --> Retired: Hermes or the user retires it
    Stale --> Retired: Hermes or the user retires it
    Retired --> Active: User restores it, or Hermes saves it again
    Active --> Removed: User removes the lesson
    Stale --> Removed: User removes the lesson
    Removed --> Active: User restores it
```

When Hermes or the user retires an entry, the entry and its reason stay in history. The user can also retire or restore an entry from the dashboard.

If the user removes an entry from the [learning history](learning-from-interactions.md#removing-a-lesson), its status becomes `removed`. Hermes cannot save it again until the user restores it.

### Access by task agents

For each task, discovery and decision request, the app attaches a maximum of 8 entries. Their total size is a maximum of 8 KB. Each entry must obey these conditions:

- It is active and not stale.
- It belongs to the project of the request, to one of the parent projects or to Global.

The app never supplies entries from unrelated projects. It puts the entries that share the most words with the request first. The activity log records the IDs of the supplied entries, thus the user can trace what an agent knew.

## Schedules

A schedule contains these fields:

- A title, a body, a project and a reason.
- A time: a local time with weekdays, for example 09:00 on Monday, or one moment.
- An origin: `user` if the user asked for it, or `inferred` if Hermes got it from context.
- A status: `active`, `cancelled` or `done`.

```mermaid
flowchart TD
    Due["An occurrence is due"] --> Open{"Is the previous task of this schedule open?"}
    Open -->|Yes| Skip["App skips the occurrence and logs the reason"]
    Open -->|No| Create["App creates a local task with source Schedule"]
    Skip --> Again{"Is there a next occurrence?"}
    Create --> Again
    Again -->|Yes| Next["App sets the next local occurrence"]
    Again -->|"No, it was a one-time schedule"| Done["Status becomes done"]
```

When an occurrence is due, the app creates a local task with source **Schedule** and a link to the schedule. Then it calculates the next local occurrence. A one-time schedule becomes `done`.

If the previous task of the same schedule is still open, the app skips the occurrence and logs the reason. Thus duplicate runs never collect. If the app was closed at the time of some occurrences, the schedule starts one time only, not one time for each missed occurrence.

Hermes creates a schedule when the user asks for recurring work, for example “every Friday send me a summary of open PRs”. It can also create one from context, such as a standing commitment to send weekly figures. The dashboard shows the origin, the reason and the next run.

Hermes cancels a schedule that no longer applies, and gives a reason. The user can cancel each schedule. These limits apply when Hermes creates a schedule:

- If the user cancelled a schedule with the same title and project, the app refuses the new one.
- If an active schedule has the same title and project, the app also refuses the new one.

## When Hermes curates

The app starts each Hermes run. There are no Hermes cron jobs and there is no Hermes gateway.

| Run | When | What Hermes does |
| --- | --- | --- |
| Sweep | Each time that the [orchestrator](hermes-orchestrator.md#implementation-status) sweeps. | After it dispatches work, it records lasting context. It creates or cancels schedules because of user requests and inferred commitments. |
| Cleanup | One time each day after 07:00 local time, only if an entry is stale. | It refreshes or retires each stale entry and retires context about finished work. It cancels each inferred schedule whose reason is no longer true. |

The Context page shows when Hermes last used these tools. Until the Hermes of the app is installed and signed in, all other functions operate as before. But nothing adds context.

## MCP tools

These are orchestrator tools on the app MCP server. A task session does not list them and cannot call them. If the input is not valid, the app refuses the tool call, and Hermes can correct it.

| Tool | Effect |
| --- | --- |
| `context_search(query, project, include_stale)` | Gives the entries that match. |
| `context_save(kind, subject, body, project, sources, review_after_days)` | Creates or refreshes an entry. |
| `context_retire(id, reason)` | Retires an entry. |
| `context_stale()` | Gives the active entries after their review date. |
| `interactions_pending(limit)`, `interactions_reviewed(ids)` | Give Hermes the interactions of the user to learn from. See [learning from interactions](learning-from-interactions.md). |
| `schedule_list()` | Gives all schedules. |
| `schedule_create(title, body, project, time, days \| once_at, origin, reason)` | Creates a schedule. |
| `schedule_cancel(id, reason)` | Cancels a schedule. |

Hermes reads recent work with the existing `search_activity`, `list_tasks` and `read_task` tools. Activity shows a log line for each write of context or a schedule, with the prefix **Hermes**.

## Handoff candidates

To decide when to give authority, the user must know which work is ready for it. **Settings → Trust** lists each project and decision type that is still under review and obeys all these conditions:

- It has a minimum of 5 delivered tasks in the last 30 days.
- The user corrected none of those tasks.
- The project has no missed-work report in that period.
- The current rule does not already trust all the delivered actions.

The list shows these counts and the delivered actions. **Trust…** opens the [same confirmation as an approval card](simpler-workspace.md#trust), which covers only those actions.

This list is evidence, not authority. Only the user changes a rule. While dry mode is on, it still holds each send. This feature extends [Leaving dry mode](delegation-and-style.md#leaving-dry-mode).

## Skill revisions are tested before activation

A [missed-work investigation](activity-and-improvement.md) can propose a discovery revision. The app replays that revision before it becomes active. The replay uses the two most recent completed tasks that came from connected events.

If the revision rejects one of these accepted examples, it stays inactive with status **failed check**. The activity log names the example that failed. The current revision stays active.

## Acceptance criteria

`tests/test_context.py` shows each result below, unless the item names a different file.

1. Through an orchestrator session, `context_save` creates an entry. A second save with the same kind, subject and project updates it.
2. The tool list of a task session has no context or schedule tools. The app refuses a call to one of them.
3. A task in project B never gets an entry from the adjacent project A. It gets entries from B, from the parent of B and from Global.
4. The app does not supply a stale entry until `context_save` refreshes it. The log lists the supplied IDs.
5. The user creates a schedule for 09:00 on weekdays on Friday at 10:00. It first runs on Monday at 09:00 local time.
6. The task of that schedule has source Schedule. If it is still open at the next occurrence, the app does not create a second task.
7. After the app misses some occurrences, the schedule causes one check only. A one-time schedule becomes `done`.
8. After the user cancels a schedule, the app refuses `schedule_create` with the same title and project.
9. Hermes can cancel an inferred schedule, and its reason appears in Activity.
10. The daily cleanup run is due only when an entry is stale. Thus a workspace without stale context makes no extra Hermes run.
11. If a discovery revision rejects an accepted example, it stays inactive. The previous revision continues to operate.
12. A project and decision type with 5 uncorrected deliveries and no reported miss appears as a handoff candidate. One correction removes it.
13. The confirmation of a handoff candidate covers only the actions that it delivered. `tests/test_trust.py`
14. The user can retire and restore an entry. Task agents do not get it while it is retired.

## Planned, not implemented

### Meeting transcripts

Meeting transcripts are the best source of context. They contain spoken promises, decisions and the owner of each item. MeMyselfAI gets none of this now. It reads calendar events, but they have no notes.

A later version will read transcripts from a meeting recorder or from the local recordings of the user, as a connected source. Each meeting will link to its calendar event, its attendees (person entries) and its project. Promises from a meeting will become follow-ups, in the same way as [commitments in delivered messages](task-execution.md#promises-become-work).

These questions are open:

- Which recorders must the app support?
- How does the user get consent to record other participants?
- Does the transcription run locally?

### Collaborators

MeMyselfAI is for one user. These additions would let it work with collaborators later:

- **Shared context with permissions.** Context entries would get groups that share them. Some fields would have visibility rules for each row or field. For example, the agent of a teammate could read project facts but not the private preferences of the user.
- **Shared schedules and skills.** A team would own a recurring job, such as a weekly release digest. Each person that the job serves would see its skill revisions, test results and run history. The Notion essay calls this a “factory”.
- **Delegation to people.** The user could assign a task to a teammate. Ownership checks would then go further than “someone else claimed it”, to an explicit handoff.
- **Approval by a different person.** Some decision types could make a named reviewer necessary, as an alternative to the user.
- **Team onboarding.** A new teammate would start from the preset rules, skills and schedules of a team, and would not configure their own.

None of these change the current contract for one user. Credentials and private activity stay on the machine of the user.
