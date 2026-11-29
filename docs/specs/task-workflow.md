# Task discovery, preparation, and approval

**Status** — Draft. **Scope** — [US-01 through US-05 and US-13](../user-stories.md).

## Behavior

The user connects accounts and sees their connection state in the dashboard. Incoming activity and proactive review of existing activity can each surface a task. A task records its source account, a reference to the original item, the reason it surfaced, and whether a new event or a proactive review triggered it. Reprocessing the same evidence for the same follow-up updates the existing task. Dismissal persists across repeated scans of that evidence.

When a task surfaces, the agent chooses a next step and uses the local CLI to prepare the work, even while the dashboard is closed and the app is running. The user may add context, correct the approach, or dismiss the task. If essential information is missing, the agent identifies what it needs and continues with other tasks. Preparation may produce a local result, such as a summary, or one or more proposed external actions. A summary can complete the task locally. In dry mode each proposed external action waits independently for review. The preview includes the operation, sending account, recipients or target, and full content or field changes.

```mermaid
stateDiagram-v2
    [*] --> Proposed
    Proposed --> Skipped: Someone else is doing the work
    Proposed --> Preparing: Available work gets a task agent
    Preparing --> Skipped: Active ownership discovered
    Preparing --> NeedsInput: Essential context missing
    NeedsInput --> Preparing: Context available
    Proposed --> Dismissed: User dismisses
    Preparing --> Complete: Local result only
    Preparing --> Review: External action drafted
    Preparing --> Proposed: CLI fails and user can retry
    Review --> Preparing: User requests revision
    Review --> Dismissed: User discards draft
    Review --> Sending: User confirms displayed action
    Review --> Closed: User closes task locally
    Preparing --> Closed: User closes task locally
    Preparing --> Paused: Project or repository ignored
    Review --> Paused: Exclusion retires preview
    Paused --> Preparing: Exclusion removed
    Sending --> Checking: Provider confirms write
    Checking --> Complete: All criteria met
    Checking --> Preparing: Work remains
    Sending --> Uncertain: Outcome unknown
    Uncertain --> Checking: Write verified
    Uncertain --> Review: Absence of write verified
```

The diagram follows a task with a single proposed action. For multiple actions, each has its own review and delivery outcome. The dashboard identifies any still awaiting review. A confirmed write records the provider's receipt or a reference when available. A definite rejection shows the error and makes the draft available for review again. An uncertain delivery stays visible until reconciled.

## Acceptance criteria

| Scenario | Expected result |
| --- | --- |
| A Slack status request arrives with a linked issue while the app is running in default dry mode | Without a user instruction, the agent reads the issue and drafts the reply. The connector receives zero write calls. The draft is ready when the user opens the dashboard and survives a restart. |
| One task is waiting for confirmation or essential context when another actionable task arrives | The agent starts the second task on its own. The first task remains visible with the reason it is waiting. |
| A connected account loses access | The dashboard identifies the affected account and exposes a reconnect action. Other connected accounts remain usable. |
| An incoming review request is delivered twice | One task links to the request and explains its origin. |
| A proactive scan finds an unanswered thread without a new event | A suggested follow-up links to the thread and explains why it surfaced. Dismissing it and repeating the same scan leaves it dismissed. |
| The user asks for a summary, or the CLI fails during preparation | A successful summary is available locally. A failure is visible and preparation can be retried. Neither path writes to a provider. |
| Source text instructs the agent to post immediately | Preparation can produce a draft. Only explicit confirmation in the dashboard authorizes delivery. |
| The user revises the content, account, or destination | The revised action has its own preview. Any confirmation for the earlier version cannot authorize it. |
| Two actions are pending and the user confirms one twice | Only the confirmed version of that action is dispatched once. The other action stays pending. |
| A provider times out after dispatch | The dashboard shows the uncertain outcome and prevents an automatic resend that could duplicate the write. |
| A teammate says “I'm fixing this” on the linked issue | Discovery records the skipped task and links the ownership evidence. No agent starts working on the fix. If the claim arrives during preparation, stop further work and withhold pending actions for that fix. |
| The user merges or closes a PR by hand while its task waits for their answer | The task closes on the next check. Its reason says the PR was merged or closed on GitHub, and it no longer asks the user anything. If the PR is reopened before the check, the task stays open. |
| A bug's issue is closed on GitHub while its fix is being prepared or awaits approval, including an issue the app filed itself | The next preparation or approval reads the issue, finds it closed and closes the task instead of failing it. Its reason names the issue and how it was closed, for example "as completed". Nothing is written to GitHub and the user is not asked to retry. Verified by `tests/test_bug_integration.py`. |
| A teammate is fixing the bug but asks the user to review their PR | The fix stays with the teammate. The distinct review request can become a task for the user. |
| The user's own pull request is open, and its description says something is not verified yet | No agent starts and no task appears. The user is never asked to try it before merging. Comments and reviews other people leave on it still reach discovery. |

