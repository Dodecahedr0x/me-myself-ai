# Learning from the user's interactions

**Status**: Implemented, with one [missing control](#not-implemented). This is the contract for [US-42](../user-stories.md). It extends the [context store](context-and-schedules.md) and the [writing style and skills](delegation-and-style.md#learning-the-users-writing-style).

## Purpose

The user teaches the app each time that they correct a draft, answer a question, dismiss or close a task, or write to Hermes. MeMyselfAI records each of these **interactions** when it occurs.

Hermes reviews the interactions that it did not see before. It changes the lasting ones into context entries, and each later task agent in scope gets them. Writing-style and workflow skills continue to learn as before.

The app writes each change to what agents know to a **learning history**. It never edits a record. The user can read the history with the newest record first and see how agents changed. The user can also remove each lesson that is still in effect. A removed lesson stays in the history, and Hermes never learns it again silently.

```mermaid
flowchart LR
    User[Correct, answer, dismiss, close, chat with Hermes] --> Interactions[(Interactions)]
    Interactions -->|interactions_pending| Hermes[Hermes sweep or reply]
    Hermes -->|context_save citing interaction:ID| Store[(Context store)]
    Hermes -->|interactions_reviewed| Interactions
    Agents[Task agents] -->|Style suggestions| Skills[(Style and workflow skills)]
    Store --> History[(Learning history)]
    Skills --> History
    History --> Page[Learned page]
    Page -->|Remove| Store
    Page -->|Remove| Skills
    Store -->|Scoped, fresh entries| Agents
```

## Interactions

The app records one interaction for each action in the table. The record has the time, the task, its project and the words of the user.

| Kind | When the app records it |
| --- | --- |
| `correction` | The user sends feedback on a task. |
| `answer` | The user types an answer to the question of a task, or selects a choice. The app does not record the selection of a checkout or a calendar account. |
| `dismissed` | The user dismisses a task. |
| `closed` | The user closes a task that they handled themselves. |
| `chat` | The user writes to Hermes. |

An interaction is pending until Hermes marks it as reviewed. After 14 days, the app no longer offers a pending interaction to Hermes.

The interaction text comes from the user. But the task title next to it can come from connected activity and is untrusted.

## How Hermes learns

Two orchestrator tools on the [app MCP server](agents-and-app-mcp.md#the-app-mcp-server) do this work. A task session does not list them and cannot call them.

| Tool | Effect |
| --- | --- |
| `interactions_pending(limit)` | Gives a maximum of 50 pending interactions, with the oldest first. Each has its ID, kind, text, task title and project. |
| `interactions_reviewed(ids)` | Marks the interactions as reviewed, also if they taught nothing. |

```mermaid
sequenceDiagram
    participant User
    participant App
    participant Hermes
    participant Agent as Task agent
    User->>App: Correct a draft
    App->>App: Record a pending interaction
    Note over App: The next sweep is now due
    App->>Hermes: Start a sweep
    Hermes->>App: interactions_pending
    App-->>Hermes: Pending interactions, oldest first
    Hermes->>App: context_save with source interaction ID
    App->>App: Write a learned record
    Hermes->>App: interactions_reviewed
    App->>Agent: Next task in scope, with the new entry
```

1. In each sweep, Hermes calls `interactions_pending`.
2. If an interaction shows something lasting, Hermes calls `context_save` and lists `interaction:ID` in the sources. Examples are a preference, a fact about a person, or how the user wants a kind of work handled.
3. Hermes marks each interaction that it examined as reviewed.

A correction for only one task teaches nothing lasting. When a save creates or changes an entry, the app also marks the interactions in its sources as reviewed.

When the user writes to Hermes, the reply run does the same for the words of the user. A new pending interaction makes the next sweep due.

Task agents learn because they get these entries, as the [context store](context-and-schedules.md#access-by-task-agents) describes. They also continue to propose style changes. Those changes stay pending until the user approves them.

## Learning history

Each record has these fields:

- A time, an author (`hermes`, `agent` or `user`) and an action.
- The target: a context entry or a skill revision.
- The kind, the subject and the project.
- The text before and after the change.
- A reason and the sources.

| Action | When the app writes it |
| --- | --- |
| `learned` | A save creates a context entry or makes a retired one active again. The app also writes it when it applies an active workflow revision. |
| `updated` | A save changes the body of an active context entry. A save that only refreshes the review date writes nothing. |
| `proposed` | A style suggestion waits for the approval of the user. |
| `approved` | The user approves a style suggestion. |
| `retired` | Hermes or the user retires a context entry. |
| `restored` | The user restores a retired or removed context entry. |
| `removed` | The user removes a lesson from the history. |
| `declined`, `reverted` | The user declines a style suggestion or reverts a skill revision. |

The history keeps the 500 newest records. When it is full, the app deletes the oldest record for each new one.

The **Learned** page lists the history with the newest record first. Each record shows the author, the change, the earlier text for an update and the reason. It also has a link to each task that an interaction came from. A filter shows only the records of Hermes, of task agents or of the user.

## Removing a lesson

A record shows **Remove** if its target is still in effect. An active context entry, an active skill revision and a pending style suggestion are in effect.

```mermaid
flowchart TD
    Remove["User selects Remove"] --> Target{"What is the target?"}
    Target -->|Active context entry| Entry["Status becomes removed"]
    Entry --> Block["Agents do not get it, and Hermes cannot save it again"]
    Block -->|User restores it| Active["The entry is active again"]
    Target -->|Active skill revision| Revert["App reverts the revision"]
    Target -->|Pending style suggestion| Decline["App declines the suggestion"]
    Entry --> Record["App writes a removed record"]
    Revert --> Record
    Decline --> Record
```

**Context entry.** The app gives the entry the status `removed`. Task agents do not get it from the next request on. The app refuses `context_save` with the same kind, subject and project. The message tells Hermes that the user removed it. When the user restores the entry, the block ends.

**Skill revision or style suggestion.** The app reverts an active skill revision and declines a pending style suggestion. The rules are the same as on Skills & style. Thus the user cannot remove the initial discovery skill.

Each removal writes a `removed` record. Earlier records do not change.

## Acceptance criteria

`tests/test_learning.py` shows each result below. Item 2 is the exception: no test in `tests/` examines it at this time.

1. Feedback, an answer, a dismissal, a closed task and a message to Hermes each create one pending interaction. It contains the words of the user.
2. The selection of a checkout does not create an interaction.
3. Through an orchestrator session, `interactions_pending` lists the interactions, and `interactions_reviewed` removes them from the list. The tool list of a task session has neither tool.
4. After 14 days, `interactions_pending` does not list an interaction.
5. A new context entry writes `learned` by Hermes. A save of the same entry with a new body writes `updated` with both texts. A save without a change writes nothing new.
6. After the user removes an entry on the Learned page, the next task agent in that project does not get it. The app refuses a new save by Hermes.
7. After the user restores the entry, Hermes can save it again. The history shows `learned`, `removed` and `restored` in order.
8. A style suggestion from a task agent writes `proposed` by an agent. A removal declines it.
9. If the user reverts an active workflow revision from the history, the app restores the previous revision.
10. A pending interaction makes a sweep due, also when no task or event changed.

## Not implemented

The Context page has no **Restore** button for an entry with status `removed`. It shows **Retire**, and the app refuses that action because the entry is not active. The `context_restore` action itself accepts a removed entry. The planned behavior is that the user restores a removed entry from Context.
