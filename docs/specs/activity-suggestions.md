# Suggestions from activity

**Status**: Implemented. This is the contract for [US-03 and US-18](../user-stories.md). Related specifications: [local agent execution](local-agent.md) and [task workflow](task-workflow.md).

## Purpose

The app finds useful follow-ups in recent activity, also when no new message arrives. Each suggestion shows its evidence, and the user starts or dismisses it.

```mermaid
flowchart TD
    Timer["Every five minutes"] --> Gather["App collects the last three hours from each available source"]
    Gather --> Changed{"Is there new substantive evidence?"}
    Changed -->|No| Wait["App skips inference"]
    Changed -->|Yes| Agent["Fresh discovery agent examines the sample"]
    Agent --> Check{"Are the evidence, sources and ownership valid?"}
    Check -->|No| Drop["App discards the proposal"]
    Check -->|Yes| Pending["Pending suggestion"]
    Pending -->|Start| Task["Task in the queue, with the usual approval rules"]
    Pending -->|Dismiss| Dismissed["Dismissed, and not proposed again"]
```

## The activity scan

Every five minutes while the service runs, a fresh discovery agent can examine recent activity together. The sources are email, Slack, GitHub and local computer activity. The scan uses the last three hours across all projects.

The user can also start a scan with **Check activity** in the task list.

The app supplies these facts to the agent:

- A bounded sample from each available source, with a maximum of 16 items for each source.
- Recent and outstanding tasks.
- Work that the app proposed before.

If the substantive evidence did not change, the app skips inference. The selected Claude or Codex CLI gets the selected evidence for inference.

A suggestion describes a specific next action, its reason, its project and the observations that support it. The agent can return a maximum of three suggestions, or none. The app discards a proposal that refers to evidence that it did not supply.

If a source gives an error, the scan continues with the other sources. If the inference fails, the dashboard shows the error and a later scan tries again. If the user changes the sources during a scan, the app discards the result of that scan.

## Local sources

The user configures local sources in Connections. The user can select ordinary work folders in the native picker. A separate control lets the app sample the name of the frontmost macOS app.

**Folders.** The app reads relative filenames and modification times, not file contents. It skips hidden paths, dependency and build folders, symlinks and its own data directory.

**Git checkouts.** For a selected checkout, the app includes recent commit subjects on HEAD. The author email must match the configured user of the checkout. The app skips commits from other people.

**App names.** An app name gives context. It cannot be the only reason for a suggestion.

The dashboard shows coverage errors and permission errors.

## Review a suggestion

The task list (Work → List) shows pending suggestions with their evidence, and the actions **Start task** and **Dismiss**.

Connected observations include the destination of the conversation. They also show if the account holder wrote the item. Thus the agent can see the difference between a commitment of the user and a request from a different person. The app excludes activity that a different person owns.

When the user starts a suggestion, the app puts a task in the queue for the existing worker:

- If the primary evidence is a connected source, the app binds the task to the observed account and destination.
- If the primary evidence is a local file, it can support a Global task without a connected account.
- If the source activity changed or the user removed the source, the app refuses the start. The user must dismiss the suggestion and review the latest activity.

The review rules and the dry-mode delivery rules continue to apply. Direct requests still go through automatic discovery.

The app keeps suggestions and decisions after a restart. Two starts of one suggestion create one task only.

## Claude and ChatGPT on macOS

Each desktop chat source has its own Connect action, and the user must select it. A chat source gives read access only.

```mermaid
flowchart LR
    Sessions["Local desktop work sessions"] --> Filter["App keeps finished exchanges from the last three hours"]
    Export["Extracted export folder, optional"] --> Filter
    Filter --> Dedupe["App removes duplicate exchanges"]
    Dedupe --> Scan["Activity scan, with the other sources"]
```

### What the app reads

The five-minute scan reads local Claude Desktop Code sessions. It also reads ChatGPT desktop work sessions that show a desktop origin.

For ordinary chat history, the same connection can monitor an extracted export folder from the provider. The user selects the folder in Finder. The app scans the active branch of ChatGPT exports, and the messages of the human and the assistant in Claude exports. An account export is a snapshot. If a new chat is only in the cloud, the user must supply a new export.

The app excludes these items:

- CLI runs and subagents.
- Tools, reasoning and app instructions.
- Attachments and drafts.

### How it uses an exchange

The agent compares recent user requests with their assistant replies to identify unfinished follow-ups. A completed exchange in a work session or a dated exchange in an export can support a suggestion. The app applies the three-hour window to the actual message timestamps. It limits the text that it sends to the selected CLI.

The dashboard shows the app name, the evidence and the source coverage. If a scan or a restart finds the same exchange again, the app does not make a duplicate. A scan gap in one source does not stop the other sources.

### Disconnect a chat source

When the user disconnects a source, the app stops subsequent collection. It retires each pending suggestion that uses that source. Tasks that the user started keep their review history.

## Acceptance criteria

1. Evidence from a connected source and a local file can support one suggestion. The started task keeps the original account and destination. `tests/test_suggestions.py`
2. A second scan without new evidence does not start inference. `tests/test_suggestions.py`
3. Local files alone can support a suggestion. The scan skips hidden paths, build folders, symlinks and files older than three hours. `tests/test_suggestions.py`
4. The agent can return no suggestions. An app name alone does not start inference. `tests/test_suggestions.py`
5. The app excludes activity that a different person owns and rejects a reference to invented evidence. `tests/test_suggestions.py`
6. Only commits from the configured Git user become evidence. `tests/test_suggestions.py`
7. A dismissal stays after a restart. Two starts at the same time create one task. `tests/test_suggestions.py`
8. If the user removes a source during a scan, the app discards the result. `tests/test_suggestions.py`, `tests/test_desktop_chats.py`
9. If the inference fails, the app shows the error and a later scan tries again. No test in `tests/` examines this at this time.
10. Claude and ChatGPT work sessions reach discovery without private tool text or unfinished turns. If the user disconnects one source, only its pending suggestions go away. `tests/test_desktop_chats.py`
11. An export supplies only the active branch in the three-hour window. A second scan gives the same exchange the same ID. `tests/test_desktop_chats.py`
12. An export file that the app cannot read appears as a gap in the coverage. `tests/test_desktop_chats.py`
