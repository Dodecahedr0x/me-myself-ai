# GitHub account connection

**Status** — Implemented in the desktop app. Covers [US-01](../user-stories.md). [Source connectors](connectors.md) specifies the discovery of activity.

## Purpose

The user connects a full GitHub account through the GitHub CLI, without a token and without a list of repositories.

## Sign-in

**Connect GitHub** examines the GitHub.com account that the local GitHub CLI uses. If there is no account, the user can authorize the CLI in the system browser. The dashboard shows the verified login and connects it without a repository selector.

The CLI keeps its own credentials. For each subsequent operation, the app asks the CLI for the credential of that login. When the user disconnects the account in the app, the CLI stays signed in.

```mermaid
sequenceDiagram
    participant User
    participant App
    participant CLI as GitHub CLI
    participant GitHub
    User->>App: Connect GitHub
    App->>CLI: Is an account signed in?
    alt No account
        CLI->>GitHub: Ask for a one-time code
        App->>User: Show the code and the GitHub page
        User->>GitHub: Authorize the CLI
        GitHub-->>CLI: Credential
    end
    App->>CLI: Read the login
    CLI->>GitHub: Read the current user
    GitHub-->>App: Verified login
    App->>User: Show the login and connect the account
```

If the CLI is not installed, the app tells the user to install it or to use manual setup. A sign-in stops after 10 minutes. When the user cancels a sign-in, the app stops the CLI process. After each failure, the user can try again.

## Repository inventory

The app reads all pages of the repositories that the account can see as an owner, a collaborator or a member of an organization. It refreshes the list automatically every 15 minutes, and also on **Sync now**. An account without repositories can connect.

Each repository has its own discovery cursor. It can cause tasks from issues, pull requests, review requests and conversations. The first discovery and the recovery of missed work use the existing window of three hours. The account refresh also records older open items of the account, as [open GitHub issues already waiting](connectors.md#open-github-issues-already-waiting) specifies.

```mermaid
flowchart TD
    Start[Every 15 minutes or Sync now] --> List[Read all pages of the repository list]
    List -->|A page failed| Keep[Keep the previous inventory]
    List -->|Complete| Update[Add new repositories and stop the lost ones]
    Update --> Scan[Scan each repository with its own cursor]
    Scan -->|Scan failed| Retry[This repository retries. The others continue]
    Scan -->|Scan complete| Next[Move the cursor of this repository]
```

If the repository list is not complete, the app keeps the previous inventory. If the scan of one repository fails, that repository can retry independently.

## Open work

The dashboard shows one account and the repositories that it includes. **Browse work** opens a window that has four lists with pages: assigned issues, authored issues, authored pull requests, and review requests to the user.

The user can send an open item in a monitored repository to discovery. The item can be older than the discovery window. This explicit read uses the original provider key. The ownership checks still apply, and existing tasks do not change.

Each source event, task, reply and bug workflow keeps its exact repository and account.

## Earlier connections

Existing credentials for one repository continue to operate. When the user connects the same CLI login, the account can adopt its older CLI connections for one repository. The app keeps their event IDs, checkpoints and reviews.

References: [GitHub CLI authentication](https://cli.github.com/manual/gh_auth_login) and [repository listing](https://docs.github.com/en/rest/repos/repos#list-repositories-for-the-authenticated-user).

## Acceptance criteria

All tests use fixtures.

1. The setup of an account does not list or select repositories. (`tests/test_github_signin.py`, `tests/test_signin.py`)
2. The browser flow shows only the one-time code. A cancellation stops the CLI and its child processes. (`tests/test_github_signin.py`)
3. If the CLI is not installed, the app offers manual setup. A sign-in that takes too much time stops. (`tests/test_github_signin.py`)
4. The app reads all pages of the repository list. (`tests/test_github_account.py`)
5. When the membership changes, the inventory changes. A failed list keeps the previous inventory, and a retry corrects it. (`tests/test_github_account.py`)
6. The app gets the token for the specified login, and this does not start a sign-in. (`tests/test_github_signin.py`, `tests/test_github_account.py`)
7. Two issues with the same number in different repositories stay separate, and each reply goes to the correct repository. (`tests/test_github_account.py`)
8. The user can find an older open item and send it to discovery one time. (`tests/test_github_account.py`)
9. An adopted repository connection keeps its ID, cursor and tasks. (`tests/test_github_account.py`)
