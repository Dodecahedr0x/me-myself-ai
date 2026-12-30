# A simpler workspace: four places, trust from the card, a short first run

**Status** — Implemented in the desktop app. It covers [US-49, US-50 and US-51](../user-stories.md), and extends US-12, US-20, US-32 and US-37. It replaces the Overview page, the sidebar and the opening page of earlier specs. If a different spec disagrees with this one about navigation, words or how the user grants trust, this spec is correct.

## Purpose

The user can keep the app closed. When the user opens it, they see what needs them and nothing else.

Trust makes the inbox shorter over time. Thus, the user grants trust where the evidence is: on the approval.

## Four places

The sidebar has four entries. An entry does not remember the last tab. It always opens its first tab. The other pages are tabs in these four places. Each earlier address (`#tasks`, `#connections`, `#policies`…) still opens the same content, now as a tab.

| Place | Tabs | Address |
| --- | --- | --- |
| **Inbox** | None | `#inbox`, and each unknown address, which includes the old `#overview` |
| **Work** | Board, List, Activity | `#board`, `#tasks`, `#activity` |
| **Memory** | Context, Learned, Skills & style | `#context`, `#learned`, `#skills` |
| **Settings** | Connections, Projects, Trust, Agents, Instances, General, Setup | `#connections`, `#projects`, `#policies`, `#settings?tab=agents`, `#settings?tab=instances`, `#settings?tab=general`, `#setup` |

```mermaid
flowchart LR
  App["App opens"] --> Inbox
  Old["Unknown address or #overview"] --> Inbox
  Sidebar --> Inbox
  Sidebar --> Work
  Sidebar --> Memory
  Sidebar --> Settings
  Work --> W["Board, List, Activity"]
  Memory --> M["Context, Learned, Skills & style"]
  Settings --> S["Connections, Projects, Trust, Agents, Instances, General, Setup"]
```

- The app opens on the **Inbox**.
- **There is no Overview page.** Its chat is the pinned row of the Inbox. Its counts and charts do not exist now. The endpoint of the activity report that supplied them also does not exist. “What's stuck?” and “What's on my plate?” stay as quick prompts in the chat.
- **Style suggestions that wait for a decision** have a count on the Memory entry and on its Skills & style tab. **Suggested tasks** stay in Work → List.
- **Agent and delivery mode.** The sidebar footer is the one place that shows the selected agent and the delivery mode. In windows with a hidden sidebar, the toolbar shows the delivery mode. Live mode shows in amber.
- **App testing** moved from the task list to Settings → General. There, the user can run checks, report a finding and connect the app repository.

## Nothing needs you

An empty Inbox shows what the agents did without the user. It lists a maximum of five finished tasks and has a link to the others.

- If the user was away for more than 30 minutes, the list has the tasks that finished after the user was last here.
- If not, the list has the tasks that finished in the last 24 hours.
- If there are no such tasks, the Inbox only tells the user that agents continue to work.

“Last here” is the last time that the page was visible. The browser keeps this time.

## The approval card

The message comes first. For a proposal that waits for approval, the card shows these items in this order:

1. Line one, the status and the title.
2. A warning, only if agent review did not pass this version or did not run.
3. **To** and **From**, the subject if there is one, and the full proposed content. The promises of the proposal come after it. The card never collapses this block. The small line below it names the action and the version.
4. The numbered options.
5. The summary from the agent, then the collapsed details with the header “Agent review and rules”. Without a passed review, the header is “Rules”.

**E** and the number key of the approval operate only while block 3 shows in full.

## Trust

Trust tells the app what can go out without a question to the user. The user grants it for one project, one kind of work and one action. An example is *replies* for *status* work in *Atlas*.

```mermaid
flowchart TD
  Card["Approval card or list of candidates"] --> Offer{"Option available?"}
  Offer -->|"No"| Ask["User approves each version"]
  Offer -->|"Yes"| Confirm["Confirmation names the project, kind and action"]
  Confirm --> Dry{"Dry mode is on?"}
  Dry -->|"No"| Hold["App marks the proposals that wait"]
  Dry -->|"Yes"| Peer{"Paired instance too old?"}
  Peer -->|"Yes"| Refuse["App refuses and names the instance"]
  Peer -->|"No"| Hold
  Hold --> Grant["App stores the grant on the rule"]
  Grant --> End{"Dry mode was on?"}
  End -->|"Yes"| Off["App ends dry mode and sets auto_repository to false"]
  End -->|"No"| Later["Later proposals of this kind go out alone"]
  Off --> Later
```

On an approval card, the app sends the version on the screen before it marks the other proposals.

### Granting it on a card

An approval card shows an option such as “Always send replies like this in Atlas” below **Approve and send this version**. The option names the action and the project. The app never recommends it.

The option opens a confirmation. The confirmation names the project, the kind of work and the action. It also tells the user what the app will still ask about. When the user confirms, the app sends the version on the screen and then trusts later ones.

The app does not show the option in these cases:

- The proposal makes a promise. The app always asks about promises, unless the user sets a rule for commitments manually.
- The version did not pass agent review, or an instance that went silent prepared it.
- The task is a sample.
- The proposal has no content, no account or no destination.
- A rule leaves that kind of work to the user.
- The user already trusts that kind of work and dry mode is off. In dry mode the option can still show.

