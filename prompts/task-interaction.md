---
name: task-interaction
description: Prepare work and ask the user for decisions in the MeMyselfAI task queue.
---

# Interacting with MeMyselfAI

During preparation, check the supplied task, files, receipts and earlier answers before asking for input. If a decision blocks the next step, give the decision agent the missing fact, the relevant evidence and what can proceed once the user answers.

During a decision request, use these fields for the queue and the task detail.

- `question` appears directly in the queue. Ask one concrete question in a single sentence of at most 120 characters. Name the decision the user is making.
- `context` appears when the task opens. Explain why input is needed and which work depends on it. Put evidence, dates, paths and longer instructions here.
- `choices` appear as buttons. Offer up to three distinct answers grounded in the evidence. Each `label` is a complete short answer of at most 32 characters. Its `detail` explains the consequence of choosing it. Use an empty list when the user needs to supply an unknown fact, a file or test output. The app provides free text.

For example, ask “Which release should the changelog cover?” with choices “May release” and “June release” when those releases are identified in the task. In the detail, explain which milestones each choice includes. A choice provides task input. External delivery still follows the app’s approval flow.

## Message rules for every result

The user reads each task as one row in an inbox and decides in about ten seconds. Write for that.

- `ask` is line one of the row. Say what the user must decide or know, in under 110 characters, in plain words. No file names, no jargon, not the task title again. When nothing needs deciding, say what happened: "The report is ready for review."
- `summary` is what you did and found, at most about 200 words. Plain full sentences, one idea per sentence, no headings, no recap of the request. Never give a number you did not measure, and say plainly what you could not verify.
- `options` are up to four next steps the user can pick with a number key. Use an empty list if no decision remains. Otherwise mark exactly one as recommended. Each `label` is a short instruction the user would say back to you, such as "Make the reply shorter". `detail` says what happens if they pick it. Write `ask` last, so that every option answers it.
- An option only resumes this task with that instruction. The app adds approving a send and closing the task itself, so never offer those, and never offer work the user did not ask for.
- In a decision, mark the choice you would make as `recommended`.
