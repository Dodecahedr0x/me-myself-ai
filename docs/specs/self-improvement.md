# Testing and improving MeMyselfAI

**Status** — Implemented. Covers [US-19](../user-stories.md). The bug workflow is in [task agents and completion](task-execution.md). The checks on GitHub are in [fixture checks on pull requests](ci-fixture-checks.md).

## Purpose

The maintainer uses the app to test and improve the app. The maintainer can run the fixture checks of the installed app, or record a finding from a manual test. Each finding has one task, from its evidence through its GitHub issue, fix and pull request review.

```mermaid
flowchart TD
    Run[Run checks] --> Result{Did a check fail?}
    Result -->|no| Record[Record a local result with the skipped checks]
    Result -->|yes| Finding[Open a finding, or use the open one again]
    Manual[Report a finding] --> Finding
    Finding --> Issue[Approve and create the issue]
    Issue --> PR[Approve the fix, which publishes the branch and opens the pull request]
    PR --> Review[A new agent reviews the patch]
    Review --> Comment[Approve and submit the comment review]
    Comment --> Merge[The maintainer decides on the merge]
```

## Test runs

The controls are in **Settings → General → App testing**. **Run checks** starts a check run, and **Report a finding** records a manual finding.

A check run uses temporary data, simulated accounts and the fixtures of the bug workflow that the app contains. It records the outcome in Tasks. Each failed check opens a linked finding with the evidence to reproduce it. If the maintainer repeats a check, the app uses the outstanding finding again.

The result shows how many checks passed, how many were skipped and how many failed. It lists each skipped check with its test name and its reason. A skipped check never opens a finding.

A run error opens no finding, and the maintainer can retry the run. The message tells these causes apart:

- The test harness is missing, stops abnormally or gives output that the app cannot read.
- The run does not finish in its time limit, which is 120 seconds.

## Connection of the app repository

From App testing, the maintainer can connect only the app repository. This uses a GitHub CLI that is already signed in. The app makes sure that the login and the repository are correct before it saves the connection. If the workspace already covers this repository, the app uses the existing connection.

## Findings

Findings target the GitHub repository of MeMyselfAI. First, the app prepares an issue with the observed behavior. For this step, the app does not need a fix, a checkout or a model. To prepare code, the app needs a registered checkout that matches the repository.

The same task tracks these items:

- the issue
- the isolated fix branch
- the linked pull request
- the review of the pull request patch by a new agent.

The maintainer sees a comment review that is bound to the published revision, and can approve its exact text. The GitHub receipts give links to the issue, the pull request and the review.

## Approvals and failures

The issue, the fix with its pull request, and the review each go through the existing approval flow with versions. If the app restarts after the issue delivery, it resumes the same task.

| Condition | Result |
| --- | --- |
| The GitHub setup is missing | The finding stays available for a retry. |
| The patch is stale or incomplete | The app does not publish the review. |
| The outcome of a delivery is uncertain | The task waits until the maintainer reconciles it. |

The review is complete only when a comment review is delivered on the verified revision of the pull request. The maintainer decides if the pull request merges.

## Acceptance criteria

Each item names the test file that covers it. If an item names no test file, no fixture test covers it at this time.

1. A check that passes records a local result.
2. A failed check creates a finding with its test name and the steps to reproduce it. If the check runs again while the finding is open, the app uses the same task. (`tests/test_bug_integration.py`)
3. A manual finding gets an issue preview, also when the checkout has no commits. (`tests/test_bug_integration.py` covers an issue preview without a worktree.)
4. If the GitHub setup is missing, the finding stays available for a retry. (`tests/test_bug_integration.py`)
5. The issue, the fix with its pull request, and the review each go through the existing approval flow with versions. (`tests/test_bug_integration.py`)
6. After a restart that follows the issue delivery, the same task continues. (`tests/test_bug_integration.py`)
7. A stale or incomplete patch prevents the publication of the review. (`tests/test_bug_integration.py` covers a changed base.)
8. An uncertain delivery waits until the maintainer reconciles it. (`tests/test_engine.py` covers this for a reply.)
9. The review is complete only after the delivery of a comment review on the verified revision. The maintainer decides on the merge. (`tests/test_bug_integration.py`)
10. A run has one check that passes, one that is skipped and one that fails. The result shows 1 passed, 1 skipped and 1 failed, with the name and the reason of the skipped check. Only the failure opens a finding. (`tests/test_selfcheck_skips.py`)
11. If a run skips all its checks, the result gives each reason and opens no finding. It does not tell the maintainer to build the app again. (`tests/test_selfcheck_skips.py`)
12. A missing harness and a run that is too slow each give an error that the maintainer can retry. (`tests/test_selfcheck_skips.py`)
13. The app connects its own repository only after it makes sure that the login and the repository are correct. If a connection covers the repository, the app uses it. (`tests/test_github_account.py`)