After five uncorrected deliveries of one kind in 30 days, the option tells the user about them. Settings → Trust lists the same [candidates](context-and-schedules.md#handoff-candidates). A grant from that list covers only the actions that the app delivered, and it sends nothing.

### What a grant covers

The app stores a grant in `operations`, the list of trusted actions, on the rule for that project and kind. The mode of the rule stays **Ask me first**. This has two results:

- A grant for replies never covers a branch, a merge, or a decision about which the agent usually asks.
- An older paired instance that does not know the field continues to ask.

**A grant never releases work that the user has not seen.** At that moment, the app marks the other proposals that wait with `held_proposal`. A marked proposal still needs approval. This is true even after the user puts it off until later, and after it finishes agent review. Only proposals that an agent prepares later go out alone.

If dry mode is off, the app marks the proposals in the same project. It does not mark a proposal that an earlier rule or grant already lets out alone. If the grant ends dry mode, the app marks the proposals in all projects.

### Dry mode

Dry mode is the master pause. While it is on, each external write waits, and trust does not change this. The dry-mode contract did not change.

Thus, a grant while dry mode is on ends dry mode. The confirmation tells the user this before anything changes. The service refuses a grant in dry mode that does not carry that confirmation.

A grant that ends dry mode changes as little as possible:

- The app sets `auto_repository` to false. Thus, the app still asks about ready pull requests and new issues. If the user turns on live mode in Settings, the earlier behavior stays and these go out alone. A switch in Settings → Trust controls this in the two cases.
- Rules that the user set to **Send without asking** before the grant start to apply. The confirmation lists them.
- If a paired instance runs a version that does not obey `held_proposal`, the app refuses the grant. The message names the instance that the user must update.

```mermaid
stateDiagram-v2
  state "Dry mode, each write waits" as Dry
  state "Live mode, merges and issues still ask" as Careful
  state "Live mode, merges and issues go out alone" as Full
  [*] --> Dry
  Dry --> Careful: User confirms a grant on a card
  Dry --> Full: User turns on live mode with the switch on
  Dry --> Careful: User turns on live mode with the switch off
  Careful --> Full: User turns the switch on
  Full --> Careful: User turns the switch off
  Careful --> Dry: User selects Dry mode
  Full --> Dry: User selects Dry mode
```

### Settings → Trust

One page replaces Settings → Delivery and Decision rules. It has these parts:

- The choice of dry mode or live mode.
- The repository switch. It shows in the two modes, thus the user can set it before live mode.
- The candidates.
- Each rule. A grant shows what it covers and has **Ask me first**, which removes the grant immediately.

The user can turn dry mode on again there without a confirmation.

## One set of words

| Use | Not |
| --- | --- |
| “task” | “ticket” |
| “Needs you” | “Human review”, “Needs attention”, “Waiting for you” |
| “Needs approval”, “Needs answer”, “Done” | “Awaiting approval”, “Needs an answer”, “Completed”, “Finished” |
| “your assistant” | “Hermes”, “the orchestrator” |
| “Ask me first”, “Send without asking”, “Leave to me” | “Require review”, “Allow autonomous handling” |

Settings → Agents still names Hermes, because the user signs it in and can open its dashboard. The specs, the code and the tool names keep their own terms.

## First run

A new workspace opens on the Inbox. One card replaces the list and asks for one thing: an account.

```mermaid
stateDiagram-v2
  state "Connect one account" as Connect
  state "Reading" as Reading
  state "Nothing to do, New task" as Quiet
  state "Usual Inbox" as Usual
  [*] --> Connect
  Connect --> Reading: Account connected
  Reading --> Quiet: Nothing to do
  Reading --> Usual: First row or first finished task
  Quiet --> Usual: First row or first finished task
  Connect --> Usual: User dismisses the card
  Reading --> Usual: User dismisses the card
  Quiet --> Usual: User dismisses the card
```

1. **Connect one account.** If the GitHub CLI is signed in, the user connects GitHub with one click. If not, the card shows GitHub, Google and Slack. One line below tells the user if the task agent is ready. If the agent needs a sign-in, that line has its **Sign in** button.
2. **Reading.** After the user connects an account, the card shows how many items the app read and how many became tasks. It also tells the user that the first draft appears here.
3. **The first row that needs the user** replaces the card. The first finished task also replaces it.

If the app finds nothing to do, the card tells the user and shows **New task**.

The card does not name servers, projects, rules and the other steps. They stay in Settings → Setup. The user can dismiss the card. After that, or after work exists, a necessary step can stop being ready. The Inbox then shows the existing compact setup card.

**First read of Gmail.** The app reads the last three hours of a new Gmail account, as before. If those hours have nothing from other people, the first read increases to one day, then to three days. Later reads do not change.

## Acceptance criteria

`tests/test_trust.py` covers the rules of the service, which are items 1 to 7 and item 11. `tests/test_context.py` covers the candidates. A person checked the other items in a browser with fixture data.

1. When the user grants trust for a reply, the app sends that version one time and stores `reply` on the rule. A later reply of that kind in that project goes out alone. A later branch, a reply in a different project, and a reply with a promise each wait.
2. The app does not send a different proposal of the same kind that already waits. The user can still approve it manually.
3. In dry mode, the service refuses a grant without the confirmation and changes nothing. With the confirmation, dry mode ends, and a ready pull request and a new issue still wait.
4. When the user turns dry mode on again, all writes wait, which includes trusted work.
5. The service refuses a grant for an older version, a promise, a sample or an unreviewed version. It also refuses a grant for a kind that a rule leaves to the user.
6. The service refuses a grant in dry mode while a paired instance does not support it.
7. **Ask me first** removes a grant.
8. The sidebar has four entries. Each earlier address opens its content in the correct place, and `#overview` opens the Inbox.
9. The approval card shows the recipient and the message above the options. **E** approves only while they are on the screen.
10. A new workspace shows the one-account card. When the user connects an account, the card changes to Reading. The first row that needs the user replaces it.
11. If the first Gmail read has nothing from other people in three hours, it reads one day, then three days. A second read does not.
12. At a width of 390 pixels, the user can get to each place, tab and option.
