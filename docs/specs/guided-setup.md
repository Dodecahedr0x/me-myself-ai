# Guided setup and VPS setup over SSH

**Status** — Implemented in the desktop app. Covers [US-32 and US-33](../user-stories.md). This specification uses the [local agent](local-agent.md), [agents and the app MCP server](agents-and-app-mcp.md) and [instances and sync](instances-and-sync.md) specifications, and the [VPS guide](../vps.md).

## Purpose

A new user gets an agent that operates, and does not have to read the README. The app finds what is already done and does what it can without help. It asks only for the things that need the user:

- A sign-in in a browser or a terminal.
- A selection of an account.
- A password that the app must not keep.

## Setup guide

**Setup** is a tab in Settings. If a workspace has no connections, projects or tasks, the app opens on the Inbox with a [one-account start card](simpler-workspace.md#first-run).

After that, the Inbox shows a short setup card at the top while a required step is not ready. The card names the next step and has a link to Setup. The user can dismiss the card. It comes back when a required step that was ready at that time is not ready any more.

```mermaid
flowchart TD
    Open["The user opens the Inbox"] --> First{"Is the workspace empty?"}
    First -->|Yes| Start["The one-account start card"]
    First -->|No| Missing{"Is a required step not ready?"}
    Missing -->|No| Rows["The inbox rows only"]
    Missing -->|Yes| Dismissed{"Did the user dismiss the card for all these steps?"}
    Dismissed -->|Yes| Rows
    Dismissed -->|No| Card["The setup card above the rows"]
    Card -->|Continue setup| Guide["Settings, Setup tab"]
```

### The top of the page

The page shows the full progress first:

- The number of required steps that are done.
- A bar with one segment for each step.
- The flow of all six steps, with numbers. When the user clicks a step in the flow, the page moves to that step.
- A **Next** box that names the one next step and shows its action.

The next step is the first required step that is not ready. If all required steps are ready, it is the first optional step that is not set up, or a server that is “Almost ready”. When no step is left, the box tells the user that all steps are done.

A collapsed list, “How work flows once set up”, describes the cycle from accounts to tasks to approval.

### The rows

The guide shows one row for each step, with a number, in the sequence of the flow. Each row shows these items:

- A state. The app finds the state itself at each refresh.
- The current status of the step.
- One line that tells what the step makes possible.
- A maximum of two actions.

The states are “Ready”, “Almost ready”, “Setting up”, “Needs you”, “Not set up” and “Skipped”. The card in the Inbox shows the same progress bar, the number of required steps that are done, and the next step.

| Step | Ready when | What the app does without help | What it asks the user |
| --- | --- | --- | --- |
| Task agent | The selected CLI is installed and signed in. | It selects the installed CLI: Claude Code first, then Codex. | Install the CLI, or sign in. **Sign in** opens Terminal with the exact command. |
| Accounts | A minimum of one connection exists. | If the GitHub CLI is signed in and no GitHub connection exists, it offers **Connect GitHub as @login**. One click connects the account with that login. | Select Google, Slack or a different source. |
| Projects *(optional)* | A minimum of one project has a repository, or the user skips the step. | Nothing. | Add a project, or skip the step. |
| Orchestrator, with the title “Your assistant” *(optional)* | Hermes is ready. | It installs Hermes and writes the configuration of Hermes. | Sign in to Hermes. |
| Always-on server *(optional)* | A paired instance exists. | It installs, starts and pairs a VPS, as described below. | Select an SSH host. Give a sudo password if the server needs one. |
| Delivery, with the title “Trust” | Always. | It starts in dry mode. | Nothing. In dry mode, the row tells the user that they approve each send and each repository write. |

The required steps are the task agent and the accounts. The card counts only required steps. Optional steps never keep the card open.

When the app reads the state of the steps, it never starts inference and never writes to a connected account. The GitHub connection with one click only reads, as each other connection does.

## VPS setup over SSH

The Always-on server row lists the hosts in the SSH configuration of the user. The app reads `~/.ssh/config` and the files that it includes. The list does not contain wildcard patterns, because they are not hosts. The user can also type a destination as `user@host`.

The app finds the values of each host with `ssh -G`. Thus the address, the user and the port are the values that OpenSSH uses.

The user selects a host and clicks **Set up server**. The app then does the steps below in the background. The guide shows the progress and the result of each step. The app does one setup at a time.

```mermaid
sequenceDiagram
    actor User
    participant Mac as App on the Mac
    participant Server as Server over SSH
    participant Service as Service on the server
    User->>Mac: Select a host and click Set up server
    Mac->>Server: 1. Connect, and examine Linux, systemd and the login
    opt sudo needs a password
        Mac->>User: Show the password field
        User-->>Mac: Password, kept in memory for this run only
    end
    Mac->>Server: 2. Copy the app as a tar archive
    Mac->>Server: 3. Install as root, and open port 8802 in ufw if it is active
    Mac->>Server: 4. Install the task agent CLI
    Mac->>Service: 5. Wait until the service is active, for 60 seconds maximum
    Mac->>Service: 6. Get a one-time link, a session and a pairing code
    Mac->>Service: Join at port 8802 with the code
    User->>Mac: Click Sign in on server
    Mac->>Server: Open Terminal with the sign-in command
```

### The steps of a run

1. **Connect.** The app opens one SSH connection in batch mode, and each later step uses it again. The app makes sure that the server has Linux with systemd. It finds if the login is root, has sudo without a password, or needs a sudo password. It also finds an existing installation.
2. **Copy the app.** The app sends the service files (`*.py`, `ui`, `vendor`, `deploy` and `prompts`) as a tar archive. They go to a temporary folder in the home folder of the SSH user.
3. **Install the service.** The app runs `deploy/install-vps.sh` as root. If the app is already on the server, this step updates the code and keeps the workspace, the key and the logins. The step also sets the [firewall](#firewall).
4. **Install the task agent.** The app installs the CLI that is selected on the Mac, `@anthropic-ai/claude-code` or `@openai/codex`. It uses npm for the service user. If the CLI is already installed, the app does not install it again.
5. **Start the service.** The app waits until the service is active, for a maximum of 60 seconds.
6. **Pair with this Mac.** The app connects to the loopback dashboard port of the server through the SSH connection (`ssh -W`).
   - It asks the service for a new one-time dashboard link, opens a session with that link, and asks for a pairing code.
   - The Mac then joins at `<resolved host>:8802`.
   - If the server is already a paired instance at that address, the app skips this step.

### The sudo password

The app asks for a sudo password only if the server needs one. It asks in the connect step, and the guide shows a password field for this host. If the password is incorrect, the app asks again. After three incorrect passwords, the run fails.

The password stays in memory for this run and goes to `sudo` on standard input. The app never writes it to a disk or a log, and never syncs it. If the user cancels, the run ends.

### Firewall

If `ufw` is active, the app opens the sync port 8802. The rule is as narrow as the pairing address permits:

| Pairing address | The rule accepts connections from |
| --- | --- |
| Tailscale address | The `tailscale0` interface only. |
| Private address | The private network only. |
| Public address | All addresses. |

With each rule, the sync port accepts only paired instances over mutual TLS. The app cannot change the cloud firewall of a provider.

### Sign-in on the server

This step comes after the run and needs the user, because the subscription login is interactive. **Sign in on server** opens Terminal with `ssh -t <host> sudo -u memyselfai -i claude auth login`, or the equivalent command for Codex. The row shows the task agent of the server as ready after the paired server reports that its selected CLI is signed in.

After the pairing, the connections and the orchestrator move to the server without help, as [instances and sync](instances-and-sync.md) describes.

### The server checklist

After the pairing, the server row is a live checklist. The app makes it from the synced records of the instances. The checklist shows these items:

- The server is installed and paired, with its address.
- The server is online and syncs, with the time of the last contact and any sync error.
- The task agent is signed in on the server, with the number of free agent slots.
- Where the orchestrator operates.
- How many connections the server polls, and how many this Mac polls.

Some connections have a login that stays on this Mac, for example GitHub CLI accounts. The checklist counts them and tells why they stay.

The row is “Almost ready” while the server is silent or its task agent is signed out. **Sign in on server** uses the host of the last setup, which the app keeps in its local settings. If there is no such host, it uses the SSH host whose resolved address agrees with the paired server.

During a run, the row shows “step N of 6”, a progress bar, and the result and duration of each step.

### Failures

Each failure stops the run and keeps the results of the completed steps. The guide shows what went wrong and the one thing that the user must do. **Retry setup** starts the run again from the first step. This is safe, because the user can run the installer again with the same result, and the app skips the pairing if it is done.

```mermaid
stateDiagram-v2
    state "Needs a password" as Password
    [*] --> Running: Set up server
    Running --> Password: sudo needs a password
    Password --> Running: The user gives the password
    Password --> Failed: Three incorrect passwords
    Running --> Failed: A step fails
    Running --> Cancelled: The user cancels
    Password --> Cancelled: The user cancels
    Failed --> Running: Retry setup, from the first step
    Running --> Done: All six steps are done or skipped
```

| Failure | Message to the user |
| --- | --- |
| SSH does not know the host key. | Connect one time from Terminal (`ssh <host>`) to confirm the key, then retry. |
| SSH needs a password or a key passphrase. | Add the key to the SSH agent, then retry. |
| The host name has no address. | Examine the HostName in the SSH configuration. |
| The server drops the connection before it starts. | Examine the SSH service or the firewall from the web console of the provider, then retry. |
| The server does not answer on its SSH port. | Make sure that the server is in operation, then retry. |
| The server does not have Linux, or does not have systemd. | “This server can't run the automatic setup”. Use the Docker steps in the VPS guide. |
| The SSH user is not root and has no sudo. | Use a host entry that logs in as root or as an administrator. |
| The sudo password is incorrect. | Type the password again. |
| The installer or npm fails. | The last lines of its output. |
| The service is not active after 60 seconds. | Examine `journalctl -u memyselfai` on the server. |
| The Mac cannot connect to port 8802. | Open TCP port 8802 in the firewall of the provider, then retry. |

### Permission boundaries

- The setup writes only to the server that the user selected by name. It never sends anything to a connected account.
- It uses the SSH configuration and the SSH agent of the user. It stores no SSH keys and no passwords. `BatchMode=yes` prevents a hidden prompt.
- The SSH control socket is in a private temporary folder. The app closes the socket when the run ends.
- The pairing uses the usual one-time code and pinned certificates. The code goes only through the SSH connection.

## Acceptance criteria

`tests/test_vps_setup.py` covers the service, with fixtures and a fake `ssh` executable. No test file covers the page itself. Examine criteria 1, 3 and 9 in the dashboard. For criterion 12, read the command in `vps_setup.py`.

1. In a new workspace, the app opens on the start card in the Inbox. If Claude Code is installed and signed in, the task agent row in Settings → Setup is ready without a click.
2. If the GitHub CLI is signed in and there is no connection, one click on **Connect GitHub as @login** adds the account. The accounts row becomes ready.
3. The Inbox shows the setup card while a required step is not ready. It hides the card after the user dismisses it or completes the steps.
4. The list of VPS hosts contains the hosts from an included SSH configuration file. It does not contain `Host *` patterns.
5. A setup run with a fake `ssh` executable does connect, copy, install, agent install, wait and pair in this sequence. It records the result of each step.
6. A server that needs a sudo password stops the run temporarily. The run continues with the password on standard input. The password does not show in the stored run state, the activity log or the command arguments.
7. A server without Linux or a failed SSH connection stops the run with the message above. A sync port that the Mac cannot connect to does the same. Retry starts the run again.
8. If the server is already paired at the same address, the run skips the pairing.
9. The Setup page shows the number of required steps, the step bar and a Next box with the action of the next step. Each step in the flow moves the page to its row.
10. A paired server with a signed-out task agent shows “Almost ready” and a **Sign in on server** action. This is also true after the app starts again.
11. The server checklist shows the last contact, the free slots, where the orchestrator operates, and the connections that each side polls. These include the connections that stay on this Mac.
12. When the app asks the server for a dashboard link, it sends the signal only to the main process of the service. It never sends the signal to an agent.

The setup also passed one time on a real VPS with Ubuntu 26.04, which the Mac connected to over Tailscale. All the steps together took approximately one minute, and the two instances exchanged a sync round. The user then signed in the task agent of the server, and the paired Mac reported it as ready.
