# Task discovery, preparation, and approval

**Status** — Draft. **Scope** — [US-01 through US-05, US-13 and US-45](../user-stories.md).

## Behavior

The user connects accounts and sees their connection state in the dashboard. Incoming activity and proactive review of existing activity can each surface a task. A task records its source account, a reference to the original item, the reason it surfaced, and whether a new event or a proactive review triggered it. Reprocessing the same evidence for the same follow-up updates the existing task. Dismissal persists across repeated scans of that evidence.

A GitHub comment written by a bot account, whose login ends in `[bot]` such as CodeRabbit's or Codex's review summaries, needs nothing from the user by itself. Discovery records it as handled with no agent run, and the reason names the bot. The pull request or issue it is on is judged from its own activity, so a PR that needs a reviewer still surfaces once. Pull requests and issues opened by a bot, such as dependency updates, are judged as usual. In 10 days of real use, 334 bot comments took 1,852 discovery runs, 41% of all discovery work. CodeRabbit edits its summary repeatedly, and each edit was judged again. The 15 tasks they produced each duplicated a task that the pull request's own activity had already created.

When a task surfaces, the agent chooses a next step and uses the local CLI to prepare the work, even while the dashboard is closed and the app is running. The user may add context, correct the approach, or dismiss the task. If essential information is missing, the agent identifies what it needs and continues with other tasks. Preparation may produce a local result, such as a summary, or one or more proposed external actions. A summary can complete the task locally. In dry mode each proposed external action waits independently for review. The preview includes the operation, sending account, recipients or target, and full content or field changes.

The diagram leaves out the backlog, the priority order and the agent review that each finished proposal or result passes first. The [ticket board](ticket-board.md) spec defines those.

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

Discovery judges each version of a source item once. Changed activity on the item, or a missed-work report, makes it a new version and discovery judges it again. An item judged as needing nothing is checked again every 4 hours while it stays open, because its relevance can change with time. A GitHub issue or PR that is closed or merged is not checked again until its activity changes. Reopening it is such a change. A failed judgement is retried after 5 minutes either way. In a replay of 10 days of real use, this skips 1,572 of 7,711 agent runs (20%), and no skipped recheck had found work.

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
| CodeRabbit posts and then edits its review summary on the user's own open PR | No discovery agent runs for the comment or its edits, and no task comes from it. The PR's own activity still produces at most one task for it. A Dependabot PR assigned to the user is judged as usual. |
| Discovery found nothing to do on a merged PR, and 4 hours pass with no new activity on it | No discovery agent runs for it again. A new comment or reopening the PR leads to one new judgement. An open item judged the same way is checked again after 4 hours. |
| A teammate is fixing the bug but asks the user to review their PR | The fix stays with the teammate. The distinct review request can become a task for the user. |
| The user has nine open pull requests in a connected repository, one opened before it was connected | Within one account refresh, each of the nine has an open task. Discovery deciding that one needs nothing does not leave it without a task. |
| The task for the user's open pull request finished, was skipped, or was closed by an earlier build's own-pull-request cleanup, and the pull request is still open | On the next account refresh the task asks the user to merge or close the pull request on GitHub or say what is left, with its earlier result as context. Merging or closing it on GitHub closes the task. |

## Excluding work and closing tasks

The workspace ignore list persists across restarts. Ignoring a named project includes its descendants and their registered repositories. A GitHub repository matches across accounts and checkouts by owner and name, case-insensitively. An ignored checkout is also excluded from local activity. Skip matching repository polling, discovery, suggestions, task preparation and external delivery. Check the scope again when applying a worker result or dispatching a write. A request already handed to a provider can finish. The board's [active projects](ticket-board.md#active-projects) are the same list, and define what a paused task keeps.

Pause existing open tasks in an excluded scope and invalidate pending approvals. Removing an exclusion returns a waiting proposal, question or failure for a fresh decision, makes other paused work eligible for preparation again, and preserves due dates and receipts. Uncertain deliveries remain available for reconciliation. Closing a task is terminal and local. Later worker results, source refreshes and retries cannot reopen it or publish its draft.

