# Repository maintenance

**Status** — Implemented, except where [not implemented yet](#not-implemented-yet) says otherwise. Covers [US-40](../user-stories.md). Extends the [Hermes orchestrator](hermes-orchestrator.md) and the task types in [agents, capabilities and the app MCP server](agents-and-app-mcp.md#task-types).

## Intent

Connected repositories collect housekeeping. An issue stays open after a pull request fixed it, because the PR did not say "Fixes #12". A reviewed PR sits unmerged. The orchestrator finds this work in its sweep and dispatches it like any other task, so the user does not have to remember it.

```mermaid
flowchart LR
    Sweep[Orchestrator sweep] -->|Open issue with a merged PR, or approved PR| Dispatch[dispatch_task github_maintenance]
    Dispatch --> Agent[Fresh task agent]
    Agent -->|read_github| App[App reads GitHub]
    Agent -->|close_issue or merge_pull_request| Executor[Action executor]
    Executor -->|Checks again on GitHub| Checks{Still true?}
    Checks -->|No| Refused[Refused, nothing written]
    Checks -->|Yes, dry mode or no rule| Inbox[Review in inbox]
    Checks -->|Yes, rules allow| GitHub[Close issue or merge PR]
    Inbox -->|Approve this version| Executor
```

## Behavior

### Discovery

Each sweep tells Hermes to look through GitHub activity for two cases:

- an **open issue that a merged pull request already solved**, and
- an **open pull request with an approving review** and no outstanding change request.

Hermes dispatches each one with type `github_maintenance`, bound to the issue or PR activity item. GitHub items returned by `search_activity` and `read_item` include `repository`, `number`, `state`, `is_pull_request` and `merged`, so Hermes can tell these cases apart. When unsure, it dispatches anyway, and the task agent skips the item if nothing needs doing. Deduplication and the daily safety limit apply as for every dispatched task.

### The task agent

A `github_maintenance` agent can read its own item, call `read_github`, and use two action tools. It has no other write tool.

- **`read_github`** returns the task's issue or PR as GitHub has it now. For an issue: state, title, body, and the pull requests that reference it, with their state and whether they merged. For a pull request: state, draft, mergeability, head commit, the latest review from each reviewer, and the issues it references. With a `number`, it reads another issue or PR in the same repository. Reads use the app's GitHub credential. The agent never sees it.
- **`close_issue`** takes `issue`, `pull` and `text`. One of the two numbers must be the task's own item. The text is posted as a comment before the issue closes, and it should name the pull request.
- **`merge_pull_request`** takes `sha`, `method` (`merge`, `squash` or `rebase`, default `squash`) and `text`, which says why the PR is ready. It merges only the task's own PR.

The agent decides whether the PR really solves the issue, by reading both. A PR that only mentions an issue in passing is not a fix. When nothing needs doing, it calls `skip_task` with the reason.

### What the app checks

The app checks the facts again when the agent proposes the action and again just before writing. A failed check refuses the action and writes nothing.

| Action | Checks |
| --- | --- |
| Close issue | The issue is open and is not a PR. The PR is in the same repository and merged. The PR references the issue: its title or body contains `#<issue>` or the issue's URL, or the issue's timeline has a cross-reference from that PR. |
| Merge PR | The PR is open, not a draft, and its head is still the proposed `sha`. GitHub reports it mergeable with state `clean`, so required checks and branch protection pass. The latest review of at least one reviewer approves that exact commit, and no reviewer's latest review requests changes. |

The repository is always the one the task's GitHub connection is configured for. The executor confirms that the connected account is still the account shown in the preview.

### Authority

These are external writes, so the [dry-mode contract](delegation-and-style.md) applies. In dry mode, or without an authorizing rule, the action becomes a review card. It shows the account, the destination (`owner/repo#12`) and the exact change: the closing comment, or the merge method, commit and reason. Approval covers that one version. If the PR gains a commit after the preview, the merge is refused and the agent can propose again.

Outside dry mode, a task runs without review only when the project has an `auto` rule for `maintenance` and for the operation itself, `close issue` or `merge pull request`. Merging and closing can therefore be handed off separately.

Item ownership applies. An issue or PR assigned only to other people cannot be dispatched, and the executor refuses to act on it.

### Outcomes

- **Close issue** posts the comment, then closes the issue with reason `completed`. The receipt is the issue URL. If the comment posts but closing fails, the outcome is `uncertain` and the user records what happened, as for any send.
- **Merge PR** calls GitHub's merge endpoint with the approved `sha`. GitHub then refuses the merge if the head moved. The receipt is the merge commit. A refusal before any write marks the task failed with GitHub's reason.
- Either way the task is done after one action. The issue and PR events that follow close any other open tasks on them, as in the [task workflow](task-workflow.md).

## Acceptance criteria

All verified with fixture GitHub responses in `tests/test_maintenance.py`. No provider is written to.

1. The orchestrator's sweep prompt names `github_maintenance` and both cases. `dispatch_task` accepts the type, and the task gets only `read_github`, `close_issue` and `merge_pull_request` besides the common tools.
2. `read_github` on an issue lists a merged PR that references it, and on a PR lists its latest reviews and mergeability.
3. In dry mode, `close_issue` with a merged PR that references the issue returns `pending_review`. Nothing is written until the user approves that version. Approving posts one comment and one close.
4. `close_issue` is refused when the PR is not merged, is in another repository, does not reference the issue, or when neither number is the task's item. Nothing is written.
5. `merge_pull_request` is refused for a draft, an unapproved PR, a PR whose latest review from someone requests changes, a non-`clean` merge state, or a head that differs from `sha`.
6. With dry mode off and `auto` rules for `maintenance` and `merge pull request`, an approved PR merges once without review. With only `maintenance` allowed it waits for review.
7. A head that moves between approval and delivery fails the delivery, and nothing merges.
8. An orchestrator session cannot call `close_issue`, `merge_pull_request` or `read_github`. Another task type's agent does not see them.

## Not implemented yet

- One task closes at most one issue. A merged PR that solves three issues needs three tasks, one per issue item. Hermes can dispatch them only for issues that have activity in the app.
- Closing stale or duplicate issues, deleting merged branches and updating PR branches are out of scope for now.
- The merge method is the agent's choice. A per-repository default from the repository settings is not read.
