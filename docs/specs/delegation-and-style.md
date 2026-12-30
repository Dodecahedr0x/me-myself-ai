# Decision rules, writing style, and trust

**Status**: Partly implemented. [Not implemented](#not-implemented) lists the remaining part. Covers [US-06, US-10 through US-12, and US-14](../user-stories.md).

## Purpose

The user decides which work the agents can finish without a question. The user also teaches the agents a writing style. The app asks only when a rule, a commitment or missing information makes the answer of the user necessary.

## How the user delegates decisions

The app classifies each decision by project and type. One task can contain more than one decision. For example, a reply that gives a status and promises a fix on Friday contains a status update and a commitment.

In the dashboard, the user can give a rule to each project and each type of decision:

| Rule | Effect outside dry mode |
| --- | --- |
| **Send without asking** | The agents handle this work autonomously |
| **Ask me first** | Each action must have a review by the user. This is the default. |
| **Leave to me** | The user makes the decision |

The app shows the categories and the rules that apply to each proposal.

```mermaid
flowchart TD
    Action["An agent prepared an external write"] --> Dry{"Dry mode on?"}
    Dry -- Yes --> Ask["The user reviews the exact version"]
    Dry -- No --> Clear{"Project and type clear?"}
    Clear -- No --> Ask
    Clear -- Yes --> Rules{"Do the rules permit the full action?"}
    Rules -- "One rule needs a review" --> Ask
    Rules -- "Yes, with the text and each commitment" --> Again["The app checks the current rules at dispatch"]
    Again -- "The rules changed" --> Ask
    Again -- "Still permitted" --> Send["The app sends"]
    Ask -- "The user approves" --> Send
```

- Dry mode has priority over all rules. In dry mode, each external write must have a confirmation from the user.
- Outside dry mode, the app sends autonomously only when the rules authorize the full action. The full action includes the text and each commitment in it.
- If one applicable rule needs a review, the app asks the user. The app also asks if the project or the type is not clear.
- The app checks the current rules again at dispatch. Thus a pending draft obeys changes that the user made to the settings.
- Merges of ready pull requests and new issues have [a separate switch](simpler-workspace.md#dry-mode).

## Learning the user's writing style

The app reads feedback from the user and posts that the user wrote before. Each time, an agent examines that material for style guidance that the app can use again. The app keeps the approved guidance in a local style file that a person can read. Later task agents read this file when they draft posts.

For example, “Please lead with the answer in review comments” can become guidance for GitHub reviews only. A correction to a delivery date can give context for a task without a writing preference.

```mermaid
stateDiagram-v2
    [*] --> Pending: Agent suggests a rule from an instruction or a past post
    Pending --> Active: User approves
    Pending --> Rejected: User declines
    Active --> Reverted: User reverts
    note right of Pending: Agents do not apply the rule
    note right of Active: Agents apply the rule to later drafts
```

- **Same review for all.** Explicit standing instructions and preferences that an agent found in past posts go through the same review.
- **What the review shows.** The review shows the proposed text, its scope and the cause of the suggestion.
- **Approval.** A change becomes part of the shared style only when the user approves it. Agents then apply it to later drafts.
- **More than one suggestion.** The app keeps all suggestions that different task agents make at the same time.
- **Correct author.** The app gives each example its actual author. Thus a quoted reply or a generated draft cannot become evidence of the style of the user.

An agent asks a specific question each time that an answer can improve a decision, a deliverable or a style rule. The question explains what the answer changes. Independent work continues while the agent waits for the answer. For example, the user writes “less formal here.” The agent asks if this applies to this thread, this project or all Slack replies.

## Questions and changed commitments

The app sends each question to a decision agent. The decision agent gets the project, the type of decision, the related context, and the steps that depend on the answer.

- **Dry mode.** The decision agent asks the user in the dashboard.
- **Outside dry mode.** The decision agent obeys the rules of the project for that type of decision.
- **Dependent steps.** These steps stop until the user answers. This includes steps in other tasks that need the same answer.
- **Independent steps.** These steps continue, also in a task that is partly blocked.
- **After the answer.** The app records the answer with the decision. Each affected step starts again when it has no other open dependency.

For example, a dependency is late, and the promised delivery on Friday is at risk:

```mermaid
sequenceDiagram
    participant T as Task agent
    participant D as Decision agent
    participant U as User
    T->>D: Is an update to the recipient necessary?
    Note over T: The commitment stays visible and independent work continues
    D->>U: What must happen to the Friday delivery?
    U->>T: Propose Monday
    T->>U: The exact outbound message
    U->>T: Confirm the message in dry mode
```

The task agent raises a decision about an update to the recipient. In dry mode, the decision agent asks the user what to do. The existing commitment stays visible, and work on the parts without a dependency can continue. If the user selects Monday, the agent drafts the update. It then shows the exact outbound message for the dry-mode confirmation.

## Leaving dry mode

The user decides when to start autonomous delivery, after a review of evidence in three areas:

| Area | Evidence |
| --- | --- |
| **Coverage** | The user compares the tasks that the app found and did with the related activity that the user examined. This includes missed tasks that the user identified. |
| **Quality** | The user looks at the deliverables, the evidence of completion and the important corrections. |
| **Style** | The user compares outgoing drafts with the approved style file, and looks at the edits that the user made to the text. |

The evidence is for each project and each type of decision. Thus the user can give authority where the results are good enough. A quiet queue or many unchanged drafts are not sufficient evidence of coverage.

Settings → Trust lists [handoff candidates](context-and-schedules.md#handoff-candidates) with their numbers of deliveries and corrections. The user can also [grant trust on an approval](simpler-workspace.md#trust). A grant covers one kind of action in one project. It ends dry mode only when the confirmation says so.

## Acceptance criteria

1. The same type of status update can run autonomously in one project and wait for a review in a different project. When the user starts dry mode, both wait before the app posts them (`tests/test_engine.py`, `tests/test_trust.py`).
2. A project permits routine replies, but asks for a review of commitments. A person adds “I'll fix it Friday” to a routine reply. The full message then goes to a review. When the app delivers the authorized message, it creates the [follow-up task](task-execution.md) (`tests/test_engine.py`).
3. An explicit instruction (“lead with the answer in all my emails”) does not change the approved style while its review is pending (`tests/test_engine.py`).
4. The same preference from past emails also does not change the approved style while its review is pending.
5. After the approval, in each of these two cases, a new task agent applies the rule to its next email draft.
6. Before the user starts autonomous delivery, the user can identify a missed task and examine work that needed correction. The user can also compare drafts with the approved style.
7. A metric alone never changes the delivery permissions (`tests/test_context.py`, `tests/test_trust.py`).
8. In dry mode, a question about tone and a question about a late dependency both reach the user through a decision agent. The affected text and the changed promise wait. An independent test run continues.
9. The answer to the tone question starts only the steps that depended on that answer, and sends no message (`tests/test_engine.py`).

## Not implemented

- The dashboard does not collect the evidence for coverage, quality and style in one view for each project and type of decision. Settings → Trust shows only the numbers of the handoff candidates.
- The app does not compare outgoing drafts with the approved style file. The user must compare them.
