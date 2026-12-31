# Task agents and completion

**Status** — Implemented. Covers [US-07, US-08 and US-09](../user-stories.md). The repository rules also cover US-17 and US-39. The rules for checks on other machines also cover US-26.

## Purpose

Each task gets its own agent, and each coding task gets its own private copy of the code. The user sees if a task got its actual outcome, not only if an agent stopped. The user does not run builds for the app, and does not track branches or pull requests for it.

## Task flow

```mermaid
flowchart TD
    Ready[Task is ready] --> Repo{Does the task need code?}
    Repo -->|no| Agent[A new agent prepares the task]
    Repo -->|yes| Checkout[The app selects one checkout]
    Checkout -->|more than one fits| Ask[A decision agent asks the user]
    Ask --> Checkout
    Checkout --> Tree[The app makes or reopens the worktree]
    Tree --> Agent
    Agent -->|question| User[The user answers]
    User --> Agent
    Agent -->|result or proposal| Review[A reviewer agent checks it]
    Review -->|required changes| Agent
    Review -->|proposal passed| Send[Approval and external write]
    Review -->|local result passed| Done[Task is complete]
    Send --> Evidence{Is all the evidence there?}
    Evidence -->|no| Agent
    Evidence -->|yes| Done
```

## One agent per task

When a task becomes actionable, the app starts a new agent through the local AI CLI. The agent receives these items:

- the project of the task
- the source references
- the instructions
- the decision rules that apply
- the completion criteria.

The progress belongs to the task, thus it stays when a CLI stops. On a retry, the app restores that progress. It examines the existing receipts before the work continues. Two workers must never dispatch the same task action at the same time.

