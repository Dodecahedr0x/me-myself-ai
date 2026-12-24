# Guided setup and VPS setup over SSH

**Status** — Implemented in the desktop app, except where marked *planned*. Covers [US-32 and US-33](../user-stories.md). Builds on the [local agent](local-agent.md), [agents and the app MCP server](agents-and-app-mcp.md) and [instances and sync](instances-and-sync.md) specs, and on the [VPS guide](../vps.md).

## Intent

A new user should reach a working agent without reading the README. The app works out what is already done, does what it can on its own, and asks only for what needs the user: a sign-in in a browser or terminal, a choice of account, or a password it is not allowed to keep.

## Setup guide

**Setup** is a tab in Settings. A workspace with no connections, projects or tasks opens on the Inbox with a [one-account start card](simpler-workspace.md#first-run). After that, while a required step is missing, the Inbox opens with a short card that names the next step and links to Setup. Dismissing the card hides it until a required step stops being ready again.

The page opens with the overall progress: how many required steps are done, a bar with one segment per step, the numbered flow of all six steps (each one jumps to its step), and a **Next** box naming the single next step with its action. The next step is the first required step that isn't ready, else the first optional step that isn't set up, or an *Almost ready* server. When nothing is left, the box says so. A collapsed **How work flows once set up** list explains the loop from accounts to tasks to approval.

The guide shows one row per step, numbered in flow order. Each row has a state the app works out itself on every refresh (*Ready*, *Almost ready*, *Setting up*, *Needs you*, *Not set up* or *Skipped*), its current status, one line on what the step unlocks, and at most two actions. Home's card shows the same progress bar, the count of required steps done and the next step.

| Step | Ready when | What the app does on its own | What it asks the user |
| --- | --- | --- | --- |
| Task agent | The selected CLI is installed and signed in | Picks the installed CLI (Claude Code first, then Codex), as before | Install the CLI, or sign in: **Sign in** opens Terminal with the exact command |
| Accounts | At least one connection exists | If the GitHub CLI is signed in, offers **Connect GitHub as @login** in one click, reusing that login | Pick Google, Slack or other sources |
| Projects | At least one project has a repository, or the user marks it skipped | — | Add a project, or skip |
| Orchestrator | Hermes is ready | Writes Hermes' configuration (existing behaviour) | Install Hermes or sign in |
| Always-on server *(optional)* | A paired instance exists | Installs, starts and pairs a VPS (below) | Choose an SSH host, and a sudo password if the server needs one |
| Delivery | Always ready | Starts in dry mode | Nothing. The row says every send waits for approval |

Required steps: task agent and accounts. The card counts the required steps that are not ready. Optional steps never keep the card open.

Reading the step states never starts inference and never writes to a connected account. The GitHub one-click connection only reads, like any other connection.

## VPS setup over SSH

The Always-on server row lists the hosts in the user's SSH configuration (`~/.ssh/config` and the files it includes). Wildcard patterns are not hosts and are left out. The user can also type a `user@host` destination. The app resolves each host with `ssh -G`, so the shown address, user and port are what OpenSSH would use.

Choosing **Set up** on a host runs these steps in the background. The guide shows each step's progress and result. The app runs one setup at a time.

1. **Connect.** Open one SSH connection in batch mode, reused by every later step. Check that the server runs Linux with systemd and whether the login is root, has password-free sudo, or needs a sudo password. Detect an existing install.
2. **Ask for a sudo password, only if needed.** The guide shows a password field for this host. The password stays in memory for this run, goes to `sudo` on standard input, and is never written to disk, logged or synced. Cancelling ends the run.
3. **Copy the app.** Stream the service files (`*.py`, `ui`, `vendor`, `deploy`) as a tar archive to a temporary folder in the SSH user's home.
4. **Install.** Run `deploy/install-vps.sh` as root. On a server where it is already installed, this updates the code and keeps the workspace, key and logins. If `ufw` is active, allow the sync port 8802 as narrowly as the pairing address allows: on the `tailscale0` interface for a Tailscale address, from the private network for a private address, and from anywhere only for a public address. The sync port accepts only paired instances over mutual TLS either way. The app cannot change a provider's cloud firewall.
5. **Install the task agent CLI.** Install the CLI selected on the Mac (`@anthropic-ai/claude-code` or `@openai/codex`) for the service user with npm, unless it is already installed.
6. **Wait for the service** to report active, for up to 60 seconds.
7. **Pair.** Through the SSH connection (`ssh -W` to the server's loopback dashboard port), request a fresh one-time dashboard link from the service, open a session with it and request a pairing code. Then join from the Mac at `<resolved host>:8802`. If the server is already a paired instance at that address, skip this step.
8. **Sign in the agent on the server.** This needs the user, because the subscription login is interactive. **Sign in on server** opens Terminal with `ssh -t <host> sudo -u memyselfai -i claude auth login` (or the Codex equivalent). The row shows the server's task agent as ready once the paired server reports its selected CLI signed in.

After pairing, connections and the orchestrator move to the server by themselves, as the instances spec describes.

Once paired, the server row is a live checklist built from the synced instance records: installed and paired (address), online and syncing (last seen, any sync error), task agent signed in on the server (free agent slots), where the orchestrator runs, and how many connections the server and this Mac poll. Connections whose login stays on this Mac, such as GitHub CLI accounts, are counted and explained. The row is *Almost ready* while the server is silent or its task agent is signed out. **Sign in on server** uses the host of the last setup, remembered in local settings, or else the SSH host whose resolved address matches the paired server. While a run is in progress, the row shows *step N of 6*, a progress bar, and each step's result and duration.

### Failures

Each failure stops the run, keeps the completed steps' results, and shows what went wrong and the one thing to do about it. **Retry** starts the run again from the first step. Re-running is safe, because the installer is idempotent and pairing is skipped once done.

| Failure | Message |
| --- | --- |
| SSH needs a password, key passphrase or a new host-key confirmation | Connect once from Terminal (`ssh <host>`), add the key to the SSH agent, then retry |
| Not Linux, or no systemd | This server can't run the automatic setup. Use the Docker steps in the VPS guide |
| Wrong sudo password | Ask again for the password |
| Installer or npm fails | The last lines of its output |
| Service not active after 60 seconds | Check `journalctl -u memyselfai` on the server |
| Port 8802 unreachable from the Mac | Allow TCP port 8802 in the provider's firewall, then retry |

### Permission boundaries

- The setup writes only to the chosen server, which the user picked by name. It never sends anything to a connected account.
- It uses the user's own SSH configuration and agent. It stores no SSH keys or passwords. `BatchMode=yes` prevents any hidden prompt.
- The SSH control socket lives in a private temporary folder and is closed when the run ends.
- Pairing uses the existing one-time code and pinned certificates. The code travels only inside the SSH connection.

## Acceptance criteria

- On a fresh workspace, the app opens on the start card in the Inbox. In Settings → Setup, with Claude Code installed and signed in, the task agent row is ready without any click.
- With the GitHub CLI signed in and no connection, one click on **Connect GitHub as @login** adds the account. The accounts row turns ready.
- The Inbox shows the setup card while a required step is not ready, and hides it once dismissed or complete.
- The VPS host list includes hosts from an included SSH config file and leaves out `Host *` patterns.
- A setup run against a fake `ssh` executable goes through connect, copy, install, agent install, wait and pair in order, and records each step's result.
- A server that needs a sudo password pauses the run and resumes with the password on standard input. The password does not appear in the stored run state, activity log or command arguments.
- A non-Linux server, a failed SSH connection and an unreachable sync port each stop the run with the message above. Retry starts again.
- An already-paired server at the same address skips pairing.
- The Setup page shows the required-step count, the step bar and a Next box with the next step's action. Each flow chip jumps to its step.
- A paired server whose task agent is signed out shows *Almost ready* and a **Sign in on server** action, including after an app restart.
- The server checklist reports last seen, free slots, where the orchestrator runs, and connections polled on each side, including those that stay on this Mac.
- Asking the server for a dashboard link signals only the service's main process, never a running agent.

Verified with fixture tests and a fake `ssh` executable, and once against a real Ubuntu 26.04 VPS reached over Tailscale: every step completed in about a minute and the two instances exchanged a sync round. The user then signed in the server's task agent, and the paired Mac reported it ready.
