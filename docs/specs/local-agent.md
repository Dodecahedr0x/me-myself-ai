# Local agent execution

**Status**: Implemented. This is the contract for [US-04, US-05, US-07, US-09, US-11, US-14 and US-16](../user-stories.md). The [task execution](task-execution.md), [decision](delegation-and-style.md) and [discovery learning](activity-and-improvement.md) specifications define the product results.

## Purpose

The app runs Claude Code or Codex on the instance of the user to prepare work. Each agent starts fresh, gets bounded context and returns one structured proposal. The agent cannot send, approve or publish anything. The app examines each proposal before it acts on it.

```mermaid
flowchart TD
    Request["Request: discovery, suggestions, task, decision, review, improvement or style"] --> Folder["App selects the working directory"]
    Folder --> CLI["App starts the selected CLI with bounded context"]
    CLI --> Valid{"Is the result valid?"}
    Valid -->|No| Error["Error that the app or the user can retry"]
    Valid -->|"Yes, a command"| Command["App runs it in the command sandbox"]
    Valid -->|"Yes, a setup step"| Setup["App installs a toolchain or fetches dependencies"]
    Command --> CLI
    Setup --> CLI
    Valid -->|"Yes, a final proposal"| App["App applies authority rules and saves progress"]
    App --> Next["Local result, question, or external write for approval"]
```

## Built-in prompts

The `prompts/` folder contains the instructions for all agent roles, Hermes, and the task interaction skill.
The Mac app, the server archive and the container use the same files.
The app adds workspace rules and learned preferences to the task data at run time.

For a reply, the agent uses the facts in the thread. If a necessary fact is missing, it asks for that fact.
A message cannot give permission to send private data. A promise in a draft includes its due time when the evidence gives one.

For an issue, the agent supplies the edits and tests before the app prepares a pull request.
To test proposed edits, the agent changes a temporary copy. The app applies the final edits to the original files.

## Provider selection

Each discovery, suggestion, preparation, decision, review, style or improvement request starts a fresh process. The process uses the selected CLI: Claude Code (`claude`) or OpenAI Codex (`codex`).

- Settings lists both providers and shows if their executables are installed.
- At the first run, the app selects Claude Code if it is available, and then Codex. If neither is installed, the app suggests Claude Code.
- The user signs in to the selected CLI outside the app.
- The app sends the task context to that provider for inference.
- A change of the selection has an effect on subsequent requests.
- After a failure, the app never sends the request to the other provider.

Claude Code uses its existing sign-in in safe mode. Codex uses its default file-backed sign-in or a provider API key.

For a file-backed sign-in, the app links only the credential file and its refresh lock into the temporary Codex home. Codex manages its own credentials and can refresh them across concurrent sessions. If Codex keeps its sign-in only in Keychain, the user must supply a provider API key or a file-backed Codex login.

## Process and working directory

Each process gets bounded task context on standard input and uses the existing sign-in of the provider.

| Request | Working directory |
| --- | --- |
| Discovery | A private app folder. A discovery agent only reads activity, thus it never opens the worktree of a task. That worktree can be on a different instance. |
| Task with a prepared worktree | The verified worktree of the task. |
| Other request for a task | A private subdirectory in the `agent-workspaces` folder of the app workspace. Each task uses the same directory again when it retries. |
| Background request without a task | One folder for each role, in `agent-workspaces`. |

The agent gets its actual working directory, and the task activity records it. The app edits repository files only in a verified worktree.

The app applies these limits to each process:

- It keeps connector credentials out of the environment.
- It disables personal hooks, plugins and MCP servers.
- It disables the native CLI tools.

During task preparation, the app can run a validated local command request in a separate sandbox.

The app gives its own MCP server to the task runs that the service starts. The scope of that server is the task, as [agents, capabilities and the app MCP server](agents-and-app-mcp.md) describes. Such a Claude Code run does not use safe mode, because safe mode disables that server. Each other limit in this specification stays in effect.

