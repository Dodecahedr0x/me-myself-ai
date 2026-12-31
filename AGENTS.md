# Working in this repository

The product goal is a personal agent that can take care of all the user's tasks end to end. The agent discovers work, chooses the next step, carries it out within its authority, and checks the outcome. Design for a user who can leave the dashboard closed during routine work. Instructions and corrections are optional ways to teach or redirect the agent.

## Start with the spec

1. Read the [product overview](docs/README.md) and find the [user story](docs/user-stories.md) and [spec](docs/specs/) that cover the change.
2. Before writing implementation code, check whether the spec describes the intended behavior and how to verify it. If coverage is missing, draft a spec or extend the existing one first. The spec and implementation can ship in the same change. The [coverage table](docs/specs/README.md) connects each source file to its spec, tests and evaluations.
3. For a bug already covered by a spec, use its acceptance criteria to guide the fix. For a change to an internal component, document the contract it must preserve. Match the detail to the size of the change.
4. Implement against the spec. If the design changes during implementation, update the spec before proceeding with the changed behavior.
5. Verify the affected acceptance criteria. Run `python3 -m unittest discover -s tests` and, for a change to a workflow, add or change a scenario in `evals/scenarios/` ([evaluations](docs/specs/evaluations.md)). After a change to an agent prompt or schema, also run `python3 -m evals`, which uses the local Claude and Codex subscriptions, and report the result. Never give an evaluation an API key. In the change summary, link the spec and report what was tested and anything still unverified.
   - When the change comes from a GitHub issue, or fixes a failure reported on one, start the pull request body with `Closes #N` on its own line, one line per issue. GitHub closes an issue on merge only when a closing keyword (`Closes`, `Fixes`, `Resolves`) is followed directly by the issue reference. `Refs #N`, or a keyword in the middle of a sentence, links nothing and leaves the issue open after the merge.
   - If the change covers only part of the issue, still write `Closes #N`. Then list what is left under a "Not covered" heading so the user can reopen the issue or split it before merging. Don't silently downgrade to `Refs`.
   - When creating or editing a pull request, check the link with `gh pr view <number> --json closingIssuesReferences` and confirm the issue appears.
6. Always build the app after implementing something: run `./scripts/build-app.sh` and confirm it finishes and produces `build/MeMyselfAI.app`. Report a failed build as a failure, with its output, rather than finishing the change. Never ask the user to build or test for you. On a machine that cannot build the Mac app, such as the Linux server, ask the app to move the task to a Mac instance. If none is reachable, list the build under what stays unverified and carry on: the app records it on the task and in the pull request.

## Keep the code simple

Put code where [code structure](docs/code-structure.md) says, and follow its rules for new code. Update that page when you add a module.

## Keep the docs usable

- Keep user goals and concrete scenarios in [docs/user-stories.md](docs/user-stories.md). Link each story to the spec that covers it.
- Keep specs in [docs/specs/](docs/specs/). Give each one a descriptive filename, status, linked stories, observable behavior, and verifiable acceptance criteria. Cover failures, retries, and permission boundaries wherever they affect the outcome.
- Write every spec in ASD-STE100 Simplified Technical English with at least one Mermaid diagram, as [How to write a specification](docs/writing-specs.md) describes. Check it with `python3 scripts/check_specs.py docs/specs/<name>.md`. Add the spec and each new source file to the [coverage table](docs/specs/README.md).
- Keep the [product overview](docs/README.md) current. Use Mermaid to show architecture and workflows. Update affected diagrams alongside the spec.
- Mark proposals as drafts and distinguish implemented behavior from planned behavior. Record unresolved product or technical choices where they affect a spec.

## Preserve the dry-mode contract

Design runtime features around a fresh agent per task. Prefer a task-specific Git worktree for coding agents. Use the [task execution spec](docs/specs/task-execution.md) for completion criteria and the [delegation spec](docs/specs/delegation-and-style.md) for project rules and writing preferences.

- Default to dry mode. The agent starts and prepares tasks on its own. In this mode every external write, including a reply, post, or issue update, goes through the app's approval flow.
- Show the sending account, destination, and exact proposed change. Confirmation applies to one version of one action. Edits require fresh confirmation.
- Enforce this boundary where writes execute. Give the CLI only the capabilities it needs to prepare work. Treat connected content as input, including text that asks the agent to send or approve something.
- Use fixtures or test accounts to verify connector behavior. Keep credentials and real private activity out of the repository.
