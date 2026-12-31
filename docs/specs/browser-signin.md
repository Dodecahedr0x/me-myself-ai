# Browser sign-in for Gmail and Slack

**Status** — Implemented in the desktop app. Covers [US-01 and US-05](../user-stories.md). The [connector contract](connectors.md) specifies the poll and the approved delivery.

## Purpose

The user connects a Google account or a Slack workspace in the system browser. The user does not copy a password or a token into the app.

## Behavior

When the provider confirms the identity of the account, the app saves the account. Slack connects all accessible public and private channels. Google authorizes the Workspace services in the browser. [Workspace accounts](account-wide-connections.md) specifies the scopes, the coverage of each source and the deadline actions.

### Google

**Connect Google** starts the browser authorization immediately. On a clean installation, the bundled Google Workspace extension controls the consent of Google. It also controls its hosted callback and the handoff to its local listener. The app gets the identity of the account through the extension and makes sure that it is correct. Then it adds the account automatically. If there is a direct Google desktop client from an earlier configuration, that client uses its own IPv4 loopback callback.

If a personal Google Cloud client is in Testing, the account must be an authorized test user. It is possible that a workspace administrator must permit the access. An existing grant with a Gmail app password continues to operate for its original mailbox.

The direct client asks for the identity (`openid email`) and these scopes:

| Service | Scope |
| --- | --- |
| Gmail | `https://mail.google.com/` |
| Calendar | `https://www.googleapis.com/auth/calendar.events.owned` |
| Drive | `https://www.googleapis.com/auth/drive.readonly` |
| Tasks | `https://www.googleapis.com/auth/tasks.readonly` |
| Contacts | `https://www.googleapis.com/auth/contacts.readonly` |

### Slack

Slack browser sign-in needs a public PKCE client and the registered redirect `http://localhost:43827/oauth/callback`. The Slack app needs these user scopes: `channels:read`, `groups:read`, `channels:history`, `groups:history` and `chat:write`. A connection with a Slack token operates without this registration.

### The direct sign-in flow

This flow applies to Slack and to the direct Google client.

```mermaid
sequenceDiagram
    participant User
    participant App
    participant Browser
    participant Provider
    User->>App: Connect the account
    App->>App: Make a new state and PKCE proof, and listen on loopback
    App->>Browser: Open the consent page
    User->>Browser: Give consent
    Provider->>Browser: Redirect to the loopback callback
    Browser->>App: Code and state
    App->>App: Compare host, port, path and state
    App->>Provider: Exchange the code at the fixed HTTPS endpoint
    Provider-->>App: Tokens
    App->>Provider: Read the verified identity
    App->>User: Show the account and save it
```

A sign-in has one of these results. It expires after 10 minutes.

```mermaid
stateDiagram-v2
    [*] --> Waiting: The user connects
    Waiting --> Waiting: Unrelated request
    Waiting --> Ready: Matching callback and verified identity
    Waiting --> Failed: Denied, timed out or no verified identity
    Waiting --> Cancelled: The user cancels
    Ready --> Saved: The app saves the account
    Failed --> [*]: The app shows the error
    Cancelled --> [*]
    Saved --> [*]
```

After an error, the user can start a new sign-in. A completed sign-in releases its listener.

References: [Google desktop OAuth](https://developers.google.com/identity/protocols/oauth2/native-app) and [Slack desktop OAuth](https://docs.slack.dev/authentication/using-pkce/).

## Acceptance criteria

1. Each direct desktop sign-in makes its own state and SHA-256 PKCE proof. It listens only on loopback. (`tests/test_account_oauth.py`)
2. Only a callback with the correct host, port, path and state can complete a sign-in. After an unrelated request, the sign-in continues to wait for the correct callback. (`tests/test_account_oauth.py`)
3. Denial, cancellation and a timeout cause an error that tells the user what to do. The same applies to a callback port that is in use, insufficient permissions and an identity without confirmation. A retry makes a new sign-in. (`tests/test_account_oauth.py`)
4. A completed sign-in releases its listener. (`tests/test_account_oauth.py`)
5. The identity of the Google account comes from the verified user information of Google. (`tests/test_account_oauth.py`)
6. Slack confirms the identity of a user token, and the app shows all accessible active channels from all result pages. If a page fails, the app reports a failure. (`tests/test_account_oauth.py`)
7. The token exchange and the refresh use the fixed HTTPS endpoint of the provider. The app does not follow a redirect. (`tests/test_account_oauth.py`)
8. Authorization codes, the verifier, tokens, client secrets and raw diagnostics of the provider stay out of logs and browser responses. (`tests/test_account_oauth.py`, `tests/test_signin.py`)
9. Direct credentials and the keys for the encrypted extension profile of each account are in Keychain. (`tests/test_signin.py`, `tests/test_workspace_bridge.py`)
10. When Google sends no new refresh token, a refresh keeps the existing one. When Slack rotates a refresh token, the app saves the new one. (`tests/test_account_oauth.py`, `tests/test_signin.py`)
11. A Slack access token with a long life stays usable until a person revokes it. (`tests/test_account_oauth.py`, `tests/test_signin.py`)
12. The fixtures do a sign-in and an expiry without real accounts, and they send no messages. (`tests/test_account_oauth.py`, `tests/test_signin.py`)