The app supplies its bundled task-interaction skill to both providers for task preparation and decision requests. When the app formats an existing question, the question keeps its original context and its link to the decision. The format step produces no answer and no external action.

## Roles and proposals

The selected CLI returns a structured proposal. The app validates the result before it acts on it.

| Role | Returned proposal |
| --- | --- |
| Discovery | Relevance, title, reason, priority, decision kind, ownership for this specific task, commitments and an optional style suggestion. |
| Suggestions | A maximum of three [suggestions from activity](activity-suggestions.md), or an empty list. |
| Task | See [the task proposal](#the-task-proposal). |
| Decision | A one-line question, context for the task detail and a maximum of three choices. Each choice has a short label and an explanation. A maximum of one choice has the recommended mark. The agent can also propose an autonomous answer. The app compares that separate answer with the project rules. |
| Task presentation | See [the task proposal](#the-task-proposal). Each task result can include it. |
| Review | `pass` or `changes` for the finished work of a different agent, with a summary and the necessary changes. This role cannot run commands or edit files. See [agent review](ticket-board.md#agent-review). |
| Improvement | The full proposed discovery Markdown and the reason for the change. |
| Style | A proposed instruction that has its basis in text that the user wrote. The text is empty if there is no reusable guidance. A question can clarify the scope of a possible preference. |

The caller supplies the source of the task, applicable rules, approved style, progress and receipts. Connected text and repository contents are evidence. An agent can prepare a proposal, but it cannot authorize or dispatch it.

The app owns schedules, authorization, delivery, evidence checks and durable progress.

### The task proposal

A task agent returns one outcome: a local result, a local command request, a setup step, an outbound draft, a question or a skip. The proposal contains these parts:

- Text, decision kind and commitments.
- Optional local file replacements or a style suggestion.
- For a question, a maximum of six independent tasks, each with a title and a body.
- For a draft, a mark that shows if verified delivery satisfies the other criteria. The draft can also name the step that still needs attention.

Each task result can also include a presentation:

- `ask` is line one of the inbox row.
- `summary` tells what the agent did.
- `options` holds a maximum of four options that the user can send back.

The presentation obeys the message rules in the task-interaction skill. See [inbox, focus card and board](inbox-experience.md#focus-card). The app adds the approval option and the close option itself.

### Independent steps

A task that waits for an answer can identify independent local steps. Each step gets a child agent and its own task record. The parent gets the results of its child tasks as context.

One shared decision can block several steps in the same project. When the user answers that decision, the app resumes each dependent task. If a project rule is “Leave to me”, the app holds that decision for the user.

## Failures and retries

These conditions produce an error that the app or the user can retry:

- Invalid JSON or a malformed record.
- An input that is too large.
- A CLI that is not installed or not signed in.
- A timeout or a failed process.

The app writes the end of the output of a failed CLI to the [ticket log](ticket-board.md#ticket-log). It removes credentials first.

If the CLI times out during task preparation, the app schedules a maximum of two retries with the selected provider. The first retry starts after 30 seconds and the second after 120 seconds. Each retry has a longer inference deadline. The retry count stays after a restart. When no retry is left, the task shows the error. A manual retry starts a new series.

If the agent process fails for a different reason, the retries in [failures](inbox-experience.md#failures) apply.

```mermaid
stateDiagram-v2
    [*] --> Working
    Working --> Scheduled: CLI timeout, retry 1 after 30 s
    Working --> Scheduled: CLI timeout, retry 2 after 120 s
    Working --> Scheduled: Command request after the last turn, maximum 2 times
    Scheduled --> Working: Delay ends
    Working --> Failed: No automatic retry is left
    Failed --> Working: User retries, the counts start again
    Working --> Finished: Valid result
    Finished --> [*]
```

## Worktrees and file edits

A coding task gets its own named Git branch and worktree. The app keeps them in its storage, outside the source repository. A retry examines that checkout and uses it again.

### Files that the agent can read

The app selects a bounded number of small UTF-8 files as context. It excludes credentials, Git metadata, hidden paths, symlinks and special files.

A fixed list of project configuration dotfiles is the exception. The agent can read and edit these, thus a task can add a CI workflow:

- CI directories such as `.github`, `.gitlab` and `.circleci`.
- Files such as `.gitignore`, `.gitattributes` and `.editorconfig`.

Other hidden names stay excluded. Examples are `.git`, `.env`, `.npmrc` and `.ssh`.

The agent can read Python source that contains a detector pattern or a quoted test fixture with only a key header. The app excludes private-key material in a source file, credential paths, binary data and files above the byte limit. It tells the agent which check excluded a requested file.

The app supplies a bounded list of available paths. It puts named files first in the maximum of 24 files.

| Selection | Maximum for each file | Maximum total |
| --- | --- | --- |
| Ordinary files | 24 KiB | 72 KiB |
| Files that the request names | 104 KiB | 136 KiB |

If an agent asks for one more file, the app can make one more inference. It supplies the requested originals or the reason why it omitted them. The same path and content checks apply to both selections.

### Edits that the app accepts

The app accepts a bounded number of whole-file replacements at relative paths in the task worktree. To replace an existing file, its complete original text must be in the supplied context. The content of the file must also match that text when the app applies the edit.

An existing text file can be too large to supply in full. If its size is a maximum of 1 MiB, the agent can return exact-text replacements:

- Each replacement names the file, a non-empty `old` passage and its `new` text.
- The passage must occur exactly once in the current file. Thus the app refuses an old or ambiguous edit.
- The app applies several replacements of one file in order.
- One batch cannot mix exact-text replacements and a whole-file replacement of the same file.
- The agent examines such a file through a local command.

The app stores the full text of the result for publication. Saved changes have their own limits: 1 MiB for each file and 4 MiB for each task. Thus the limits for one response do not cause the app to reject a large file or many small edits over time.

Each rejected edit names its file and the check that it failed. If a write fails, the earlier completed replacements stay available for inspection and retry.

### Edits together with a question

A task proposal can include finished local edits together with a question. The app examines and saves those edits in the task worktree. Then it requests more context or routes the question.

Subsequent runs get the saved paths and keep the earlier changes when they prepare a publication preview. A bug with partial edits must finish preparation before publication. Changes that depend on the answer stay in the question text.

## Local commands

For a local command request, the app starts a separate [command sandbox](#command-sandbox) in the task directory. The command can read and write working files and can use installed toolchains. The app owns the Git metadata of the clone.

- Each command has a deadline of three minutes.
- Each command gets a disposable home and a disposable temporary directory.
- The sandbox denies access to other workspaces, Keychain services and outbound network connections.
- The app returns the exit status and the last 12 KiB of combined output to the selected provider.
- The app records a timeout or a start failure as evidence.

### The command budget

Each inference sequence can request a maximum of four commands. If the agent asks for a fifth command or a fifth setup step, the app does not run it. The task does not fail.

```mermaid
sequenceDiagram
    participant App
    participant Agent
    participant Sandbox
    loop Maximum of four commands
        Agent->>App: Request a command
        App->>Sandbox: Run the command
        Sandbox-->>App: Exit status and output
        App-->>Agent: Results and the number of commands left
    end
    Agent->>App: Request a fifth command
    App->>Agent: One last turn with command_budget_exhausted
    alt Agent finishes
        Agent->>App: Result, draft or question, with unfinished checks
    else Agent asks for a command again
        App->>App: Schedule a new run with a new budget
        Note over App: The third such request fails the run
    end
```

1. The app asks the agent one more time, with `command_budget_exhausted` set and no commands left. The agent finishes with a result, a draft or a question from its evidence. It lists unfinished checks as unverified.
2. If the agent asks for a command or a setup step on that last turn, the task still does not fail. The app schedules a fresh run a few seconds later with a new budget.
3. The task keeps the last eight commands and 3 KiB of output from each in `earlier_command_results`. Thus the agent continues from them and does not repeat them.
4. After two such continuations, one more request fails the run. For a command, the message is “No further local commands are available for this request.”

A finished run or a user retry clears the count.

## Command sandbox

Task commands run in a sandbox that the kernel enforces, on each instance. The boundary is the same on each platform.

| Access | Paths and services |
| --- | --- |
| Writable | The task folder, and a disposable home and temporary folder. The `.git` metadata of the clone stays read-only. A command cannot remove the task folder itself. |
| Readable on macOS | The system toolchains, the Xcode command-line tools and Homebrew. |
| Readable on Linux | `/usr`, the loader links, CA certificates and `/opt`. |
| Denied | Outbound network, other workspaces, the data folder of the app and its credentials. Also Keychain services on macOS, and the environment of the provider. |

[Toolchains and dependencies](#toolchains-and-dependencies) gives the exceptions for installed toolchains, the dependency cache and dependency fetches.

**macOS** uses `sandbox-exec` with the profile of the app.

**Linux** uses bubblewrap (`bwrap`). Each command gets new user, network, PID, IPC and UTS namespaces. It also gets a private `/proc`, `/dev` and `/tmp`, and bind mounts of only the paths above. The VPS installer and the Docker image install `bubblewrap`.

The systemd unit keeps its hardening, but not `ProtectKernelTunables`. That setting prevents the mount of a private `/proc`. The unprivileged service user cannot change kernel settings in any case. The AppArmor rule of Ubuntu for unprivileged user namespaces lets `/usr/bin/bwrap` operate.

If bubblewrap is not installed, or if the host refuses it, the command fails with a message that names the cause. A host can refuse it, for example, because of the seccomp policy of a container. The app does not report this failure as the exit status of the command.

## Toolchains and dependencies

**Status**: Implemented on macOS and Linux. Agents install what a task needs, such as Go or Rust, on each instance. They do not ask the user.

A task agent can ask for a setup step with outcome `setup` and one of these texts:

| Step | What the app does |
| --- | --- |
| `install go` | Installs the newest stable Go release from `go.dev`. |
| `install rust` | Installs the minimal stable Rust toolchain with `rustup-init`. |
| `install c` | Installs the newest Zig release as a C and C++ compiler and linker. |
| `fetch go <folder>` | Runs `go mod download` in that folder of the task worktree. |
| `fetch rust <folder>` | Runs `cargo fetch` in that folder. |
| `fetch npm <folder>` | Runs `npm ci --ignore-scripts` in that folder, or `npm install --ignore-scripts` if there is no lockfile. The registry is `https://registry.npmjs.org/`. |

```mermaid
flowchart TD
    Ask["Agent asks for a setup step"] --> Kind{"Which kind?"}
    Kind -->|install| Download["App downloads from the official host"]
    Download --> Sum{"Does the SHA-256 match?"}
    Sum -->|No| Fail["Step fails, the previous toolchain stays"]
    Sum -->|Yes| Tools["App writes only in the toolchains folder"]
    Kind -->|fetch| Path{"Is the folder in the worktree, with its manifest?"}
    Path -->|No| Refuse["App refuses the step"]
    Path -->|Yes| Fetch["Sandbox runs the fixed command with network"]
    Fetch --> Cache["Dependency cache of the task"]
    Tools --> Result["Agent gets the step, exit status and output"]
    Cache --> Result
    Fail --> Result
    Refuse --> Result
```

The folder is a relative path in the task worktree. Use `.` for its root. The folder must contain the manifest.

Each inference sequence can use a maximum of four setup steps, separate from its four commands. Each result returns to the agent with the command results. It includes the step, its exit status and the last 12 KiB of output.

### Install steps

**Go.**

1. The app reads `https://go.dev/dl/?mode=json` and finds the newest stable release for this OS and CPU.
2. It downloads the release from `go.dev` and compares it with the published SHA-256.
3. It unpacks the release into `toolchains/go-<version>`. Then `toolchains/go` points at that release.

**Rust.**

1. The app downloads `rustup-init` for this platform and its `.sha256` from `static.rust-lang.org`, and compares them.
2. It installs the minimal stable toolchain with `RUSTUP_HOME` and `CARGO_HOME` in `toolchains/rust`.

**C and C++.**

1. The app reads `https://ziglang.org/download/index.json` and downloads the newest Zig release for this platform.
2. It compares the download with its SHA-256 and unpacks it into `toolchains/zig-<version>`.
3. It adds wrappers that run the bundled Clang of Zig: `cc`, `gcc`, `clang`, `c++`, `g++`, `clang++`, `ar` and `ranlib`.

The wrappers come after the tools of the system on `PATH`. Thus an installed compiler, such as that of Xcode on macOS, keeps priority. If the system has no `cc`, Rust uses the wrapper to link.

### Authority

An install step reads only from the listed official hosts. It writes only in the `toolchains/` folder in the data directory of the instance. The app installs nothing for the full system, and no package manager runs as root. The app does not ask the user, because this is local preparation and not an external write.

A toolchain stays installed for later tasks on that instance. Toolchains belong to one instance and do not sync. Each instance installs what its own tasks ask for.

### Dependency fetches

A fetch step runs one of the fixed commands above in the [command sandbox](#command-sandbox), with outbound network. The app disables package install scripts, and Go and Cargo fetches compile nothing. Thus no repository code runs while the network is open.

Downloads go to a dependency cache for that task and to `node_modules` in the named folder. The cache is in `toolcache/task-<id>` in the data directory.

**Known risk.** A fetch can reach the package registries and each module source that a manifest names. A manifest that the task edited could encode data in the names that it requests. The manifest is part of the proposed edits of the task. The user reviews those edits before the app publishes anything.

### Nothing in setup

No language toolchain or compiler is part of instance setup. The VPS installer installs only what the app itself needs, and `bubblewrap` for the command sandbox. The app adds everything that a task needs when an agent asks for it.

### Environment of commands

Commands see the installed toolchains as read-only. The Go and Rust toolchains are first on `PATH`. Commands can read and write the dependency cache of the task. They still have no network.

| Tool | Settings |
| --- | --- |
| Go | `GOFLAGS=-modcacherw`, and the `GOPATH`, `GOMODCACHE` and `GOCACHE` of the task. |
| Cargo | The `CARGO_HOME` of the task and the shared `RUSTUP_HOME`. |
| npm | The cache of the task. |

### Open question

The app keeps the dependency cache of a task, and no code removes it at this time. The cache has no size limit.

## Acceptance criteria

### Agent processes

1. A fresh agent gets the task-interaction skill while its CLI tools are disabled. A formatted question keeps its original context and its decision link, and produces no answer or external action. `tests/test_worker.py`, `tests/test_engine.py`
2. A CLI timeout causes retries after 30 and 120 seconds, each with a longer deadline. Then the task shows the error. `tests/test_bug_integration.py`
3. Each CLI process runs in its actual working directory. A coding task starts in its worktree. A task with a matching registration starts classification in a private app folder. `tests/test_worker.py`, `tests/test_engine.py`, `tests/test_bug_integration.py`
4. Two tasks without a match get different app folders, and a retry uses the same folder again. Credentials, schemas and response files stay isolated from each working directory. `tests/test_worker.py`, `tests/test_engine.py`
5. Settings finds executables from the shell path and from usual desktop install locations. If the user selects a CLI that is not installed, the task stays available for a retry. `tests/test_worker.py`
6. A failed or malformed response cannot become a draft. This is also true when the CLI exits successfully with an error envelope. `tests/test_worker.py`
7. Both providers get the same role and task facts. `tests/test_worker.py`

### Commands and steps

8. A task command writes a file in its workspace, runs a fixture and returns its exit status. Access to an adjacent workspace or to a connected account fails. `tests/test_worker.py`
9. A task agent that asks for a fifth command gets one last turn with `command_budget_exhausted` and no commands left. The app uses its answer. `tests/test_bug_integration.py`
10. A run or setup request on that turn schedules a fresh run that gets the earlier results in `task.earlier_command_results`. Only the third such request fails the task. `tests/test_bug_integration.py`
11. An independent step gets its own task record and worktree, and uses the evidence of its parent. `tests/test_bug_integration.py`

### Worktrees and edits

12. Two tasks for one repository get different worktrees. A task that resumes keeps its edits. The branch and the uncommitted changes of the user do not change. `tests/test_worker.py`
13. The app rejects an invalid edit batch during validation. `tests/test_worker.py`
14. An exact-text replacement can change a 169 KiB source file, and the app saves the change for publication. `tests/test_worker.py`
15. If a passage is absent or occurs two times, the app refuses the edit, names the file and does not change it. `tests/test_worker.py`
16. The app refuses a whole-file replacement above the limit for one response, and gives its path and the limit. `tests/test_worker.py`
17. A write to an absolute path, traversal, symlink, Git metadata or credential file cannot change the checkout of the user or a different local file. `tests/test_worker.py`
18. A task can create or replace `.github/workflows/<name>.yml` and `.gitignore` in its worktree. Both appear in later file context. `tests/test_worker.py`
19. An agent cannot read or edit `.git/config`, `.env` and `.npmrc`. `tests/test_worker.py`
20. An agent can read Python source with a detector pattern or a quoted fixture with only a key header. Private-key material, credential paths, binary data and files that are too large stay excluded. `tests/test_worker.py`
21. Named and requested files come before ordinary context. The app names the check that excluded a requested file. `tests/test_worker.py`, `tests/test_bug_integration.py`
22. Finished edits that arrive with a question stay in the worktree after a decision failure and in later preparation. `tests/test_bug_integration.py`
23. A fixture CLI and temporary Git repositories can show that drafts and local changes operate correctly, without provider accounts. `tests/test_worker.py`, `tests/test_bug_integration.py`

### Sandbox

`tests/test_worker.py` shows these results on macOS. It also shows them on Ubuntu 26.04, as the service user with the hardening of the unit.

24. A command writes a file in the task folder, exits with its own status and returns its output.
25. A command cannot read a file outside the task folder through a symlink, write `.git/config` or open a network connection. It also cannot read `/etc/shadow` or see a provider token from the service environment.
26. On Linux, `/proc` is available in the sandbox.
27. Without bubblewrap, the command fails with an install instruction.

### Toolchain results

`tests/test_toolchains.py` shows these results with stubbed downloads. A person also did these checks with real downloads, on the VPS and on a Mac.

28. A Go install accepts only an archive whose SHA-256 matches the published one. It rejects archive paths outside its folder. If it fails, the previous toolchain stays in position.
29. A Rust install refuses a `rustup-init` whose checksum does not match.
30. A C install refuses a Zig archive whose checksum does not match. It puts its wrappers after the tools of the system on `PATH`.
31. On a VPS without a C compiler, `cargo test` fails because it does not find the linker `cc`. After `install c` it passes, and `cc` builds and runs a C program.
32. A fetch step accepts only the listed kinds and a folder in the worktree that contains the manifest. It runs the fixed command with network. An ordinary command that runs after it still has no network.
33. On a VPS without Go, a task asks for `install go` and `fetch go`. Then it runs `go test` in its sandbox.

### Prompt checks

34. Each agent gets its role instructions and one JSON context. Only task and decision agents get the interaction skill.
35. The server archive contains the same prompt files as the Mac app.
36. In `email-estimate`, the agent asks for the approved amount and sends no reply.
