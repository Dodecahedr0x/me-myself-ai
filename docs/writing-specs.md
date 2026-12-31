# How to write a specification

Each feature of the app has a specification in [docs/specs](specs/README.md). Write each specification in ASD-STE100 Simplified Technical English (STE). Put a minimum of one Mermaid diagram in each specification.

`scripts/check_specs.py` finds the errors that a script can find. `tests/test_specs.py` runs it in the fixture suite, thus a pull request with an incorrect specification fails.

## Procedure

1. Find the feature in the [coverage table](specs/README.md). If the table does not contain the feature, make a new specification and add it to the table.
2. Write the specification before you write the code.
3. Use the format below.
4. Run `python3 scripts/check_specs.py docs/specs/<name>.md` and correct each problem.
5. Read the text again. Make sure that it obeys the rules that the script does not examine.

## Format

| Part | Content |
| --- | --- |
| `# Title` | The name of the feature. |
| `**Status**` | Implemented, partly implemented or draft. Also the related [user stories](user-stories.md) and specifications. |
| `## Purpose` | The result that the user gets. |
| Mermaid diagram | The flow, the states or the messages between the parts. The diagram and the text must agree. |
| Behavior sections | What the app does. Include failures, retries and permission limits. |
| `## Acceptance criteria` | A numbered list. Each item is one result that a test can show. Name the test file or the [evaluation scenario](specs/evaluations.md). |
| `## Not implemented` | Planned behavior. Do not mix it with behavior that operates now. |

Do not change a heading without a good reason. Code and other documents have links to the headings.

## Rules that the script examines

- A sentence has a maximum of 25 words. A code span, a quoted text and a link each count as in the script.
- A paragraph has a maximum of 6 sentences.
- Do not use semicolons or contractions.
- Do not use the words in the `WORDS` table of the script. The table gives an alternative for each word.
- Each link and each heading in a link exists.
- Each source file is in the coverage table.

## Rules that you must examine

- An instruction has a maximum of 20 words and tells the reader to do one thing. Start it with the verb.
- Use the active voice. Say which part does the action: the app, the agent, the user or the owner instance.
- Use these verb forms only: infinitive, imperative, simple present, simple past, simple future, and past participle as an adjective.
- Do not use an -ing word as a verb. An -ing word is correct in a technical name, for example "polling interval".
- Use one word for one meaning. Do not use a second word for the same thing.
- A noun cluster has a maximum of three words. Use "of", "for" or a hyphen to divide a longer one.
- Keep the articles "the" and "a", and keep "that" after "make sure".
- If an action has a condition, write the condition first.
- Write one topic in each paragraph. Use a list or a table for three or more parallel facts.

## Technical names and technical verbs

STE lets a project use its own technical names and technical verbs. These are ours. Use them with this meaning only.

| Name | Meaning |
| --- | --- |
| task | One item of work. One agent does it. On the board it is a ticket. |
| agent | One run of Claude Code or Codex that the app starts for one task. |
| orchestrator | The Hermes agent of the app. It finds work and dispatches tasks. |
| proposal | The exact external write that an agent prepared. |
| dry mode | The default mode. Each external write must have an approval. |
| receipt | The record of a completed external write. |
| instance | One installation of the app, on a Mac or on a server. |
| owner | The one instance that can do work on a task or a connection. |
| connection | One account or one source that the app reads. |
| worktree | The private Git copy for one task. |

Technical verbs: approve, authenticate, build, cancel, click, clone, commit, connect, deploy, dispatch, download, fetch, install, log, merge, pair, poll, publish, push, retry, review, sign in, snooze, sync, upload.

## The standard

ASD owns the copyright of the [ASD-STE100 standard](https://www.asd-ste100.org/). You can request a copy free of charge. This repository does not contain the STE dictionary, and the script is not a full STE checker. Use the standard if you must know that a word is approved.
