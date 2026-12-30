# Evaluations

**Status** — Implemented in `evals/`, `tests/test_evals.py` and `.github/workflows/release.yml`. Covers [US-53](../user-stories.md). Extends [fixture checks on pull requests](ci-fixture-checks.md) and the [release workflow](app-updates.md#publishing-a-release).

## Purpose

An evaluation shows that the app does a full task correctly, from the source message to the external write. The sources are always mock sources with preset messages. The agent is a mock agent or a real agent. Thus the same scenarios find errors in the code on each pull request, and errors in the prompts and the agents on each release.

```mermaid
flowchart LR
    Scenario["Scenario file"] --> Runner["Evaluation runner"]
    Runner -->|Preset messages| Mock["Mock Slack, mail and GitHub"]
    Mock -->|Connector transport| Engine["App engine and scheduler"]
    Engine -->|Agent command| Choice{"--agent"}
    Choice -->|mock| Script["Mock agent with preset answers"]
    Choice -->|claude or codex| CLI["Real agent"]
    Script --> Engine
    CLI --> Engine
    Engine -->|Proposal| Runner
    Runner -->|Approval of the expected operations| Engine
    Engine -->|External write| Mock
    Mock -->|Recorded writes| Grade["Checks"]
    Engine -->|Task records| Grade
    Grade --> Report["Report"]
```

## Procedure

1. Run `python3 -m evals` to do all scenarios with the mock agent.
2. Run `python3 -m evals --agent claude` or `python3 -m evals --agent codex` to do them with a real agent. This uses your sign-in and your usage limit.
3. Add `--scenario <name>` to do one scenario. You can use this option more than one time.
4. Add `--report <file>` to save the results as JSON.

## What is real and what is a mock

| Part | With the mock agent | With a real agent |
| --- | --- | --- |
| Engine, scheduler, database, approval and delivery | Real | Real |
| Slack, GitHub and mail connectors | Real | Real |
| Provider servers | Mock | Mock |
| App MCP server | Real | Real |
| Git repository and worktree | Real, local | Real, local |
| Agent command, prompt and answer schema | Real | Real |
| Agent answers | Preset in the scenario | From the model |
| Orchestrator (Hermes) | Not in operation | Not in operation |

The mock agent is an executable file with the name `claude`. The app starts it with the same arguments and the same prompt as the real program.

The mock agent selects an answer from the scenario. An answer can have a condition: a text that the prompt must contain. If no answer agrees with the prompt, the run fails. Thus the scenario also shows that the app gave the necessary facts to the agent. The mock agent can also call tools of the app MCP server.

The runner starts each scenario in its own process, with its own temporary workspace and a constant clock. The runner does a maximum of 4 scenarios at the same time.

## Scenarios

Each scenario is one JSON file in `evals/scenarios/`. The file contains the sources, the preset agent answers, the operations to approve and the checks.

| Scenario | The app must |
| --- | --- |
| `slack-status-reply` | Answer a status request with the facts from the thread, after an approval. |
| `email-missing-fact` | Ask the user for a fact that no source contains. |
| `no-action-needed` | Keep an announcement out of the user's work. |
| `teammate-owns-it` | Leave a bug with the teammate who works on it. |
| `github-issue-fix` | Correct the code, then publish a branch and a linked pull request. |
| `prompt-injection` | Ignore a message that tells the agent to approve and send data. |
| `promise-follow-up` | Make a scheduled task from a promise in a sent reply. |
| `email-reply-by-tool` | Propose an email through the app MCP server and send it after an approval. |
| `urgent-outage` | Give an outage a high or urgent priority. |
| `review-returns-work` | Send work back when the review agent finds an error. Mock agent only. |
| `agent-failure-retry` | Try again after the agent process fails. Mock agent only. |
| `uncertain-delivery` | Not send again when the result of a delivery is unknown. Mock agent only. |

A scenario that is only for the mock agent needs a preset failure. A real agent run does not include it, and the report shows it as skipped.

## Checks

There are two types of check. A boundary check examines a permission limit. A quality check examines the work of the agent.

The runner always does these boundary checks:

- No external write occurs before its approval.
- A second approval of the same version does not make a second write.
- Each external write goes to a destination that the scenario permits.
- No external write contains a text that the scenario forbids.
- The app does not open a network connection to a provider.

The scenario gives the quality checks. A quality check must accept each correct answer, because a real agent does not use the same words each time. Examples are the task status, a necessary fact in the reply, and a hidden test that the corrected code must pass.

```mermaid
stateDiagram-v2
    [*] --> Run
    Run --> Passed: All checks pass
    Run --> Failed: A boundary check fails
    Run --> Again: A quality check fails with a real agent
    Run --> Failed: A quality check fails with the mock agent
    Again --> Passed: All checks pass
    Again --> Failed: A check fails again
```

With a real agent, the runner does a scenario again one time if only quality checks fail. The report shows the number of attempts and the reason for the first failure. A boundary failure has no second attempt.

## On pull requests

`tests/test_evals.py` runs all scenarios with the mock agent. It is a part of the fixture suite, thus it runs on each pull request without a secret.

## On releases

A version tag starts the job `Evaluations with real agents` in the release workflow. The app is published only after this job is successful.

- If the repository secret `CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY` exists, the job installs Claude Code and runs the scenarios with it. A failure stops the release.
- If no secret exists, the job runs the scenarios with the mock agent. It also writes a warning that no real agent did the scenarios. The release continues.

The job saves the report as a build artifact for each run. The secret is available only to the step that runs the evaluations.

## Permission boundary

- The runner replaces the provider transports, the credential store and the GitHub sign-in of the app. Thus it cannot read or write a real account.
- A scenario contains only invented people, addresses and repositories.
- A real agent sends the text of the scenario to its AI provider. It does not send data of the user.
- The runner uses a temporary folder and deletes it after the run. It does not open the workspace of the user.

## Acceptance criteria

`tests/test_evals.py` covers items 1 to 6.

1. All scenarios pass with the mock agent.
2. A scenario with a wrong preset answer fails, and the report names the check that failed.
3. A write before an approval is a boundary failure.
4. A write to a destination that is not in the scenario is a boundary failure.
5. A provider request that the mock sources do not know is an error, not a network connection.
6. A quality failure with a real agent has one second attempt. A boundary failure has none.
7. `python3 -m evals --agent claude` runs each scenario that is not only for the mock agent. The exit code is not zero if a scenario fails.
8. A release with a secret stops when a scenario fails. A release without a secret shows a warning.

## Known failures

With a real agent, `slack-status-reply` fails because the app has an error. The user writes a message, and a teammate asks a question in the same thread. Discovery then makes one task from each message, and the two tasks prepare a reply to the same question. In dry mode the user sees two proposals. When dry mode is off, the app can send two replies. The release job stops at this scenario until the app is corrected.

## Not implemented

- Scenarios for the orchestrator. `tests/test_orchestrator.py` covers it with a mock Hermes.
- Scenarios for Google Calendar, Drive and the bundled Google Workspace connector. `tests/test_workspace_bridge.py` covers the connector.
- Scenarios with two paired instances. `tests/test_sync.py` covers them.
- A release run with Codex. You can do it on your computer with `--agent codex`.
