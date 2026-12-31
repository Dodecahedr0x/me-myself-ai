# Workspace accounts

**Status** — Implemented. Covers [US-01, US-03 and US-07](../user-stories.md). This specification updates [browser sign-in](browser-signin.md).

## Purpose

The user connects a Slack workspace or a Google account one time. The app then finds the channels and the services of that account without more setup. It reads their activity and prepares replies and calendar events for approval.

## Slack

A verified user token or a browser grant connects the workspace. The app finds the public and private channels that are accessible to the user token. The user does not select a channel to add an account. Direct messages are not in the channel inventory.

### Channel inventory

The app compares the inventory with the workspace every 15 minutes.

- When a channel gets a new name, the app keeps its channel ID, tasks and checkpoints.
- When a complete inventory does not contain a channel, the app stops the poll of that channel.
- When an inventory fails, the app keeps the previous one.
- When the user disconnects the workspace, the app removes the grant and the monitored channels.

```mermaid
flowchart TD
    Timer[Every 15 minutes] --> List[Read all pages of the channel list]
    List -->|A page failed| Keep[Keep the previous inventory]
    List -->|Complete| Compare{Compare each channel}
    Compare -->|New| Add[Add the channel and poll it]
    Compare -->|Known| Same[Keep the ID, tasks and checkpoint. Update the name]
    Compare -->|Not in the list| Stop[Stop the poll of the channel]
```

### Slack tokens

**Connect Slack** accepts a user access token, a rotating user refresh token, or the two tokens together. A rotation uses the client ID of the Slack app that issued the token. A confidential client also supplies its client secret.

The app makes sure that the Slack workspace and the user are correct before it replaces a connection. If there is a usable access token, the app examines it and lists the channels before it uses the refresh token. If there is only a refresh token, the app gets a user access token from Slack.

All channels use one Keychain grant. The app renews the grant 90 seconds or less before the expiry time that Slack reports. It saves each new refresh token. Only one renewal operates at a time. Credentials stay out of the dashboard state, the browser storage and the activity history.

```mermaid
flowchart TD
    Start[Tokens from the user] --> Access{Usable access token?}
    Access -->|Yes| Identity[Read the workspace and the user, and list the channels]
    Access -->|No, but a refresh token| Refresh[Get a user access token from Slack]
    Access -->|No refresh token| Error[Show an error]
    Refresh --> Identity
    Identity --> Match{Same workspace and user as the saved connection, or a new connection?}
    Match -->|No| Error
    Match -->|Yes| Save[Save one Keychain grant for all channels]
    Save --> Renew[Renew before expiry, one renewal at a time]
    Renew -->|Save the new refresh token| Renew
```

## Google

### Sign-in

The Google account chooser and the consent screen operate in the browser. **Connect Google** opens the account chooser and does not ask for developer credentials. There are two transports:

| Condition | Transport | Services |
| --- | --- | --- |
| The build or the machine has a Google desktop client. | The direct Google API. | Gmail, Calendar, Drive, Tasks and personal Contacts, in one consent flow. |
| There is no desktop client. | The published Gemini CLI connector for Google Workspace. The app runs it locally through MCP. | Gmail, Calendar and Drive. The registration of the extension has no access to Tasks and saved Contacts. |

The connector does the browser consent. It keeps an isolated, encrypted profile for each account. MeMyselfAI uses the tools that it supports for Gmail, Drive and Calendar. These tools can also send an approved reply and create an approved deadline event. A build that uses the connector lists only the services that it can read.

```mermaid
flowchart TD
    Connect[Connect Google] --> Client{Is a Google desktop client configured?}
    Client -->|Yes| Direct[Browser consent for the direct Google API]
    Client -->|No| Bundled[Browser consent through the bundled connector]
    Direct --> Result{Consent and identity correct?}
    Bundled --> Result
    Result -->|No| Drop[Delete the new profile and keep the previous connection]
    Result -->|Yes| Known{Is this identity connected before?}
    Known -->|Yes| Upgrade[Update the existing connection and keep its ID]
    Known -->|No| New[Make a new connection]
```

### Reconnection and removal

- When the user selects an account that is connected, the app upgrades the existing connection in place. This also applies to a reconnection from a profile of the bundled extension.
- When the user cancels a sign-in or Google rejects it, the app keeps the previous connection.
- After a cancellation, a rejection or a disconnection, the app deletes the related connector profile.
- When the user reconnects, the app makes sure that the Google address is the original one. Only then does it replace the profile.
- Credentials that a different application got stay with that application.
- Existing mail connections stay after an upgrade. The user can reconnect them to give more permissions.

