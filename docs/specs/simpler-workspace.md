# A simpler workspace: four places, trust from the card, a short first run

**Status** — Implemented in the desktop app. Covers [US-49, US-50 and US-51](../user-stories.md), and extends US-12, US-20, US-32 and US-37. It replaces the Overview page, the sidebar and the opening page described in earlier specs. Where another spec disagrees with this one about navigation, wording or how trust is granted, this one holds.

## Intent

The user should be able to leave the app closed. When they do open it, they should see what needs them and nothing else. Granting trust is what makes the inbox shorter over time, so it happens where the evidence is: on the approval.

## Four places

The sidebar has four entries. Each remembers nothing and opens its first tab. The other pages are tabs inside them. Every earlier address (`#tasks`, `#connections`, `#policies`…) still opens the same content, now as a tab.

| Place | Tabs | Address |
| --- | --- | --- |
| **Inbox** | — | `#inbox`, and any unknown address, including the old `#overview` |
| **Work** | Board, List, Activity | `#board`, `#tasks`, `#activity` |
| **Memory** | Context, Learned, Skills & style | `#context`, `#learned`, `#skills` |
| **Settings** | Connections, Projects, Trust, Agents, Instances, General, Setup | `#connections`, `#projects`, `#policies`, `#settings?tab=agents`, `#settings?tab=instances`, `#settings?tab=general`, `#setup` |

- The app opens on the **Inbox**.
- **Overview is gone.** Its chat is the pinned row of the Inbox. Its counts and charts are removed, with the activity report endpoint that fed them. "What's stuck?" and "What's on my plate?" remain as quick prompts in the chat.
- **Style suggestions waiting for a decision** are counted on the Memory entry and on its Skills & style tab. **Suggested tasks** stay under Work → List.
- The sidebar footer is the one place that shows the selected agent and the delivery mode. In windows where the sidebar is hidden, the toolbar shows the delivery mode instead. Turning on live mode shows in amber.
- **App testing** (run checks, report a finding, connect the app repository) moved from the task list to Settings → General.

## Nothing needs you

An empty Inbox says what was handled without the user. It lists up to five tasks that finished since the user was last here, or in the last 24 hours when they have not been away for 30 minutes, and links to the rest. With nothing to list, it only says that agents keep working. "Last here" is the last time the page was visible, kept in the browser.

## The approval card

The message comes first. For a proposal waiting for approval, the card shows, in order:

1. Line one, the status and the title.
2. A warning, only when agent review did not pass this version or did not run.
3. **To** and **From**, the subject when there is one, and the full proposed content. Promises it makes follow. This block is never collapsed. The small line under it names the action and the version.
4. The numbered options.
5. The agent's summary, then the details, collapsed: headed "Agent review and rules".

**E** and the approve number work only while block 3 is rendered in full.

## Trust

Trust says what may go out without asking. It is granted per project, kind of work and action, for example *replies* for *status* work in *Atlas*.

### Granting it on a card

An approval card offers **Always … like this in <project>** below **Approve and send this version**. It is never the recommended option. It opens a confirmation that names the project, the kind of work and the action, and says what still asks. Confirming sends the version on screen, then trusts later ones.

The option is not offered when:

- the proposal makes a promise. Promises always ask, unless the user sets a rule for commitments by hand;
- the version did not pass agent review, or was prepared by an instance that went silent;
- the task is a sample;
- a rule leaves that kind of work to the user, or it is already trusted.

After five uncorrected deliveries of one kind in 30 days, the option says so. Settings → Trust lists the same [candidates](context-and-schedules.md#handoff-candidates).

### What a grant covers

A grant is stored on the rule for that project and kind as `operations`, the list of trusted actions. The rule's mode stays **Ask me first**. So a grant for replies never covers a branch, a merge or a decision the agent would otherwise ask about, and an older paired instance that does not know the field keeps asking.

**A grant never releases work the user has not seen.** Every other proposal waiting at that moment is marked in `held_proposal` and still needs approval, even after it is put off until later or finishes agent review. Only proposals prepared later go out alone.

### Dry mode

Dry mode is the master pause: while it is on, every external write waits, whatever has been trusted. This contract is unchanged.

Granting trust while dry mode is on therefore ends dry mode, and the confirmation says so before anything changes. The service refuses a grant in dry mode that does not carry that confirmation. Ending dry mode this way changes as little as possible:

- `auto_repository` is set to false, so ready pull requests and new issues still ask. Turning on live mode in Settings keeps its earlier behavior, where these go out alone. A switch in Settings → Trust controls it either way.
- Rules the user had already set to **Send without asking** start to apply. The confirmation lists them.
- It is refused while a paired instance runs a version that would not respect `held_proposal`, with a message naming the instance to update.

### Settings → Trust

One page replaces Settings → Delivery and Decision rules. It holds the dry mode choice, the repository switch (shown in both modes, so it can be set before going live), the candidates, and every rule. A grant shows what it covers and has **Ask me first**, which takes it back at once. Dry mode can be turned on again there without a confirmation.

## One set of words

| Use | Not |
| --- | --- |
| task | ticket |
| Needs you | Human review, Needs attention, Waiting for you |
| Needs approval, Needs answer, Done | Awaiting approval, Needs an answer, Completed, Finished |
| your assistant | Hermes, the orchestrator |
| Ask me first, Send without asking, Leave to me | Require review, Allow autonomous handling |

Hermes is still named in Settings → Agents, because the user signs it in and can open its dashboard. Specs, the code and tool names keep their own terms.

## First run

A new workspace opens on the Inbox with one card in place of the list, and asks for one thing: an account.

1. **Connect one account.** GitHub in one click when the GitHub CLI is signed in, otherwise GitHub, Google and Slack. One line under it says whether the task agent is ready. If it is not, that line has its **Sign in** button.
2. **Reading.** Once an account is connected, the card says how many items were read and how many became tasks, and that the first draft appears here.
3. **The first row that needs the user** replaces the card. So does the first finished task.

If the reading finds nothing to do, the card says so and offers **New task**. Servers, projects, rules and the rest are not mentioned. They stay in Settings → Setup. The card can be dismissed. After that, or once work exists, a required step that stops being ready shows the existing compact setup card instead.

A new Gmail account is read back three hours, as before. If those hold nothing from other people, the first read widens to one day, then three. Later reads are unchanged.

## Acceptance criteria

Service rules are verified in `tests/test_trust.py`. The rest was checked in a browser with fixture data.

- Granting trust for a reply sends that version once, stores `reply` on the rule, and a later reply of that kind in that project is sent alone. A later branch, a reply in another project, and a reply with a promise each wait.
- Another proposal of the same kind that was already waiting is not sent. Approving it by hand still works.
- In dry mode a grant without the confirmation is refused and changes nothing. With it, dry mode ends, and a ready pull request and a new issue still wait.
- Turning dry mode back on holds everything, including trusted work.
- A grant for an older version, a promise, a sample, an unreviewed version, or a kind left to the user is refused.
- A grant in dry mode is refused while a paired instance does not support it.
- **Ask me first** takes a grant back.
- The sidebar has four entries. Every earlier address opens its content under the right place, and `#overview` opens the Inbox.
- The approval card shows the recipient and the message above the options, and **E** approves only with them on screen.
- A fresh workspace shows the one-account card. Connecting an account moves it to Reading, and the first row that needs the user replaces it.
- A first Gmail read with nothing from other people in three hours looks back one day, then three. A second read does not.
- At 390 pixels wide, every place, tab and option is reachable.