Each coding task gets a worktree. The worktree is a private clone of the selected checkout, and it starts where the [task start point](#task-start-point) says. Its branch, Git objects and working files are together in the app storage. A retry opens the same worktree again, also if the source folder moved.

Earlier builds used linked worktrees. The app migrates a linked worktree when a task uses it, and keeps its revision and its local edits.

A task can run local commands in its worktree. It can use their exit status and output as completion evidence. Some existing tasks wait for the user to run commands. A permission error in the Git preparation blocks other existing tasks. Each of these tasks gets one new preparation run.

### Task start point

The worktree of a task starts from the code that the task is about. It does not start from the branch that the folder of the user is on at that time.

```mermaid
flowchart TD
    New[New worktree] --> Pull{Does the task work on one pull request?}
    Pull -->|yes| Head[Fetch the head of the pull request]
    Pull -->|no| Default[Fetch the default branch of the origin]
    Head -->|fetched| Start[Start there]
    Head -->|fetch failed| Default
    Default -->|fetched| Start
    Default -->|fetch failed| Local[Use the copy of the default branch in the folder]
    Local -->|found| Start
    Local -->|not found| Last[Start at the HEAD of the folder]
```

- **Pull request work** starts at the head of the pull request, `refs/pull/<n>/head`. The app fetches it from the origin of the folder.
- **Other work** starts at the current default branch of the origin. This includes GitHub issues and bug fixes. The bug workflow examines that revision before it publishes a fix.
- **An offline or refused fetch** uses the `origin/HEAD` of the folder (or `origin/main`, then `origin/master`). The last alternative is the HEAD of the folder.

The app finds the number of the pull request in this sequence:

1. The GitHub event of the task, or the event of an ancestor of a delegated step.
2. One pull request that the title names, such as `PR #316` or `PR repo#316`.
3. One pull request that the body names.

Two different numbers in the same text count as no number.

The fetch uses the Git setup and the credentials of the user. If a synced GitHub login of the connected account is available, the fetch from `https://github.com` uses that login. The fetch only reads from the origin and writes into the worktree. The folder of the user keeps its branches, refs and files.

The worktree records its start in `memyselfai.start`. It records the number of a pull request in `memyselfai.pull`. An existing worktree keeps its branch, thus retries and resumed tasks do not change. There is one exception: an unpublished fix follows the default branch, as [resuming after the default branch advances](#resuming-after-the-default-branch-advances) describes.

A worktree that receives a task from another instance keeps the commit of that task. If the base commit is missing and the task works on a pull request, the receiver also fetches the head of that pull request.

## Global work and project repositories

Each workspace has a built-in Global scope for general computer tasks. Only a title is necessary to create a task.

Named projects group related work. A project can contain child projects and zero or more Git checkouts. Global is the root. The user can move a project below another project. The app refuses a move that makes a cycle.

A group can use the checkouts of its descendants. If a GitHub source matches a parent and its child, the app prefers the child. Connections stay workspace-wide.

An upgrade keeps the tasks and rules of existing projects, and this includes Personal. One checkout from an earlier build becomes a list with one entry. If a named project already has the name Global, the built-in scope gets a different name. Rules continue to apply to their own scope.

### Selection of a checkout

Discovery prefers the one named project that contains the source GitHub repository. Work without a match goes to Global. A coding task in Global can use a registered checkout from any project. A task works in one isolated checkout.

The app prefers these targets:

- the source repository
- explicit evidence of a repository
- the only checkout of a named project.

If the target is not clear, the app asks through a decision agent before it prepares edits. Independent work continues. After the selection, retries and publication use the same checkout.

```mermaid
flowchart TD
    Task[Connected GitHub task] --> Reg{Is a matching checkout registered?}
    Reg -->|one| Use[Use the checkout]
    Reg -->|two or more| Ask[Show the paths and ask]
    Reg -->|folder is not readable| Access[Ask for folder access]
    Access -->|user gives access| Reg
    Reg -->|none| Search{Is there a copy on this machine?}
    Search -->|one| Use
    Search -->|two or more| Ask
    Search -->|none| Clone[Clone from GitHub into the app storage]
    Clone -->|complete| Use
    Clone -->|failed| Folder[Ask for a folder. Do not clone again for one hour.]
    Ask --> Use
    Folder --> Use
```

### Search for a local copy

If a connected GitHub task has no matching registration, the app looks for the folder of the repository. It looks in the selected activity folders and adjacent to the registered checkouts. It also looks in the common local development folders, which include Documents.

The app searches a limited number of directory levels. It ignores symbolic links and the app storage. It compares the full owner and repository with the Git origin. If only one copy matches, the app uses it automatically. If two copies match, the queue shows a different choice for each path. The task details show the full paths.

The app moves newly discovered work from Global into an existing matching project. If there is no such project, the app creates a project with the name of the verified owner and repository. An existing repository question in Global can join that project. It can join only if it has no linked task family and no project decision rules that the app must keep. An existing explicit project keeps its scope.

### Clone of a missing repository

If the search finds no copy, the app clones the repository from GitHub into `checkouts/` in its data directory. It uses that clone as if it found it. The app uses the synced GitHub login of the connected account if there is one. If not, it uses the Git credentials of the machine.

The clone operation reads the repository and writes nothing to it. Thus the app does not ask the user, the same as for [a task that moves to another instance](instances-and-sync.md#phase-3-design). The app registers the clone as a checkout of this instance. Subsequent tasks for the repository find it and do not clone it again. All tasks that wait for the same repository resume from the one clone.

A clone operation can fail, for example because the login cannot read a private repository. Then the task asks for a folder as before. The user can select a folder directly from the task. The app logs the failure once with the reason from Git. It does not clone that repository again for one hour.

The app never clones an ignored repository or the repository of a disconnected source. It also does not clone if the registered folder of the repository exists but the app cannot read it. Then the task asks for folder access.

In 10 days of real use, 113 questions waited for the user. Of these, 86 asked for a checkout of the same repository, which was not on the Mac.

### Checkout context of an agent

Sometimes only one registered checkout matches a GitHub issue or pull request. Then the first task agent receives the path of the repository, the verified worktree and a limited file context. This is also true if discovery gave the task a generic kind. A decision about that work receives the same checkout identity.

Sometimes the repository selection is the only open question. If the user then saves the project settings or opens the app again, the app examines the current registrations. If one checkout matches, the preparation continues. The app does not automatically resume a task with an ambiguous, disconnected or ignored repository.

A pull request task can be a review, or a request to examine and merge. Such a task gets the checkout at the head of the pull request, also if its kind is not coding. Thus its agent runs the tests of the pull request there, not in an empty app folder.

The user can add missing context in the project settings and then retry a preparation question. The project editor uses the native folder picker to add or replace each repository. The user can also remove a link there.

A local task in a named project can see its matching checkout during classification. If the task needs code, the app prepares an isolated worktree on the next pass.

If macOS denies access to a registered folder or a read has a timeout, Git cannot examine the folder. The task then names that folder and offers a retry. The dashboard stays usable while macOS asks for folder access.

## Resuming preparation when local evidence is available

A delegated step receives the request of its parent, the recent answers and the available results of related steps in the same project. If the parent has one identified registered checkout, the step prepares its own worktree from that checkout.

### Files that an agent asks for

Each agent first uses the files that its instructions name. If an agent needs a file that it did not get, it lists the path in `read_files`. That list starts one more limited read from the same worktree before the question reaches the user. The worker reports the files that are not available and the limits that apply.

A question can also name a file in its text, for example a question for the user about the behavior of a file. That is not a request, and it starts no extra run. In 10 days of real use, 156 extra runs followed a question, and 137 of them asked again. In 114 of those cases, the first question only quoted a file name while it asked the user something.

### Questions that a related result can answer

When a task asks a question, the decision agent also says if a related result can answer it. A related result is one of these:

- a result from a step that the task started
- an answer on the parent of the task.

Only such a question gets one more preparation pass when a related step finishes or a parent answer arrives. This is also true after a restart. An unchanged result cannot cause a retry loop.

Some questions are about the judgment, preferences, authority, credentials or own checks of the user. Such a question waits for the answer of the user. Related results reach the task when that answer resumes it. Questions that the app recorded before the decision agent gave this information also wait for the user.

In 10 days of real use, 79 passes started because of related results. Of these, 77 ended with a question to the user, most of them the same question in different words. The other two only closed tasks whose pull request was already merged.

After an upgrade, the app retries existing questions about a checkout or parent context if a matching registration is available. Real user decisions, ignored work, disconnected sources and pending deliveries keep their usual controls.

### Timeouts and failed runs

| Failure | Automatic retries | Then |
| --- | --- | --- |
| A Git timeout during local preparation | Two, after 30 seconds and 120 seconds | The task keeps the folder and the error. The user can retry it. |
| A timeout of an agent run | Two, after 30 seconds and 120 seconds | The task fails and the user can retry it. |
| A failed agent process | Three, after 30 minutes, 2 hours and 8 hours | The failure reaches the user. See [Failures](inbox-experience.md#failures). |

If macOS blocks the read of the identity of the registered repository, the scheduler examines it in the background. It does this once in each recovery pass and uses the result for all the tasks that wait. When the user gives folder access, the applicable tasks resume. A settings change or a restart is not necessary.

## Evidence of completion

| Task | Evidence that is necessary to complete it |
| --- | --- |
| Bug report | An open issue records the bug. A pull request contains the fix and links to the issue. The hosting provider reports that the pull request is mergeable. A delivered message tells the original reporter where to find the fix. The task can finish before the merge. |
| Email that asks for information | The agent identifies each element of the request. It makes sure that the outgoing answer covers each one. It records the successful delivery of that answer. If information is missing, the task stays open for clarification. |
| Commitment | The promised outcome is delivered. It satisfies the completion criteria of the follow-up task. |

A separate reviewer agent first examines a finished proposal or local result. It can return the work with required changes. A new agent then continues in the same worktree. See [agent review](ticket-board.md#agent-review).

One completed external action moves the task forward. The agent examines the remaining criteria before it marks the full task as complete. In dry mode, a prepared issue, pull request, notification or email can wait for confirmation. The dashboard shows which criteria are not satisfied yet.

### Coding work on a GitHub issue

Coding work on an open GitHub issue uses the same workflow. The agent can report that it finished, or it can return a draft. If the task then has saved edits, the task becomes a bug fix. It proposes the fix branch and its pull request for one approval. It does not close as done, and it does not post the draft as an issue comment.

An agent can write a description of a pull request for its edits. Then the app opens that pull request, and does not post the description on the issue. Such a comment leaves the edits unpublished, and the app can find it as new work.

The saved edits decide this, not the kind of the task. An earlier pass can give a task the kind of the agent, such as "pull_request". That task also opens the pull request. Before this rule, such a task posted the same text as a new issue comment on each approval. It then went back to review immediately. The edits never stay unpublished in a worktree.

If the user wrote the issue, the verified pull request completes the task. The app does not send a notification to the user as the reporter.

Earlier builds closed such tasks as done. When the app starts, it opens each such task again if its issue is still open and it has no branch, pull request or receipt. The app sets the old worktree aside in the app storage and keeps its files. It then does the work again from the current default branch, because publication needs that base.

### Publication of a fix

Before the desktop bug workflow publishes a fix, it compares the worktree with the configured GitHub repository. It examines the origin of the worktree, and compares its HEAD with the default branch.

If the default branch moved after the task started, these two conditions apply:

- GitHub must report that the default branch is strictly ahead of the HEAD of the worktree.
- No newer commit changes, renames or replaces a path that the fix edits.

If both conditions are true, the app publishes the fix on the current revision of the default branch. These cases stop the preparation:

- newer commits that touch an edited path
- a diverged or unpublished HEAD
- a comparison of 300 or more files.

The message gives the reason, and also the paths in conflict if there are any.

The branch preview names the repository, base revision, commit message, paths, file modes and full contents. For each file, it also has a unified diff with the number of added and removed lines. The diff compares the proposed replacement with that file at the HEAD of the worktree. That HEAD is identical to the recorded base for each edited path.

The diff obeys these rules:

- As in Git, a line ends only at a newline. Form feeds, lone carriage returns and Unicode line separators stay in the line.
- A file that is absent at HEAD is a new file and shows only additions.
- The app cuts the diff of a file at 400 lines and marks it as shortened. The line counts and the full content stay complete.
- A current file that is not UTF-8 text gets no diff.
- The diff is only in the preview. The app builds the published tree from the exact path, mode and content entries.

#### One approval for the branch and its pull request

The operation is `open pull request`. The preview also has the title, the branches and the exact description of the pull request. After the approval, the executor publishes the branch and then opens the pull request.

```mermaid
flowchart TD
    Approve[The user approves the fix] --> Exists{Is the branch on GitHub?}
    Exists -->|no| Push[Publish the branch]
    Exists -->|yes, and it is the reviewed one| Open[Open the pull request]
    Exists -->|yes, and it is different| Refuse[Stop without a write]
    Push --> Open
    Open -->|opened| Done[Record the branch and the pull request]
    Open -->|refused| Failed[Record the branch, and the task fails]
    Open -->|outcome not known| Uncertain[The user records the outcome]
    Failed -->|retry| Only[Propose only the pull request]
```

- **Refused pull request.** The branch is then on GitHub. The app records it with a receipt, and the task fails with the reason. A retry proposes only the pull request, for a new approval.
- **Outcome not known.** If the user records a delivery, the user gives the number of the pull request. The app also makes sure that the branch is the reviewed one. If the user records no delivery, a new approval uses the published branch. The parent, the message and all files of the branch must agree with the preview.
- **Trust.** `open pull request` is its own action. A grant for branches or for pull requests does not cover it.
- **Earlier builds.** An old proposal that publishes only the branch still works. The task then proposes the pull request.

A moved base or a newly assigned issue stops the delivery. The pull request must target the recorded base from the published fix branch and revision. It must also link the original open issue.

The reporter gets the URL of the pull request in one of these places:

- an email
- the original Slack thread
- the GitHub conversation, with a mention of the reporter.

An uncertain notification stays open until the user or the app reconciles it.

### Resuming after the default branch advances

A fix that an agent prepared on default branch revision A can wait for approval while the default branch moves to B. The task keeps its issue, history and worktree. It prepares a replacement proposal on B, and it does not fail against A on each retry.

```mermaid
flowchart LR
    Prepared[Fix proposed on A] -->|main moves to B, user approves| Check{Remote head still A?}
    Check -->|no: nothing written| Queued[Task queued]
    Queued --> Refresh[Merge the saved edits onto B in the worktree]
    Refresh -->|clean| Agent[Agent runs the checks again on B]
    Refresh -->|overlap| Resolve[Agent resolves the marked files]
    Resolve --> Agent
    Agent --> Fresh[Replacement proposal on B awaits approval]
```

#### Approval of a stale proposal

The executor reads the head of the remote default branch before it writes. If that head is not the base of the proposal, the app writes nothing. The task does not fail. It goes back to the queue with the reason "The default branch moved; preparing a replacement fix on its new head". The user cannot approve that version again.

A preparation that finds newer commits on an edited path does the same once. The next pass can also fail to move the edits, for example because the folder did not fetch the new head. Then the task fails with that reason and waits for a retry.

#### Recorded base

Saved edits record the worktree revision that they were written against as `changes_base`. Edits from an earlier build can have no `changes_base`. For these, the app records the HEAD of the worktree at the start of the next preparation, before a refresh can move it.

The app refuses a proposal before any write if `changes_base` is missing or is different from the HEAD of the worktree. Thus the app never publishes edits that were written on A as full contents on B.

#### Refresh

The app examines the default branch during the preparation of a GitHub issue task or a bug task. The task must have saved edits, no published branch and no pull request as its start point.

The app fetches the default branch the way the [task start point](#task-start-point) does. Offline, it uses the `origin/HEAD`, `origin/main` or `origin/master` of the folder. Thus "available locally" means that the checkout of the maintainer fetched it. An older copy never moves the worktree back.

The fetch runs at most one time in 10 minutes. The exception is immediately after the app found a moved base. The fetch also waits while the task has edits with an overlap that is not resolved.

If the head is newer, the app does these steps:

1. It keeps the saved edits as a commit on their base at `refs/memyselfai/before-refresh/<base>`. Each base has one ref, thus a subsequent refresh never replaces an earlier one.
2. It does a three-way merge for each saved file. The inputs are the version at the recorded base, the saved full text, and the version at the new head.
3. It completes all the merges before it changes the worktree.
4. It moves the task branch to the new head.
5. It writes the merged files as unstaged changes.
6. It records the new `changes_base` and `memyselfai.start`.

The refresh moves only the saved changes. Untracked scratch files stay where they are. The refresh drops other uncommitted edits to tracked files. The task log records "Moved to the new default branch". The app only reads the folder of the user, thus its branches, index and uncommitted files do not change.

#### Interrupted refresh

The saved changes of the task and `changes_base` are the source of truth until the app saves the refresh. A refresh can stop before its end, for example because of a crash, a timeout or a failed write. Then the HEAD of the worktree does not match `changes_base`. The next pass does the refresh again from the saved edits, also without a fetch. A merge failure that is not a conflict causes an error before the worktree moves.

#### Clean replay

If the new head also changed other parts of an edited file, the result has both changes. The app clears the earlier verification, because it ran on the old base. The agent runs again with `base_moved` in its context. The app tells it to run the applicable checks again on the new base.

#### Overlapping edits

A file with an overlap stays in the saved changes with Git conflict markers. `base_moved.conflicts` and the task log name it. The agent receives the file and resolves it with a full replacement. A path leaves `base_moved.conflicts` only when the agent saves new content for it without markers.

While a conflict remains, the task cannot finish and cannot propose anything. If an answer leaves a conflict, the task fails and names the files. A retry runs the agent again. Earlier conflicts stay in the list. If the default branch moves again before the agent resolves them, the worktree stays where it is until they are resolved.

The app never prepares a proposal while an edited file contains a line that starts with the marker `<<<<<<<` or `>>>>>>>`.

#### New approval

The replacement is a new action version on the new base. In dry mode, it waits for approval, as each other branch publication does. The earlier approval does not apply to it.

If the default branch is still not available locally, the existing check for a moved base applies. The app accepts a proposal on the new head only when the newer commits do not touch the edited paths.

## Checks this machine cannot run

A task never waits for the user to do one of these things:

- run a build or a test
- say if a build or a test passed
- try a change by hand in the app.

The agent runs the check itself, or moves the task to an instance that can run it. If neither is possible, it notes what stays unverified and continues.

```mermaid
sequenceDiagram
    participant A as Agent on Linux
    participant L as Linux instance
    participant M as Mac instance
    L->>A: Task with platform linux
    A-->>L: needs_platform macos
    alt A fitting Mac is reachable
        L->>L: Save the files and queue the task for a Mac
        L->>M: Handoff with the worktree
        M->>M: A new agent runs the check
        M->>M: Clear the requirement
    else No fitting Mac, or no Mac takes it in 30 minutes
        L->>A: Run again with verification_unavailable
        A-->>L: Done or draft, with the unverified list
    end
```

- **Run it here.** The agent knows its machine from `platform` (`macos` or `linux`). It runs what it can with local commands. The app records the exit code, timeout and platform of each command on the task as `verification`.
- **Move to a fitting instance.** Some checks need a different type of machine, such as the build of the Mac app for a Linux server. For such a check, the agent returns `needs_platform`.
- **Note it and continue.** If no fitting instance is reachable, or none takes the task in 30 minutes, the task runs where it is with `verification_unavailable`.

### Move to a fitting instance

A paired instance can take the task if it is reachable, eligible and of the necessary type. Then the app saves the prepared files and puts the task in the queue with that requirement. It moves the task, with its worktree, through the usual [capacity handoff](instances-and-sync.md#dividing-work).

Each instance advertises its `platform` in its capacity. Only a fitting instance can take or keep such a task. The receiver runs the agent with the check available, and clears the requirement after that run.

### Note it and continue

The agent lists each check that it could not run in `unverified`, and finishes with done or draft. It never changes the check into a question. The app keeps that list on the task. For a task that is not a bug fix, the app adds the list to the done result as “Still to verify”. The pull request of the bug workflow lists it as “Not verified yet”.

A task goes back to its own machine like this only once. Thus a missing Mac cannot cause a loop between instances.

### A check that the agent asks the user to do

The agent can still ask the user to do a check. Examples are a check in a browser, a check by hand, or if a build passed. The app then logs the question, saves the prepared files and runs the agent one more time. `check_request` contains what the agent asked. The agent runs the check itself or puts it in `unverified`.

If the answer also has `needs_platform`, the task moves to a fitting instance instead.

This occurs one time in each run. If the agent asks for a check again, the question goes to the user. Thus an incorrect match cannot hide a question that the user must answer.

### Verification in the pull request

The pull request of the bug workflow ends with a **Verification** section. The app writes this section, not the agent. The section lists each command that ran, with its exit code and platform. If no command ran, one line says so. The section then lists what is not verified yet.

Step 6 of [AGENTS.md](../../AGENTS.md) applies to agents on a machine that cannot build the Mac app. It tells them to move the task or to note the build, and never to ask.

## State the app can look up

A task never asks the user about state that the app records or can look up. The user does not keep this information for the app:

- which pull request or branch contains a fix
- if a pull request is open, linked or merged
- which instance has the work
- the status of a task.

```mermaid
flowchart TD
    Lookup[The app collects issue_fixes for each named issue] --> Agent[Agent decides from the evidence]
    Agent -->|work or result| Finish[The task continues]
    Agent -->|question about state| Second{Is this the first such question?}
    Second -->|yes| Back[Log it and run the agent again with state_question]
    Back --> Agent
    Second -->|no| User[The question goes to the user]
```

- **Evidence.** The agent receives `issue_fixes` for each GitHub issue that the task names. The task can name an issue in its source event, as an `owner/repo#N` reference, or as an issue URL in a connected repository.
- **Decide from it.** If the evidence shows no fix, there is no fix yet. The agent does the work, or it finishes and says what it found and what it did not change. A failed lookup is a note in `unverified`.
- **One send-back.** The agent can still return a question about that state. Examples are which pull request, which branch, is it merged, or is it only on one machine. The app then logs the question and saves the prepared files. It runs the agent one more time, and `state_question` names what the agent asked. A second such question continues as a usual decision, thus a broken lookup cannot cause a loop.

`issue_fixes` contains these items for each issue:

- the state of the issue
- the pull requests that GitHub cross-references from the issue, with their state and if they merged
- the tasks of the app for that issue on each paired instance, because tasks sync. Each entry has the status, owner instance, branch, pull request and unpublished changed paths.

The app looks up a maximum of four issues for each repository. It logs a failed lookup and lists it in `missing_context`.

## Promises become work

A draft can contain a commitment, such as “I'll send the figures on Friday”. The app shows the promised work and its time together with the proposed message.

```mermaid
stateDiagram-v2
    [*] --> Proposed: A draft contains a promise
    Proposed --> Discarded: The user discards the draft
    Proposed --> Uncertain: The delivery outcome is not known
    Uncertain --> FollowUp: Reconciled as delivered
    Proposed --> FollowUp: The message is delivered
    [*] --> FollowUp: Discovery finds a promise that the user made
    FollowUp --> Actionable: The scheduler starts it in time
    Discarded --> [*]
    Actionable --> [*]
```

After the delivery of the message, the app creates one linked follow-up task for each different promise. The follow-up has the project, the beneficiary, the source message, and the deadline or trigger if the message gives one. The scheduler makes the follow-up actionable in time for the work. If the time or the scope is not clear, the app asks for clarification.

The app reconciles an uncertain delivery before it activates the follow-up. If the user discards a draft, the app also discards its proposed commitments. If discovery finds a commitment that the user already made in connected content, the app also creates a follow-up.

## Acceptance criteria

The fixture suite covers these items in the files that each item names. If an item names no test file, no fixture test covers it at this time.

### Agents, worktrees and start points

1. Two different tasks start different CLI agents. Their branches and Git metadata are in the app storage. The source keeps its original refs and uncommitted changes. A retry is successful after the source moves. (`tests/test_worker.py`)
2. The app migrates an earlier linked worktree with staged, unstaged and deleted files. (`tests/test_worker.py`)
3. A task that waits for command access retries once and receives the actual command output. (`tests/test_bug_integration.py`)
4. The start point tests use a bare origin and a folder on a feature branch whose `origin/main` is behind. A prepared task starts at the current default branch of the origin, not at the feature branch. (`tests/test_worker.py`)
5. A pull request task starts at the head of the pull request. (`tests/test_worker.py`)
6. If the origin is not reachable, the task starts at the `origin/main` of the folder. (`tests/test_worker.py`)
7. Without the start point option, as in handoff imports, the worktree starts at the HEAD of the folder. (`tests/test_worker.py`)
8. The refs and the current branch of the folder are unchanged after these operations. (`tests/test_worker.py`)
9. The app reads the number of the pull request from a title or from the GitHub event of an ancestor. There is no number for issue work or for two different numbers. (`tests/test_sync.py`)

### Projects and checkouts

10. A new workspace and an upgraded workspace both operate. A task that is not a coding task runs without a repository. (`tests/test_engine.py`)
11. The user can select the second repository in a group. If more than one repository fits, the task asks for clarification. (`tests/test_bug_integration.py`)
12. A task that already waits and a newly discovered issue both use the matching checkout, without a visit to the settings. (`tests/test_bug_integration.py`)
13. A repository with the same name from a different owner cannot supply a checkout. An ignored folder and a disconnected source also cannot. (`tests/test_bug_integration.py` covers the different owner.)
14. Two matching copies give different path choices in the queue. The task details show their full paths. (`tests/test_bug_integration.py`)
15. A task that waits for a GitHub repository with no local copy resumes with a clone and no question. A second task for that repository uses the same clone. (`tests/test_bug_integration.py`)
16. A clone failure leaves one question and causes no retry in the hour. The user can then select a folder directly from the task. (`tests/test_bug_integration.py`)
17. A pull request task gets the checkout at its first agent run, also if its kind is not coding. (`tests/test_bug_integration.py`)

### Questions and local evidence

18. A file that the agent lists in `read_files` after 24 other files reaches the worker. (`tests/test_bug_integration.py`)
19. A question that names a file but does not list it runs no second agent. (`tests/test_bug_integration.py`)
20. A parent whose question waits for evidence gets one more preparation pass when a related step finishes. A delegated step gets one when a parent answer arrives. This is also true after a restart. (`tests/test_bug_integration.py` covers the parent.)
21. A task whose question is for the user runs no agent when a related step finishes. (`tests/test_bug_integration.py`)
22. An unchanged result cannot cause a retry loop. (`tests/test_bug_integration.py`)

### Completion

23. If an issue and a linked pull request exist after a restart, the agent resumes from the missing evidence. A pull request with conflicts or a notification that the reporter did not get keeps the bug task open. (`tests/test_bug_integration.py`)
24. An email asks for a price and a delivery date. If the answer gives only the price, the task stays incomplete. A delivered answer with both satisfies the task. (The [evaluation scenario](evaluations.md) `email-missing-fact` covers a fact that no source contains.)
25. A sent email that promises a Friday update can complete the email task and leave a separate Friday follow-up open. If the app processes the delivery event again or finds the same sent message again, there is one follow-up for that promise. (`tests/test_engine.py` covers one follow-up for one delivery. The evaluation scenario `promise-follow-up` covers a promise in a sent reply.)
26. A coding task on an open GitHub issue that finishes with edits proposes a fix branch and its pull request for one approval. On an issue of the user, the verified pull request completes the task with no notification write. (`tests/test_bug_integration.py`)
27. After an upgrade, a task that was closed as done with unpublished edits for a still-open issue goes to the queue again once. The app sets its worktree aside. (`tests/test_bug_integration.py`)
28. A mismatch of the repository, branch revision, file type, pull request head or issue link prevents completion. (`tests/test_bugflow.py`)
29. If the default branch moved but did not touch the edited files, the preview uses its current revision. (`tests/test_bugflow.py`)
30. If the default branch changed an edited or renamed file, or diverged, the app stops before any write. It continues after the task [moved onto the new default branch](#resuming-after-the-default-branch-advances). (`tests/test_bugflow.py`)
31. An executable script keeps its tracked mode in the published branch. (`tests/test_bugflow.py`)
32. In a fixture repository, a one-line replacement shows one removed line and one added line, with three lines of context. A new file shows only additions. An executable file has mode 100755. (`tests/test_bugflow.py`)
33. A rewrite of 2,000 lines shows a shortened diff with complete line counts. (`tests/test_bugflow.py`)
34. A file that contains a form feed, U+2028 and a CRLF line gives the same hunk as `git diff`. (`tests/test_bugflow.py`)
35. The end-to-end flow shows the diff. The app refuses the approval of an older version of the branch proposal without a write. (`tests/test_bug_integration.py`)
36. If the final message to the reporter fails, the receipt of a branch or a pull request alone cannot close the task. (`tests/test_bug_integration.py`)

### Moved default branch

Three files cover this group: `tests/test_worker.py`, `tests/test_bugflow.py` and `tests/test_bug_integration.py`.

37. The default branch advances after the preparation. The approval of the old proposal then causes no remote write and puts the task in the queue. The user cannot approve the old version after that.
38. The remote fetch is offline, and the `origin/main` of the folder reaches B. Then the same task prepares a proposal with B as its base, and keeps its event and history. It publishes only after the approval of the replacement, with B as the parent of the commit.
39. An edit that overlaps the change of B on the same lines reaches the agent with conflict markers. Its path is in `base_moved.conflicts`. The resolved content becomes the replacement proposal.
40. The app merges a change in the same file that does not overlap. A worktree that is already at the head of the default branch does not change. An older offline copy does not move it back.
41. If a refresh fails after it moved the branch, the next pass does it again from the saved edits. For a bug task whose milestones skip the agent, the proposal then has both the fix and the change of B. It never has the contents based on A. The same is true for edits without a `changes_base`.
42. The app refuses edits whose `changes_base` is missing or is different from the HEAD of the worktree.
43. A merge failure causes an error before the worktree moves.
44. A `done` answer that leaves an overlap in a file fails without any write and keeps the conflict. If the default branch moves a second time before the resolution, the conflict and the base of the worktree stay. After the resolution, the proposal uses the newest head.
45. Each refresh keeps its own `refs/memyselfai/before-refresh/<base>` snapshot without untracked scratch files. The uncommitted file and the refs of the maintainer do not change.
46. The app refuses saved changes with conflict markers before any write.

### Checks and state

47. On Linux with a reachable Mac peer, `needs_platform: macos` puts the task in the queue for the Mac and asks no question. Only a Mac capacity can take it. The scheduler on Linux does not start it while that Mac can take it. (`tests/test_engine.py`)
48. With no Mac peer, the same answer queues the task to run again on Linux with `verification_unavailable`. The agent receives that fact, and its `unverified` list goes into the result. The app does not act on a second `needs_platform`. (`tests/test_engine.py`)
49. If no Mac takes a held task in 30 minutes, the task runs on Linux. The app tells the agent that no Mac is reachable. (`tests/test_engine.py`)
50. The body of the pull request lists each command with its exit code and platform. It says when no command ran, and it lists the unverified checks. (`tests/test_bugflow.py`)
51. A task that names `owner/project#1` receives the state of the issue and the cross-referenced pull requests. It also receives the fix task for #1 from another instance, with its branch and pull request. (`tests/test_engine.py`)
52. An agent asks "Which PR has the fix for #1, and is it merged?". The app runs it again with `state_question`, and its done result arrives without a question. (`tests/test_engine.py`)
53. An agent asks the user to try a change in a browser. The app runs it again with `check_request`, and its `unverified` list goes into the done result. A second such question goes to the user. A question about the product never goes back. (`tests/test_engine.py`)
54. One approval publishes the fix branch and opens its pull request. (`tests/test_bugflow.py`, `tests/test_bug_integration.py`)
55. If GitHub refuses the pull request, the task fails and keeps the receipt of the branch. A retry proposes only the pull request and does not publish the branch again. (`tests/test_bugflow.py`, `tests/test_bug_integration.py`)
56. A second send uses a published branch only if its parent, message and files are the reviewed ones. If not, the app writes nothing. (`tests/test_bugflow.py`)

### Not verified by the fixtures

- A real GitHub repository and a network fetch. The fixtures use a local bare origin and a fixture GitHub transport.
- A real handoff between a paired Linux server and a Mac. The existing sync tests cover the ownership handoff itself.
- The GitHub timeline response from a live repository. The test uses a fixture of its documented shape.