Google gives access for each service and scope. Each connected account shows its granted services.

### Account identity

The app finds the identity of the account without the profile data of People. The connector asks a service that has a grant. This is the current user of Drive, the mailbox profile of Gmail, or the primary calendar of the signed-in user. The app asks for no more scopes. The direct transport uses the verified user information of Google, as [browser sign-in](browser-signin.md#acceptance-criteria) specifies.

Each new connection asks Google to show the account chooser. Two different Google identities get two different connection IDs. A sign-in to the same identity reconnects its existing row.

### Activity from Google services

- Gmail supplies messages and sends approved replies.
- Calendar, Drive, Contacts and Tasks supply recent account activity. Drive includes Docs, Sheets and Slides.
- If a native Drive file starts a task, the task can read an excerpt of the document, spreadsheet or presentation. The maximum is 16,000 characters.
- If the poll of one service fails, the app continues with the other services.
- The connector finds events of the primary calendar in the scan window. It finds Drive files by the time of their last change.
- The connector makes sure that it can read a service before it lists the service as connected.

### Calendar events

The app can create an event on the primary calendar of the account. A commitment with a date makes a proposal for a 15-minute event that starts at the deadline. A task can also ask explicitly for a calendar event. Before delivery, the proposal shows the calendar account, the title, the start and the end.

If more than one account is a candidate, the app uses the Google account that is the source of the task. If the source is not a Google calendar account, the app asks the user. In dry mode, the user must approve the exact version of the proposal.

The two transports disable notifications to attendees. They prevent a second event in different ways:

- **Direct API.** The event has a stable provider ID. If Google reports that the ID exists, the app compares the existing event with the proposal. If the two are the same, the app records the receipt.
- **Connector.** The proposal includes a task reference in the description. Before it creates the event, the executor looks for the reference in the approved time slot. If it finds the same event, it creates no event. The executor records the receipt from the provider.

If the result of a delivery is not clear, the user must record the outcome before a new delivery.

```mermaid
sequenceDiagram
    participant Task as Calendar task
    participant User
    participant Executor
    participant Google
    Task->>User: Proposal with account, title, start and end
    User->>Executor: Approve this version
    Executor->>Google: Read the account identity and the approved time slot
    alt The event with the task reference exists
        Google-->>Executor: Existing event
        Executor->>Task: Record the receipt, no new event
    else No event with the reference
        Executor->>Google: Create the event without attendee notifications
        alt Google confirms
            Google-->>Executor: Event link or ID
            Executor->>Task: Record the receipt
        else No clear answer
            Executor->>User: Ask for the outcome
        end
    end
```

The diagram shows the connector transport.

## Acceptance criteria

1. The app adds the Slack channels automatically. After channels are added and removed, the inventory agrees with the workspace. A failed inventory changes nothing, and a disconnection removes the grant and the channels. (`tests/test_workspace_accounts.py`)
2. Two subsequent renewals of a Slack grant succeed, and all channels use the new tokens. A sign-in with only an access token continues to operate. (`tests/test_signin.py`)
3. Tokens from a different Slack workspace or user do not replace the connection. A cancelled sign-in saves nothing. (`tests/test_signin.py`)
4. If the user grants only some Google services, the app reads only those services. The failure of one service does not stop the others. (`tests/test_workspace_accounts.py`)
5. Each successful service keeps its own cursor for incremental activity. (`tests/test_workspace_accounts.py`)
6. The app finds the identity of the account with partial consent. A display name or a shared calendar cannot identify an account. (`tests/test_google_identity.cjs`)
7. A calendar proposal uses the correct account. If more than one calendar account is connected, the app asks the user. (`tests/test_workspace_accounts.py`)
8. The app refuses a calendar event without a title or with incorrect dates. (Not covered by a test in `tests/`.)
9. In dry mode, a calendar event waits for the approval of its version. A second approval of the same version creates no event. (`tests/test_workspace_accounts.py`, `tests/test_workspace_bridge.py`)
10. If the event exists, the app recognizes it and creates no second event. (`tests/test_workspace_accounts.py`, `tests/test_workspace_bridge.py`)
11. The upgrade of a fixture account keeps its connection ID and history. The app prepares the related calendar proposals again, and they need a new approval. The app finds Tasks and Contacts under that one connection. (`tests/test_workspace_bridge.py`)
