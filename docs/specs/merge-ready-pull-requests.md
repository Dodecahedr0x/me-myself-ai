# Merging ready pull requests

**Status** — Implemented. Covers [US-43](../user-stories.md). Extends [connected accounts](connectors.md) and the [task workflow](task-workflow.md). Delivery keeps the guarantees in [decision rules](delegation-and-style.md) and the [dry-mode contract](../../AGENTS.md).

## Purpose

Pull requests that the user can merge often stay open. Examples are the fix branches of the user, or the change of a colleague that the user already approved. The app finds these pull requests and proposes the merge as an action. In dry mode, the user approves the merge in the inbox. When dry mode is off, the app merges on its own.

```mermaid
flowchart TD
    Sync[Repository sync] --> Search[Search for open pull requests]
    Search --> Ready{Does GitHub report the pull request ready?}
    Ready -->|no| None[No proposal, or the open task closes]
    Ready -->|not calculated yet| Wait[No change until the next sync]
    Ready -->|yes| Task[Merge task with a pinned commit]
    Task --> Auto{Is dry mode off and is the merge automatic?}
    Auto -->|no| Inbox[The user approves in the inbox]
    Auto -->|yes| Check[The app examines the pull request again]
    Inbox --> Check
    Check -->|different| Failed[Task fails. Nothing merged.]
    Check -->|same| Merge[GitHub merges the pinned commit]
```

## Which pull requests

Each repository sync of a GitHub account searches GitHub. A sync runs at least every 15 minutes. The search finds open pull requests that are not drafts and that the account wrote or reviewed.

A pull request becomes a merge task when all of these conditions are true:

- Its repository is connected through that account and is not on the ignore list.
- The account can push to the repository.
- The account wrote the pull request, or the most recent review of the account approves its current head commit.
- GitHub reports that the pull request is mergeable and that it satisfies each requirement. That is, `mergeable_state` is `clean` or `has_hooks`.

The app never proposes the pull request of another person if the user did not approve it. These conditions also prevent a proposal:

- conflicts
- required checks that failed or are pending
- missing required reviews
- a branch that is behind its base.

The app starts no agent. The checks are deterministic. The app makes them with the GitHub sign-in of the account.

## The proposed action

Each pull request has one task. The key of the task is the repository connection and the number of the pull request. The kind of the task is `merge`.

| Field | Value |
| --- | --- |
| Account | The GitHub login that merges |
| Destination | The URL of the pull request |
| Change | “Merge pull request #N “title” into base at commit abc1234 as a merge commit” (or `squashed`, or `rebased`) |

The merge method is the first one that the repository accepts, in this sequence: merge commit, squash, rebase. The proposal pins the head commit, thus GitHub merges only that exact commit.

## Review and autonomy

- **Dry mode**: the task waits in the inbox for approval, as each repository write does. The approval applies to that version. A new commit on the pull request replaces the proposal with a new version, and that version needs a new approval.
- **Dry mode off**: the task merges on its own. A project can still ask for review if its `merge` rule is set to review.

Without a `merge` rule, merges are automatic when dry mode is off. The other kinds still use review as the default.

One switch in **Settings → Trust** controls the default for merges when dry mode is off. If the switch is off, ready merges also wait for approval. See [Dry mode](simpler-workspace.md#dry-mode).

## Delivery

Immediately before the merge, the app makes sure that these facts are still true:

- The signed-in account is the account that the proposal shows.
- The pull request is open at the pinned commit.
- The pull request is mergeable.

If one of them is not true, the task fails and the app writes nothing. The merge call contains the pinned commit. Thus GitHub refuses the merge if the branch moved after the check.

```mermaid
sequenceDiagram
    participant App
    participant GitHub
    App->>GitHub: Read the account and the pull request
    GitHub-->>App: Account, head commit and state
    App->>GitHub: Merge the pinned commit
    alt Merged
        GitHub-->>App: Merge commit
        App->>App: Record the receipt
    else HTTP 405, 409 or 422
        GitHub-->>App: Refused
        App->>App: The task fails. Nothing merged.
    else Any other error
        App->>App: The task becomes uncertain
    end
```

If GitHub refuses the merge (HTTP 405, 409 or 422), nothing merged. After any other error, the task stays "uncertain" until the user confirms if the pull request merged. The app never retries such a task on its own.

## Keeping proposals current

On each sync, the app examines each pending merge task again. A pending task waits for review, failed, or is in the queue.

```mermaid
stateDiagram-v2
    [*] --> Pending: The pull request is ready
    Pending --> Pending: New head commit, new version
    Pending --> Closed: Merged, closed or not mergeable
    Closed --> Pending: Ready again, new version
    Pending --> Dismissed: The user dismisses or closes the task
    Pending --> Done: The app merged it
    Dismissed --> [*]
    Done --> [*]
```

- If the pull request is merged or closed on GitHub, or is not mergeable now, the task closes with the reason. If the pull request becomes ready again, the same task opens again with a new version.
- If there is a new head commit, the app writes the proposal again at the new commit, as a new version.
- If GitHub still calculates the mergeability, nothing changes until the next sync.

If the user dismissed or closed a merge task, it stays that way. When the user retries a failed merge task, the app examines the pull request again. It does not start an agent.

## Acceptance criteria

The fixtures in `tests/test_merge_pulls.py` cover these items:

1. The account wrote a clean pull request in a connected repository that it can push to. The app creates one merge task with the account, the URL of the pull request and the pinned commit. A second sync creates no duplicate.
2. The app proposes the pull request of another person only when the latest review of the account approves the current head commit.
3. A pull request with conflicts, a blocked state, no push permission, draft status or an unconnected repository creates no task.
4. In dry mode, the task waits for review. With dry mode off and no `merge` rule, it merges once. A `merge` rule set to review keeps it in review.
5. Delivery refuses to merge when the head commit or the account changed. It sends the pinned commit to GitHub.
6. If a pull request is merged elsewhere, its pending task closes. A new head commit replaces the proposal with a new version.
7. A dismissed merge task stays dismissed on the next sync.

## Not implemented

The review card shows the change as plain text. There is no special layout for merges yet.
