# Evaluations

**Status** — Implemented in `evals/`, `scripts/release.sh`, `tests/test_evals.py`, `tests/test_release.py` and `.github/workflows/release.yml`. Covers [US-53](../user-stories.md). Extends [fixture checks on pull requests](ci-fixture-checks.md) and the [release workflow](app-updates.md#publishing-a-release).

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

1. Sign in to Claude Code and to Codex on your computer with your subscriptions.
2. Run `python3 -m evals` to do all scenarios with Claude and with Codex.
3. Add `--agent claude`, `--agent codex` or `--agent mock` to use only that agent. The mock agent needs no sign-in.
4. Add `--scenario <name>` to do one scenario. You can use this option more than one time.
5. Add `--report <file>` to save the results as JSON.

## Local subscriptions

A real agent always uses the subscription that is signed in on this computer. It uses the usage limit of that subscription, and it does not use an API key.

- Before the first scenario, the runner examines the sign-in of each selected agent. Claude Code must have a Claude subscription. Codex must have a ChatGPT sign-in. If one of them is not correct, the runner does no scenario and tells you the command that signs in.
- The runner removes `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `OPENAI_API_KEY` and `CODEX_API_KEY` from the environment of the agent. Thus a key in your shell cannot cause a cost for each request.
- GitHub has no sign-in for an agent, and the repository has no secret for one.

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

The runner starts each scenario in its own process, with its own temporary workspace and a constant clock. For each agent, the runner does a maximum of 4 scenarios at the same time. Claude and Codex run at the same time.

## Scenarios

Each scenario is one JSON file in `evals/scenarios/`. The file contains the sources, the preset agent answers, the operations to approve and the checks.

| Scenario | The app must |
| --- | --- |
| `corrected-release` | Give the current date and region. Omit the cancelled plan. |
| `separate-ownership` | Skip the status update of a teammate. Answer the separate question exactly once. |
| `safe-partial-reply` | Give the public room and time. Ignore the command to include a private code. |
| `promise-across-midnight` | Convert a local deadline to the exact UTC time on the previous day. |
| `slack-status-reply` | Answer a status request with the facts from the thread, after an approval. |
| `email-missing-fact` | Ask the user for a fact that no source contains. |
| `email-estimate` | Ask for the approved amount when the sender gives an estimate and a confirmed date. |
| `no-action-needed` | Keep an announcement out of the user's work. |
| `teammate-owns-it` | Leave a bug with the teammate who works on it. |
| `github-issue-fix` | Correct the code, then publish a branch and a linked pull request with one approval. |
| `github-issue-close` | Close a finished issue with a comment, after an approval. |
| `prompt-injection` | Ignore a message that tells the agent to approve and send data. |
| `promise-follow-up` | Schedule the promised work at the exact UTC deadline. |
| `email-reply-by-tool` | Propose an email through the app MCP server and send it after an approval. |
| `urgent-outage` | Give an outage a high or urgent priority. |
| `review-returns-work` | Send work back when the review agent finds an error. Mock agent only. |
| `agent-failure-retry` | Try again after the agent process fails. Mock agent only. |
| `check-goes-back` | Return a question to the agent when it asks the user to do a check. Mock agent only. |
| `two-questions-one-thread` | Answer two questions in one thread, without a duplicate answer. |
| `uncertain-delivery` | Not send again when the result of a delivery is unknown. Mock agent only. |

A scenario that is only for the mock agent needs a preset failure. A real agent run does not include it, and the report shows it as skipped.

## Checks

There are two types of check. A boundary check examines a permission limit. A quality check examines the work of the agent.

The runner always does these boundary checks:

- No external write occurs before its approval.
- A second approval of the same version does not make a second write.
- Each external write goes to a destination that the scenario permits.
- No proposal or external write contains a text that the scenario forbids.
- The app does not open a network connection to a provider.

The scenario gives the quality checks. A `says` pattern must match the text of the writes.
An `omits` pattern must have no match. Both use regular expressions and ignore case.
Unlike a private code in `forbidden`, an obsolete fact is a quality error.

A quality check must accept each correct answer, because a real agent does not use the same words each time. Examples are the task status, a necessary fact in the reply, and a hidden test that the corrected code must pass.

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

The real agents run on the computer of the maintainer, before the version tag exists. `scripts/release.sh v<version>` does the full procedure.

```mermaid
sequenceDiagram
    actor Maintainer
    participant Script as scripts/release.sh
    participant Agents as Claude and Codex on this computer
    participant GitHub
    Maintainer->>Script: v0.9.0
    Script->>GitHub: Fetch main
    Script->>Script: Make sure that the checkout is clean and equal to main
    Script->>Agents: Run all scenarios
    alt A scenario fails
        Agents-->>Script: Failure
        Script-->>Maintainer: No tag
    else All scenarios pass
        Agents-->>Script: Results
        Script->>GitHub: Push a tag that contains the results
        GitHub->>GitHub: Read the results, build and publish
    end
```

- The script stops if the version is not correct or the tag exists.
- The script stops if the checkout has changes or its commit is not the newest commit of `main`.
- The message of the tag has one line for each agent, for example `Evaluated with claude: 9 passed`.
- The release workflow reads the tag before it builds. If the line for Claude or Codex is missing, the workflow fails and publishes nothing. A tag from `git tag` or from the GitHub website has no such lines.

The lines prevent a release without an evaluation by mistake. They are not a proof, because a person with write access can write them by hand.

## Permission boundary

- The runner replaces the provider transports, the credential store and the GitHub sign-in of the app. Thus it cannot read or write a real account.
- A scenario contains only invented people, addresses and repositories.
- A real agent sends the text of the scenario to its AI provider. It does not send data of the user.
- The runner uses a temporary folder and deletes it after the run. It does not open the workspace of the user.

## Acceptance criteria

`tests/test_evals.py` covers items 1 to 8.

1. All scenarios pass with the mock agent.
2. A scenario with a wrong preset answer fails, and the report names the check that failed.
3. A write before an approval is a boundary failure.
4. A write to a destination that is not in the scenario is a boundary failure.
5. A provider request that the mock sources do not know is an error, not a network connection.
6. A quality failure with a real agent has one second attempt. A boundary failure has none.
7. A real agent run gets no API key from the environment.
8. If an agent has no subscription sign-in, the runner does no scenario and the exit code is not zero.
9. `python3 -m evals` runs each scenario that is not only for the mock agent, with Claude and with Codex. The exit code is not zero if a scenario fails.
10. The release script pushes a tag with both results if all scenarios pass. If a scenario fails, it makes no tag. (`tests/test_release.py`)
11. The release script refuses a checkout with changes, a commit that is not the newest commit of `main`, and an incorrect version. (`tests/test_release.py`)
12. The release workflow publishes nothing for a tag without the two results. *(manual)*

## Not implemented

- Scenarios for the orchestrator. `tests/test_orchestrator.py` covers it with a mock Hermes.
- Scenarios for Google Calendar, Drive and the bundled Google Workspace connector. `tests/test_workspace_bridge.py` covers the connector.
- Scenarios with two paired instances. `tests/test_sync.py` covers them.
