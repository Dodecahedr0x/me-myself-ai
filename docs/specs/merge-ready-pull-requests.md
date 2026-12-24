# Merging ready pull requests

**Status** — Implemented. Covers [US-43](../user-stories.md). Extends [connected accounts](connectors.md) and the [task workflow](task-workflow.md). Delivery keeps the guarantees in [decision rules](delegation-and-style.md) and the [dry-mode contract](../../AGENTS.md).

## Intent

Pull requests the user could merge often sit open: their own fix branches, or a colleague's change they already approved. The app finds them and proposes the merge as an action. In dry mode the user approves it in the inbox. Outside dry mode it merges on its own.

## Which pull requests

Every repository sync of a GitHub account (at least every 15 minutes) searches GitHub for open, non-draft pull requests the account wrote or reviewed. A pull request becomes a merge task when all of these hold:

- Its repository is connected through that account and not on the ignore list.
- The account can push to the repository.
- The account wrote it, or the account's most recent review approves its current head commit. Another person's pull request the user never approved is never proposed.
- GitHub reports it mergeable with every requirement met: `mergeable_state` is `clean` or `has_hooks`. Conflicts, failing or pending required checks, missing required reviews and a base it is behind all keep it out.

No agent is started. The checks are deterministic, made by the app with the account's own GitHub sign-in.

## The proposed action

One task per pull request, keyed by the repository connection and the PR number. The task's kind is `merge`.

| Field | Value |
| --- | --- |
| Account | The GitHub login that merges |
| Destination | The pull request's URL |
| Change | "Merge pull request #N “title” into base at commit abc1234 as a merge commit" (or squash, or rebase) |

The merge method is the first the repository allows, in the order merge commit, squash, rebase. The head commit is pinned: GitHub merges only that exact commit.

## Review and autonomy

- **Dry mode**: the task waits in the inbox for approval, like any repository write. Approval applies to that version: a new commit on the pull request replaces the proposal with a fresh version that needs approval again.
- **Dry mode off**: the task merges on its own. A project can still require review by setting its `merge` rule to review. Without a `merge` rule, merges are automatic outside dry mode. Other kinds keep defaulting to review.

## Delivery

Right before merging, the app checks again that the signed-in account is the one shown, the pull request is still open at the pinned commit, and it is still mergeable. Any mismatch fails the task without writing. The merge call carries the pinned commit, so GitHub refuses it if the branch moved in between. A refusal (HTTP 405, 409 or 422) means nothing merged. Any other error leaves the task "uncertain" until the user confirms whether it merged; it is never retried on its own.

## Keeping proposals current

On each sync, a pending merge task (waiting for review, failed or queued) is checked again:

- Merged or closed on GitHub, or no longer mergeable: the task closes with the reason. If the pull request becomes ready again, the same task reopens with a fresh version.
- A new head commit: the proposal is rewritten at the new commit, as a new version.
- GitHub is still calculating mergeability: nothing changes until the next sync.

A merge task the user dismissed or closed stays that way. Retrying a failed merge task checks the pull request again rather than starting an agent.

## Acceptance criteria

Verified with fixtures in `tests/test_merge_pulls.py`:

- A clean pull request the account wrote, in a connected repository it can push to, creates one merge task with account, PR URL and the pinned commit. A second sync creates no duplicate.
- Another person's pull request is proposed only when the account's latest review approves the current head commit.
- A pull request with conflicts, a blocked state, no push permission, draft status or an unconnected repository creates no task.
- In dry mode the task waits for review. With dry mode off and no `merge` rule, it merges once. A `merge` rule set to review keeps it waiting.
- Delivery refuses to merge when the head commit or account changed, and sends the pinned commit to GitHub.
- A pull request merged elsewhere closes its pending task. A new head commit replaces the proposal with a new version.
- A dismissed merge task stays dismissed on the next sync.

The review card shows the change as plain text. A dedicated layout for merges is not built yet.
