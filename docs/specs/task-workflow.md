# Task discovery, preparation, and approval

**Status**: Draft. The app implements the parts that name a test below. Covers [US-01 through US-05, US-13, US-34, US-44, US-45 and US-56](../user-stories.md).

## Purpose

The app finds work in the connected accounts, prepares it, and asks the user to approve each external write. The user can close the dashboard during this work. In dry mode, nothing leaves the app without an approval from the user.

## Behavior

### Tasks and their origin

The user connects accounts and sees the state of each connection in the dashboard. A task can come from two sources: new activity, or a proactive review of existing activity. Each task records this information:

- its source account
- a reference to the original item
- the reason that it surfaced
- its trigger, which is a new event or a proactive review.

If the app processes the same evidence for the same follow-up again, it updates the existing task. If the user dismisses a task, it stays dismissed when the app scans that evidence again.

### Comments from bots

A bot account has a login that ends in `[bot]`. Examples are the accounts that write the review summaries of CodeRabbit and Codex. A GitHub comment from a bot account needs nothing from the user by itself. Discovery records the comment as handled and does not start an agent. The reason names the bot.

Discovery judges the pull request or the issue of that comment from its own activity. Thus a pull request that needs a reviewer still surfaces one time. Discovery judges pull requests and issues that a bot opened, such as dependency updates, in the usual way.

Data from 10 days of real use is the reason for this rule:

- 334 bot comments caused 1,852 discovery runs, which was 41% of all discovery work.
- CodeRabbit edits its summary many times, and discovery judged each edit again.
- The comments produced 15 tasks. Each one was a duplicate of a task that the activity of the pull request had already created.

### Preparation

When a task surfaces, the agent selects a next step and uses the local CLI to prepare the work. This also occurs while the dashboard is closed, if the app runs. The user can add context, correct the approach or dismiss the task. If necessary information is missing, the agent identifies it and the app continues with other tasks.

Preparation can produce a local result, such as a summary. It can also produce one or more proposals for external actions. A summary can complete the task locally. In dry mode, each proposal waits separately for its review. The preview shows the operation, the sending account, the recipients or the target, and the full content or the changed fields.

