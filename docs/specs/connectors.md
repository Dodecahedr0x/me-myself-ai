# Connected accounts and replies

**Status** — Implemented in the desktop app. Covers [US-01, US-02, US-03 and US-05](../user-stories.md), and the part of US-39 and US-45 that records old GitHub items. Related: the [dry-mode workflow](task-workflow.md).

## Purpose

The user connects mail, Slack and GitHub one time for the full workspace. The app reads new activity from each source. It sends an approved reply to the correct person from the correct account, a maximum of one time.

```mermaid
flowchart LR
    Mail[Mail server] --> Poll[Poll: read one time window]
    Slack[Slack] --> Poll
    GitHub[GitHub] --> Poll
    Poll -->|All pages read| Records[(Activity records)]
    Poll -->|One page failed| Keep[Keep the checkpoint and show the error]
    Records --> Discovery[Discovery and task agents]
    Discovery --> Proposal[Proposal]
    Proposal -->|Authorized| Executor[Action executor]
    Executor -->|One write| Provider[Provider]
    Provider --> Receipt[Receipt]
```

## Connections and scans

A connection belongs to the workspace. GitHub accounts, Slack channels and mailboxes set what each connection monitors. Each project can use these sources.

On a Mac, the app keeps direct credentials and the keys of the Google connector profiles in macOS Keychain. On an instance without Keychain, such as a Linux server, it uses an encrypted file store. The local configuration contains the provider settings. [What syncs](instances-and-sync.md#what-syncs) specifies how a login gets to a paired instance.

A scan reads the available records in a UTC time window. The window includes its two limits. Each record has this data:

- a stable key from the provider
- the time and the original text
- the sending identity and the exact destination of a reply
- a reference to the source.

If one page fails, the full scan fails. Thus the app can keep its checkpoint. The data retention of the provider and the permissions of the connected account set the available history.

## Sources

### Email

- The app reads the selected IMAP mailbox and an optional sent mailbox. It uses verified TLS, a read-only selection and body peeks.
- It filters messages by the time when the server received them.
- A reply goes to the original Reply-To or From address. For a message that the user sent, a follow-up goes to the original To address.
- A reply goes to one address that the app shows. The reply has the subject and the thread headers of the message.
- The account must support authentication with a password or an app password. It must also support SMTP submission on port 465 (TLS) or 587 (STARTTLS).

### Slack

- One connection reads one conversation. The app also reads the threads that local evidence identifies. It uses the same time limits for the history and the replies.
- The conversation history of Slack does not list replies to an unknown parent that is older than the window. A recovery report shows this gap.
- The user token must have the applicable scope for conversation history and `chat:write`.
- The target of a reply includes the conversation ID and the timestamp of the parent. The identity of the account includes the workspace ID and the user ID.

### GitHub.com

- With a CLI account, the app reads issues, pull requests and their conversation comments in the repositories of the account. With a manual token, it reads only the selected repository.
- The record of an updated issue or pull request identifies the assignees. The record of a pull request also identifies the reviewers that the author requested directly.
- A reply to a comment goes to the conversation of the issue or pull request.
- A fine-grained user token must have read access to Issues and Pull requests. It must also have write access for the type of conversation in which the user wants to comment.
- To publish a bug fix, the token must also have write access to Contents and Pull requests.
- This connector does not read inline code-review discussions or review requests to a team.

### Open GitHub issues already waiting

A poll reads only recent activity. Thus it does not find an issue that nobody changed after the user connected its repository. For this reason the app refreshes each CLI account every 15 minutes. In each refresh, the app also does these steps:

1. It searches for open issues that the account wrote or that are assigned to the account. It reads a maximum of 1,000 items for each query.
2. It searches for open pull requests that the account wrote, so that each one gets a task. See [your own open pull requests](task-workflow.md#your-own-pull-requests).
3. It records each found item that has no record yet and whose repository is in the connected inventory.

```mermaid
flowchart TD
    Refresh[Account refresh, every 15 minutes] --> Search[Search open issues and open pull requests of the account]
    Search -->|Search failed| Log[Log the failure. The account stays connected]
    Search --> Inventory{Repository in the inventory and not ignored?}
    Inventory -->|No| Out[Do not record]
    Inventory -->|Yes| Known{Recorded before?}
    Known -->|Yes| Out
    Known -->|No| Record[Record one item]
    Record --> Discover[Discovery uses it as new activity]
```

The app does not record pull requests by other people, repositories outside the inventory or ignored scopes. It does not record an item again, so a refresh adds no duplicates. If a search fails, the app logs the failure on the account, and the refresh keeps the account connected.

## Delivery

Only the action executor of the app sends a reply. It sends only after its [authorization checks](delegation-and-style.md). Before the write, the connector makes sure that the current account and the source target agree with the proposal. After the write, it returns a reference from the provider or the Message-ID that the SMTP server accepted.

```mermaid
sequenceDiagram
    participant Executor
    participant Connector
    participant Provider
    Executor->>Connector: Authorized version of the reply
    Connector->>Provider: For Slack and GitHub, read the current identity
    Provider-->>Connector: Identity
    alt Identity or target is different
        Connector-->>Executor: Rejected, no write occurred
    else Identity and target agree
        Connector->>Provider: One write
        alt Accepted
            Provider-->>Connector: Reference or Message-ID
            Connector-->>Executor: Receipt
        else Refused
            Provider-->>Connector: Refusal
            Connector-->>Executor: Rejected
        else No clear answer
            Connector-->>Executor: Uncertain delivery, no retry
        end
    end
```

If the transport fails after the dispatch, the delivery is uncertain. The connector never retries a write.

For the coding workflow, the executor can also use a GitHub transport for one repository. This transport does the approved operations on issues, branches, commits and pull requests. Its path always starts in the configured repository. Before the dispatch, the executor makes sure that the authenticated identity is the approved account.

## Connecting without entering a token

Connections offers these methods:

- the current sign-in of the GitHub CLI
- Slack user tokens
- browser authorization for Slack and Google
- manual setup.

Slack finds the accessible channels automatically. Google identifies the account and the granted services. See [workspace accounts](account-wide-connections.md). The app gets the display names and the mail server settings from that choice.

When the user connects an account again, the app keeps the connection ID, the approved target and the verified account. When the user connects the same verified account and source, the app renews the existing connection. It keeps the label and the history of that connection. If a sign-in stops because the user cancels it, declines consent or closes it, the app deletes its temporary credentials. It also deletes them when the sign-in expires. The Connections view starts no login when it opens.

Browser authorization uses an app registration. A build can include the public configuration of the desktop client for all its users. The Slack registration belongs to the publisher. If there is no direct Google desktop registration, Google uses the bundled Workspace extension for consent. Secrets and rotating tokens stay in Keychain. For Gmail, IMAP and SMTP use XOAUTH2 over TLS with the endpoints of Google.

Readers that operate at the same time use the same refreshed credential. When the user disconnects the account, the app removes the credential. Existing manual connections continue to operate. See [browser sign-in](browser-signin.md) and [GitHub sign-in](github-signin.md).

## Project assignment

```mermaid
flowchart TD
    Item[New activity item] --> Origin{GitHub item, and one named project has this repository?}
    Origin -->|Yes| Matched[Use that project]
    Origin -->|No| Choice{Discovery selects an existing project?}
    Choice -->|Yes| Selected[Use the selected project]
    Choice -->|No| Global[Use the Global scope]
```

Discovery assigns a project to each new task. For a GitHub event, the app compares the source repository with the local GitHub origins of the named projects. A unique match has priority. If there is no unique match, discovery can select an existing project from the event and its thread. Other work goes to the built-in Global scope.

The selected project controls the worktree, the rules and the follow-ups of the task. A local bug task can use a workspace GitHub connection that agrees with the origin of its checkout. If more than one account agrees, the app does not select an account, and the user must make the choice. If a GitHub task has no local copy of its repository, the app clones it. If the clone fails, the app asks the user. See [global work and project repositories](task-execution.md#global-work-and-project-repositories).

## Acceptance criteria

1. A fixture with pages returns each accessible item in the window one time. The result includes Slack replies to a known parent that is older than the scan. The scan reports the limit on unknown old threads. A failed page causes an error. (`tests/test_connectors.py`)
2. The IMAP fixture uses read-only access and keeps the unseen flags. A message near midnight uses the INTERNALDATE and the UTC offset of the server. (`tests/test_connectors.py`)
3. The SMTP fixture makes sure that TLS starts before authentication. It also makes sure that the envelope recipient and the thread reference are correct. (`tests/test_connectors.py`)
4. A comment on a GitHub issue or pull request uses its repository and number. A Slack reply uses its original parent thread. If the identity changes or the target does not agree, the app stops the delivery. (`tests/test_connectors.py`, `tests/test_github_account.py`)
5. A poll does zero writes at the provider. An accepted send returns a receipt. The result shows the difference between a known refusal and an unknown outcome. (`tests/test_connectors.py`)
6. Credential values stay out of arguments, logs, the configuration and exception messages. (`tests/test_connectors.py`, `tests/test_signin.py`)
7. The sign-in flow with synthetic accounts passes these cases: cancellation, an expired grant, one setup for more than one connection, and target selection. It also passes a duplicate submission, and an account or repository that changes during a reconnection. (`tests/test_signin.py`, `tests/test_account_oauth.py`, `tests/test_github_signin.py`)
8. The account wrote an open issue and an open pull request months before the connection. An account refresh records each one time, and it skips repositories outside the inventory. (`tests/test_github_account.py`)
9. Two requests from one channel can make tasks in different projects. (`tests/test_engine.py`)
10. Manual setup and browser setup need no project. (`tests/test_engine.py`, `tests/test_signin.py`)
11. An upgrade keeps the existing projects of tasks, connection IDs, credentials, cursors and approvals that wait. (`tests/test_engine.py`)