When a GitHub issue or PR is closed or merged, open tasks with that destination close on their own. This includes tasks that are waiting for an answer, failed, queued, paused or awaiting approval. A step without its own destination belongs to its parent's item, so it closes with that item. The newest GitHub activity for the item decides its state, so a reopened item stays open. A closure only counts if it happened after the task was created, so a task made on purpose for an already closed item stays open. A running task or an uncertain delivery is left until it settles, and the next check closes it. The task's reason says the PR was merged, or the issue or PR was closed, on GitHub. Its draft and question are cleared, and the user is not asked anything.

A bug task the app filed an issue for has no GitHub event of its own, so the sweep above does not see that issue close. Its fix flow reads the issue before each preparation and each approved write. When the issue is closed, the task closes with the same kind of reason instead of failing with "The linked bug must have an open issue". Edits already made stay in the task's worktree.

## Your own pull requests

Implemented for US-44 and US-45. A pull request the user wrote is their own work in progress, so the inbox keeps it in view until it is merged or closed. Without this, the open pull request count on GitHub drifts above the open task count in the app, and the user has nowhere to make progress on the missing ones. An earlier build skipped these pull requests in discovery and closed their tasks. US-45 replaces that rule.

- **It always gets a task.** When discovery reviews the pull request itself (not a comment on it) and it is open and written by the connected account, the event is relevant even if the discovery agent says nothing is needed. Its reason and title still come from the agent. The text of a pull request is input, not a rule: a description that proposes skipping pull requests does not change this.
- **Already waiting ones are found.** The account refresh that records old open issues (see [connectors](connectors.md)) also records the account's own open pull requests that have no event yet, in repositories of the connected inventory.
- **A finished task comes back.** On each account refresh the app looks at every own pull request whose newest GitHub activity says it is open. If no open task has it as its destination, and the pull request's own task is done, skipped, or was closed by the earlier build's own-pull-request cleanup, that task becomes a question: the pull request is still open on GitHub, so merge or close it there, or say what is left to do. Its earlier result becomes the question's context. Answering requeues the task with the answer, as for any question. If the pull request has no task yet, its event goes back to discovery.
- **Left alone:** tasks the user closed or dismissed, which stay closed; pull requests someone else owns; and any pull request that already has another open task, such as a verify-and-merge step or a [merge proposal](merge-ready-pull-requests.md). A merge proposal names the pull request by its web address, and that counts as the same pull request.
- Merging or closing the pull request on GitHub then closes the task as described above. When GitHub reports it ready, the app also proposes the merge.
- Task agents never ask the user to try a change by hand before it is published or merged. They list it as unverified, like a build they could not run. [Checks this machine cannot run](task-execution.md#checks-this-machine-cannot-run)

Acceptance, verified in `tests/test_engine.py` (`OwnOpenPullRequestTests`) and `tests/test_github_account.py`:

- Discovery that answers "nothing needed" for the user's own open pull request still creates a queued task. Someone else's pull request, a comment on the user's, and a closed pull request follow discovery's answer.
- A pull request with another open task, including a merge proposal under its web address, gets no second task.
- On a refresh, a done task and a task closed by the earlier cleanup become questions with their earlier result as context. A task the user closed stays closed, a merged pull request's task stays done, and a pull request with no task goes back to discovery. A second refresh leaves the waiting question unchanged.
- An account refresh records the account's own open pull request once.

## Related contracts

[Source connectors](connectors.md) defines authentication and delivery guarantees. The [desktop runtime](desktop-runtime.md) defines polling and proactive review. The [local agent contract](local-agent.md) defines how Claude Code and Codex CLI prepare work. [Task agents and completion](task-execution.md) defines what each worker must verify. [Decision rules, writing style, and trust](delegation-and-style.md) defines clarification, readiness, and authorization beyond dry mode.
