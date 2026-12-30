# Reviewing activity and learning from missed work

**Status**: Partly implemented. [Not implemented](#not-implemented) lists the remaining part. Covers [US-15 and US-16](../user-stories.md).

## Purpose

The user can see everything that the agents did, and why. If the agents missed work, the user reports it in the app. An agent then finds the missed work and improves the discovery instructions. Thus the next run can find similar work.

## Review what happened

In the dashboard, the user can examine the activity of each agent:

- the activity that the agent read
- the work that it started or skipped
- decisions and questions
- tool calls and their outcomes
- local edits
- proposed messages and delivered messages
- failures
- changes to skills.

If the information is available, each entry links to its task or discovery run, agent, project, related source and the artifact that it produced. The app shows the reason for a skip or a decision. The user can also review a discovery run that creates zero tasks. The history does not contain credentials.

## Report a miss

The user describes the missing work in their own words. The **Report missed work** button is on the Activity page. When the user submits the report, the app starts an agent that investigates. The agent has three jobs:

1. It follows the related activity and the earlier decisions.
2. It explains why the agents missed the work, if the evidence supports an explanation.
3. It looks for other open tasks that the same gap affects.

Recovered tasks enter the usual schedule, with checks for duplicates and ownership. The app links them to the report. Thus the user can see the recovered tasks and the sources that the agent could examine.

### The search interval

The app searches all connections of the workspace, across all projects, for other missed events. The interval is the three hours that end when the user submitted the report.

- The app uses the timestamps of the events. The interval includes its start and its end.
- The interval stays the same across projects, pages of results and retries.
- The report shows the interval and each gap in the source coverage.

If there are no events in the interval, the report asks the user for a source or an example. If the app cannot read a source, the report gives that gap. It then asks the user, through the decision agent, which access or connection to restore.

```mermaid
sequenceDiagram
    participant U as User
    participant A as App
    participant I as Investigation agent
    participant S as Connected sources
    U->>A: Report missing work at 15.00
    A->>S: Read all connections, 12.00 through 15.00
    S-->>A: Events and coverage gaps
    A->>I: Report, current discovery skill and examples
    I-->>A: Revised skill and the reason
    A->>I: Classify a recent event and accepted work with the revision
    alt The revision accepts the earlier work
        A->>A: Activate the revision
        A->>A: Run discovery on each event of the interval
        A->>U: Recovered tasks, interval and gaps
    else The revision rejects accepted work
        A->>A: Keep the current revision
        A->>U: Ask which behavior to change
    end
```

### The improvement

The same agent identifies an improvement that lasts. For example, discovery did not recognize requests with the words “could you take a look?”. The agent can then revise the discovery skill.

The app replays the revision on an event from the interval and records the result in the activity. Events that a different person owns do not go to a discovery agent. Thus the app still skips a similar thread that a teammate already claimed. If missing access to a source caused the miss, the app tells the user and asks through the decision agent.

## Change behavior through Markdown

The app loads local skills and their Markdown instructions while it runs. Changes to them operate without an app update.

In dry mode, the app applies a local workflow improvement from the investigation agent automatically. The improvement must first pass a [replay of work that the user accepted before](context-and-schedules.md#skill-revisions-are-tested-before-activation). The same rule applies outside dry mode. The next run uses the active revision.

The dashboard shows the difference from the previous revision and the reason for the change. The activity shows the examples from the replay, and the revision that each run used. The user can review or revert the revision afterwards.

These limits stay in force:

- A change to the standing writing style still must have an approval. This applies to a change that an agent inferred and to a change that the user asked for.
- The executor continues to apply dry mode and the authority that the user defined.

```mermaid
flowchart LR
    Report["User reports missing work"] --> Agent["Investigation agent"]
    Agent --> Search["Scan three hours across all projects"]
    Agent --> Edit["Revise a Markdown skill"]
    Edit --> Replay{"Replay accepts earlier work?"}
    Replay -- Yes --> Revision["Activate the local discovery skill"]
    Replay -- No --> Keep["Keep the current revision and ask the user"]
    Search --> Queue["Queue open tasks that nobody owns"]
    Revision --> Queue
    Revision --> Discovery["Later discovery runs"]
    Discovery --> Revert["User can revert to the previous revision"]
```

## Acceptance criteria

1. From a skipped Slack request, the user can see the source, the decision, the agent and the reason. From a sent reply, the user can follow the draft, the authorization and the delivery result.
2. The activity pages contain each recorded event that agrees with the filters (`tests/test_activity_log.py`).
3. A report of a missed request starts an investigation agent. If the agent finds two open requests and one is already in the queue, only the missing one gets a new task. The app still skips work that a different person owns.
4. The user makes a report at 15:00 about Slack in project A. The scan also finds a related GitHub request at 12:00 in project B that nobody claimed. An event at 11:59 is outside the interval (`tests/test_engine.py`).
5. A retry of that report at 16:00 still scans 12:00 through 15:00 across all projects (`tests/test_engine.py`).
6. In dry mode, a new run uses the revised discovery skill before the user opens the review. Its history identifies the revision. After the user reverts the revision, the next run uses the previous one (`tests/test_engine.py`).
7. A revision that rejects accepted work stays inactive, and the current revision stays active (`tests/test_context.py`).
8. A suggested change to the standing style stays pending until the user approves it (`tests/test_engine.py`).

## Not implemented

- The user cannot start a report from an entry in the activity. The Activity page has one button for all reports.
- The replay does not ask an agent to skip an example that a teammate claimed. The app applies the ownership check itself, and records only that the check stays.