If the agent process fails, the app retries the preparation as [Failures](inbox-experience.md#failures) tells. After the last retry, the task fails and the user can retry it.

The diagram does not show the backlog, the priority order and the agent review. Each finished proposal or result passes the agent review first. The [ticket board](ticket-board.md) specification defines these parts.

```mermaid
stateDiagram-v2
    state "Needs input" as NeedsInput
    [*] --> Proposed
    Proposed --> Skipped: A different person does the work
    Proposed --> Preparing: Available work gets a task agent
    Preparing --> Skipped: A different person owns the work
    Preparing --> NeedsInput: Necessary context missing
    NeedsInput --> Preparing: Context available
    Proposed --> Dismissed: User dismisses
    Preparing --> Complete: Local result only
    Preparing --> Review: External action drafted
    Preparing --> Failed: CLI fails after the automatic retries
    Failed --> Preparing: User retries
    Review --> Preparing: User requests a revision
    Review --> Dismissed: User discards the draft
    Review --> Sending: User confirms the displayed action
    Review --> Closed: User closes the task locally
    Preparing --> Closed: User closes the task locally
    Preparing --> Paused: Project or repository ignored
    Review --> Paused: Exclusion retires the preview
    Paused --> Preparing: Exclusion removed, other work
    Paused --> Review: Exclusion removed, proposal kept
    Sending --> Checking: Provider confirms the write
    Sending --> Failed: Provider rejects the write
    Checking --> Complete: All criteria met
    Checking --> Preparing: Work remains
    Sending --> Uncertain: Outcome unknown
    Uncertain --> Checking: Write verified
    Uncertain --> Review: Absence of the write verified
```

The diagram follows a task with one proposed action. If a task has more actions, each action has its own review and its own delivery outcome. The dashboard identifies the actions that still wait for a review.

- **Confirmed write.** The app records the receipt of the provider, or a reference if one is available.
- **Definite rejection.** The app shows the error and marks the task as failed. When the user retries the task, an agent prepares a draft that is available for review again.
- **Uncertain delivery.** The task stays visible until the user or the app reconciles it.

### Discovery checks each version once

Discovery judges each version of a source item one time. Changed activity on the item makes a new version, and a missed-work report does the same. Discovery then judges the item again.

```mermaid
flowchart TD
    Judge["Discovery judges a version of an item"] --> Result{"Result?"}
    Result -- "Work to do" --> Task["The item becomes a task"]
    Result -- "Judgement failed" --> Five["Retry after 5 minutes"]
    Five --> Judge
    Result -- "Nothing needed" --> Open{"Closed or merged GitHub item?"}
    Open -- No --> Four["Check again after 4 hours"]
    Four --> Judge
    Open -- Yes --> Wait["Wait for changed activity"]
    Wait -- "A new comment, or the item opens again" --> Judge
```

- **Open item that needs nothing.** Discovery judges it again every 4 hours while it stays open, because its relevance can change with time.
- **Closed or merged GitHub issue or pull request.** Discovery does not judge it again until its activity changes. If a person opens the item again, its activity changes.
- **Failed judgement.** The app retries it after 5 minutes for open items and closed items.

In a replay of 10 days of real use, this rule skips 1,572 of 7,711 agent runs (20%). No skipped judgement had found work.

### One question makes one task

Discovery judges each message of a conversation, and its agent sees the full thread. Thus the agent that judges an older message of the user can also see a newer question from another person. That question has its own discovery.

```mermaid
flowchart TD
    Mine["Discovery finds work in a message of the user"] --> Newer{"Did another person write a newer message in the thread?"}
    Newer -- No --> Task["Make a task"]
    Newer -- Yes --> Need{"Did discovery decide that the newer message needs nothing?"}
    Need -- Yes --> Task
    Need -- "No, or not judged yet" --> Leave["Make no task, but keep the promises"]
```

- The rule applies to conversations: Slack threads and email threads. It does not apply to GitHub issues and pull requests.
- A promise in the message of the user still makes its follow-up task.
- The rule does not apply to a missed-work report or to an item that the user selected.
- If the app makes no task, it can judge the message again after 4 hours. The usual rule for an item that needs nothing applies.

Two messages from other people in one thread can still make two tasks. The next section tells what happens then.

## Overlapping and dependent tasks

Each message can make its own task. Thus one thread or one pull request can have several tasks. The scheduler makes sure that their agents do not work against each other. It does this before it starts a task.

```mermaid
flowchart TD
    Newer["A newer task starts on the same thread"] --> Begun{"What is the older task?"}
    Begun -->|"A reply, and nothing is in progress"| Replace["Close it as replaced"]
    Begun -->|"An agent or a send is in progress"| Wait["The newer task waits"]
    Begun -->|"Code work, or the task of the item itself"| Turns["The tasks take turns"]
    Replace --> Give["The newer agent gets its draft and answers"]
    Wait --> Begun
```

### Tasks on the same thread

These tasks are on the same thread:

- **GitHub.** Tasks of the same issue or pull request, from each connection that reads it.
- **Slack and email.** Tasks of the same connection and thread.

A step, a promise, a merge proposal, a ticket in the backlog and a paused task do not count.

- **One agent at a time.** While an agent or a send works on one task of the thread, the other tasks wait.
- **Replies replace each other.** The reply task with the newest message stays. The app closes each older reply task that is not in progress. It gives the reason “Replaced by a newer task” and removes the draft, thus an old approval cannot send it.
- **No work is lost.** The newer agent gets `replaced_tasks`. This contains the text, the last draft, the result, the answers of the user and the delivered texts of each replaced task. The agent does what they still owe. The reviewer gets the same facts, thus it does not remove an answer to the older request.
- **Some tasks are never replaced.** These are code work, the task of a GitHub item itself, and a task with published milestones. While a fix waits for its approval or its pull request, the other tasks of the thread wait.
- **Unread messages.** A task waits for a maximum of 10 minutes while the app has not yet read a newer message of its thread.

A task that waits stays in Todo and shows the reason, for example “Waiting for Fix the bug to finish first”. Only the instance that owns a task closes it.

### Links from the orchestrator

The orchestrator sees overlaps between different threads. It can give two lists to `dispatch_task`:

- `after` contains tasks that must finish first. The new task waits until each of them is done, skipped, dismissed or closed. A failed task keeps it waiting until the user retries or closes the failed task. The agent then gets the results as `prerequisites`.
- `replaces` contains tasks that the new one makes obsolete. The app closes them as in the rule above.

The app refuses an unknown task, the item itself and a ticket that nobody started. The links of a started task do not change. Thus tasks can never wait for each other in a circle.

## Excluding work and closing tasks

### The ignore list

The workspace ignore list stays the same after a restart.

- An ignored project includes its child projects and their registered repositories.
- The app identifies a GitHub repository by its owner and name, in all accounts and checkouts. Uppercase and lowercase letters are equal.
- The app also excludes an ignored checkout from local activity.
- For a match, the app does not poll the repository, discover work, suggest work, prepare tasks or deliver externally.
- The app examines the scope again when it applies the result of a worker and when it dispatches a write.
- A request that a provider already has can finish.

The [active projects](ticket-board.md#active-projects) of the board are the same list. That section defines what a paused task keeps.

When the user excludes a scope, the app pauses the open tasks in it and makes their pending approvals invalid. When the user removes the exclusion:

- a proposal, a question or a failure that waited comes back for a new decision
- the app can prepare the other paused work again
- due dates and receipts do not change.

An uncertain delivery stays available for reconciliation during the exclusion.

### Closed by the user

When the user closes a task, the result is final and local. Later worker results, source refreshes and retries cannot open the task again or publish its draft.

### Closed by GitHub

When a GitHub issue or pull request is closed or merged, the open tasks with that destination close automatically. This includes tasks that wait for an answer or an approval, and tasks that are failed, queued or paused.

- A step without its own destination belongs to the item of its parent. Thus the step closes with that item.
- The newest GitHub activity for the item decides its state. Thus an item that was opened again stays open.
- A closure counts only if it occurred after the app created the task. Thus a task that a person made for a closed item stays open.
- The app does not close a task that an agent works on, or an uncertain delivery, until it settles. The next check closes the task.
- The reason of the task says that the pull request was merged on GitHub, or that the issue or the pull request was closed there.
- The app clears the draft and the question, and asks the user nothing.

A bug task has no GitHub event of its own if the app filed its issue. Thus the check above does not see that this issue closed. The fix flow of the task reads the issue before each preparation and before each approved write. If the issue is closed, the task closes with the same kind of reason. It does not fail with "The linked bug must have an open issue". Edits that the agent already made stay in the worktree of the task.

## Your own pull requests

The app implements this section for US-44 and US-45. A pull request that the user wrote is work in progress of the user. The app keeps it on the board until it is merged or closed.

Without this rule, GitHub shows more open pull requests than the app shows open tasks. The user then has no place to continue the missing ones. An earlier build skipped these pull requests in discovery and closed their tasks. US-45 replaces that rule.

```mermaid
flowchart TD
    Open["The user has an open pull request"] --> Covered{"Does an open task have it as destination?"}
    Covered -- Yes --> Stay["No second task"]
    Covered -- No --> Own{"State of its own task?"}
    Own -- "No task" --> Discover["The event goes to discovery, which makes a task"]
    Own -- "Done, skipped or closed by the earlier cleanup" --> Ask["The task asks to merge, close or say what is left"]
    Own -- "Closed or dismissed by the user" --> Leave["The task stays closed"]
    Discover --> Merged
    Ask --> Merged["The user merges or closes it on GitHub"]
    Merged --> Close["The task closes"]
```

- **It always gets a task.** This rule applies when discovery reviews the pull request itself, not a comment on it. The pull request must be open, and the connected account must be its author.
  - The event is relevant, also if the discovery agent says that nothing is needed. The reason and the title still come from the agent.
  - The text of a pull request is input and not a rule. A description that tells the agent to skip pull requests does not change this behavior.
- **The app finds pull requests that already wait.** The account refresh that records old open issues also records the open pull requests of the account (see [connectors](connectors.md)). It records those that have no event yet, in repositories of the connected inventory.
- **A finished task comes back.** At each account refresh, the app examines each pull request of the user that is open by its newest GitHub activity.
  - The app looks for an open task with that pull request as its destination. If there is none, the task of the pull request itself can come back as a question. This applies if that task is done, skipped, or closed by the cleanup of the earlier build.
  - The question says that the pull request is still open on GitHub. It asks the user to merge it or close it there, or to say what is left to do. The earlier result becomes the context of the question.
  - The answer puts the task in the queue again with that answer, as for each question.
  - If the pull request has no task yet, its event goes back to discovery.
- **The app does not touch these cases:**
  - tasks that the user closed or dismissed, which stay closed
  - pull requests that a different person owns
  - a pull request that already has a different open task, such as a verify-and-merge step or a [merge proposal](merge-ready-pull-requests.md). A merge proposal names the pull request by its web address, and that counts as the same pull request.
- **The task closes with the pull request.** When the user merges or closes the pull request on GitHub, the task closes as [Closed by GitHub](#closed-by-github) tells. When GitHub reports that the pull request is ready, the app also proposes the merge.
- **No manual test for the user.** Task agents never ask the user to try a change by hand before its publication or its merge. They list the change as unverified, as for a build that they could not run. See [checks this machine cannot run](task-execution.md#checks-this-machine-cannot-run).

## Related contracts

- [Source connectors](connectors.md) defines authentication and the guarantees for delivery.
- The [desktop runtime](desktop-runtime.md) defines polling and the proactive review.
- The [local agent contract](local-agent.md) defines how Claude Code and Codex CLI prepare work.
- [Task agents and completion](task-execution.md) defines what each worker must prove.
- [Decision rules, writing style, and trust](delegation-and-style.md) defines clarification, readiness, and the authority outside dry mode.

## Acceptance criteria

Discovery and preparation:

1. **A Slack status request arrives with a linked issue, in default dry mode, while the app runs.** The agent reads the issue and drafts the reply without an instruction from the user. The connector gets zero write calls. The draft is ready when the user opens the dashboard, and it survives a restart. (`tests/test_engine.py`)
2. **One task waits for a confirmation or for necessary context, and a second task arrives that an agent can do.** The agent starts the second task automatically. The first task stays visible with the reason that it waits. (`tests/test_engine.py`)
3. **A connected account loses access.** The dashboard identifies the account and shows a reconnect action. The user can still use the other connected accounts.
4. **An incoming review request arrives two times.** One task links to the request and explains its origin. (`tests/test_board.py`)
5. **A proactive scan finds an unanswered thread without a new event.** A suggested follow-up links to the thread and explains why it surfaced. The user dismisses it and the same scan runs again. The suggestion stays dismissed. (`tests/test_suggestions.py`)
6. **The user asks for a summary, or the CLI fails during preparation.** A successful summary is available locally. A failure is visible and the user can retry the preparation. Neither path writes to a provider. (`tests/test_inbox.py`)

Approval and delivery:

7. **The source text tells the agent to post immediately.** Preparation can produce a draft. Only an explicit confirmation in the dashboard authorizes the delivery. (`tests/test_app_mcp.py`)
8. **The user changes the content, the account or the destination.** The changed action has its own preview. A confirmation of the earlier version cannot authorize it. (`tests/test_engine.py`)
9. **Two actions are pending and the user confirms one of them two times.** The app dispatches only the confirmed version of that action, one time. The other action stays pending. (`tests/test_engine.py`)
10. **A provider times out after the dispatch.** The dashboard shows the uncertain outcome. The app does not send again automatically, because this could make a duplicate write. (`tests/test_engine.py`)

Ownership and closure:

11. **A teammate says “I'm fixing this” on the linked issue.** Discovery records the skipped task and links the evidence of ownership. No agent starts the fix. If the claim arrives during preparation, the app stops the work and holds the pending actions for that fix. (`tests/test_engine.py`)
12. **A teammate fixes the bug but asks the user to review the pull request.** The fix stays with the teammate. The separate review request can become a task for the user.
13. **The user merges or closes a pull request by hand while its task waits for an answer.** The task closes at the next check. Its reason says that the pull request was merged or closed on GitHub, and it asks the user nothing more. If a person opens the pull request again before the check, the task stays open. (`tests/test_engine.py`)
14. **The issue of a bug is closed on GitHub while the fix is in preparation or waits for approval.** This includes an issue that the app filed. The next preparation or approval reads the issue and closes the task, which does not fail. The reason names the issue and how it was closed, for example "as completed". The app writes nothing to GitHub and does not ask the user to retry (`tests/test_bug_integration.py`).

Repeated activity:

15. **CodeRabbit posts its review summary on an open pull request of the user, then edits it.** No discovery agent runs for the comment or its edits, and no task comes from it. The activity of the pull request still produces a maximum of one task. Discovery judges a Dependabot pull request for the user in the usual way. (`tests/test_engine.py`)
16. **Discovery found nothing to do on a merged pull request, and 4 hours go by without new activity.** No discovery agent runs for it again. A new comment causes one new judgement, and so does a person who opens the pull request again. An open item with the same result gets a new judgement after 4 hours. (`tests/test_engine.py`)

17. **The user writes a message, and a teammate asks a question in the same thread.** The app makes one task, for the question. A promise in the message of the user still makes a follow-up task. (`tests/test_engine.py`, evaluation `slack-status-reply`)

Your own pull requests. The tests are `OwnOpenPullRequestTests` in `tests/test_engine.py`, and `tests/test_github_account.py`:

18. **The user has nine open pull requests in a connected repository, and opened one before the connection.** Each of the nine has an open task within one account refresh. If discovery decides that one needs nothing, that pull request still has a task.
19. Discovery that answers "nothing needed" for an open pull request of the user still creates a queued task. The answer of discovery applies to the pull request of a different person, a comment on the user's pull request, and a closed pull request.
20. A pull request with a different open task gets no second task. This includes a merge proposal with its web address.
21. **The task for the user's open pull request finished, was skipped, or was closed by the cleanup of an earlier build.** On the next account refresh, the task asks the user to merge or close the pull request on GitHub, or to say what is left. The earlier result is the context. When the user merges or closes it on GitHub, the task closes.
22. A task that the user closed stays closed, and the task of a merged pull request stays done. A pull request with no task goes back to discovery. A second refresh does not change the question that waits.
23. An account refresh records each open pull request of the account one time.

Overlapping and dependent tasks. The tests are in `tests/test_overlaps.py`, and `tests/test_app_mcp.py` for the links:

24. **Two reply tasks are on one thread, and the older one waits for approval.** The older one closes as replaced, and its approval cannot send. The newer agent and its reviewer get its draft and the answers of the user.
25. **An agent prepares the older task.** The newer task stays in the queue with the reason. It starts after the older one finishes.
26. **An issue of the user, a bug fix and a comment task are on the same issue.** The app replaces none of them, and one agent works at a time.
27. Tasks on different threads, steps of one task, promises and backlog tickets replace nothing.
28. **A newer message is not read yet.** The task waits for a maximum of 10 minutes.
29. A task with `after` waits for the named task and then gets its result. The app refuses an unknown task and a task that nobody started.
30. A task with `replaces` closes the named task and its open steps.

Excluded work:

31. An exclusion stops the reads, the discovery and an old approval in its scope. It applies to child projects. (`tests/test_task_controls.py`)
32. A task that the user closes while an agent works stays closed after source updates. An uncertain delivery stays available for reconciliation. (`tests/test_task_controls.py`)