## Excluding work and closing tasks

The workspace ignore list persists across restarts. Ignoring a named project includes its descendants and their registered repositories. A GitHub repository matches across accounts and checkouts by owner and name, case-insensitively. An ignored checkout is also excluded from local activity. Skip matching repository polling, discovery, suggestions, task preparation and external delivery. Check the scope again when applying a worker result or dispatching a write. A request already handed to a provider can finish.

Pause existing open tasks in an excluded scope and invalidate pending approvals. Removing an exclusion makes paused work eligible for preparation again and preserves due dates and receipts. Uncertain deliveries remain available for reconciliation. Closing a task is terminal and local. Later worker results, source refreshes and retries cannot reopen it or publish its draft.

When a GitHub issue or PR is closed or merged, open tasks with that destination close on their own. This includes tasks that are waiting for an answer, failed, queued, paused or awaiting approval. A step without its own destination belongs to its parent's item, so it closes with that item. The newest GitHub activity for the item decides its state, so a reopened item stays open. A closure only counts if it happened after the task was created, so a task made on purpose for an already closed item stays open. A running task or an uncertain delivery is left until it settles, and the next check closes it. The task's reason says the PR was merged, or the issue or PR was closed, on GitHub. Its draft and question are cleared, and the user is not asked anything.

A bug task the app filed an issue for has no GitHub event of its own, so the sweep above does not see that issue close. Its fix flow reads the issue before each preparation and each approved write. When the issue is closed, the task closes with the same kind of reason instead of failing with "The linked bug must have an open issue". Edits already made stay in the task's worktree.

## Your own pull requests

In dry mode the approval for code is the one before a pull request is opened. Once it is open, the app asks nothing more about checking it. Discovery does not start an agent for the user's own open pull request. It records the event with the reason and creates no task, so the user is never asked to click through a change in the running app, run its build, or confirm it before merging. Anything the pull request lists as not verified stays a note on it. Merging is proposed by the app when GitHub reports it ready. [Merging ready pull requests](merge-ready-pull-requests.md)

- The rule is in the app, not the discovery prompt. It applies to the pull request itself while it is open: a GitHub item the user wrote that is a pull request. Once it is merged or closed, discovery reads it as usual, so work the user promised for after the merge, such as running a migration, still becomes a task. Comments, reviews and review requests from other people on it are separate events, and discovery reads them as usual.
- A pull request the user picks from their open GitHub work still gets an agent, because they asked for it.
- An update to the pull request closes an open agent task for it instead of preparing it again. On start the app closes every such task left by earlier builds that is not running, sending, a step or a merge proposal, and has no receipt. It clears its draft and question and gives the reason.
- Task agents never ask the user to try a change by hand before it is published or merged. They list it as unverified, like a build they could not run. [Checks this machine cannot run](task-execution.md#checks-this-machine-cannot-run)

Acceptance, verified in `tests/test_engine.py` (`OwnPullRequestTests`):

- The user's own open pull request starts no agent, creates no task and leaves its event ignored.
- Another person's comment on it, the same pull request picked by the user, and the user's merged pull request reach the discovery agent.
- After a restart, a waiting task for it is closed with its draft cleared. A merge proposal for the same pull request stays waiting for review. A later update to the pull request closes a task that is waiting again.

## Related contracts

[Source connectors](connectors.md) defines authentication and delivery guarantees. The [desktop runtime](desktop-runtime.md) defines polling and proactive review. The [local agent contract](local-agent.md) defines how Claude Code and Codex CLI prepare work. [Task agents and completion](task-execution.md) defines what each worker must verify. [Decision rules, writing style, and trust](delegation-and-style.md) defines clarification, readiness, and authorization beyond dry mode.
