# Instances, sync and sharing work

**Status** — Partly implemented. The three [implementation phases](#implementation-phases) operate now. [Not implemented](#not-implemented) gives the parts that do not operate yet. Covers US-25, US-26, US-27, US-28 and US-29 in the [user stories](../user-stories.md). See also the [VPS guide](../vps.md).

This specification changes the rule “one process owns a data directory” in the [desktop runtime](desktop-runtime.md). That rule still applies to each instance. But two or more instances can now share one workspace.

## Purpose

The user decides where the agents run. The app supports these setups:

| Setup | What runs where |
| --- | --- |
| **Laptop** | One instance on the Mac. |
| **VPS** | One headless instance on a Linux server that the user controls. The user opens its dashboard through an SSH tunnel. |
| **Laptop and VPS** | Two or more paired instances share one workspace. They sync the workspace data and the logins, and they divide the work by capacity. Each instance continues to work when it cannot reach the other instance. |

Instances speak directly to each other. An instance trusts only the instances that the user paired. The publisher does not operate a relay, a broker or a service between them. A gateway that connects accounts for many users is out of scope. See [future work](#future-work-organisation-gateway).

The app gives one hard guarantee. **Each task, each connection and the orchestrator has exactly one owner instance at a time.** Only the owner can work on the item, poll it or send for it. Ownership changes only through the [ownership protocol](#ownership-protocol). That protocol does not make a specified instance necessary, not even the VPS.

[Takeover](#takeover-when-an-owner-is-gone) is the one path on which two instances can do the same work.

## Terms

- **Workspace**: the tasks, projects, rules, skills, style, activity, connections and logins of the user. One workspace can contain more than one instance.
- **Instance**: one service that operates with its own data directory, identity key, capacity and local resources.
- **Pairing**: mutual trust between two instances of the same workspace.
- **Peer**: an instance that is paired with this instance.
- **Item**: a thing on which only one instance can work at a time. An item is a task, a connection or the orchestrator. For a connection, the work is the polling and the token refresh.
- **Owner**: the one instance that can act on an item.
- **Ownership epoch**: a counter for each item. It increases at each change of owner. It is also the fencing token.
- **Login**: a credential of a connection, for example a connector token, an app password or a refresh token.

## Architecture

```mermaid
flowchart LR
    subgraph Laptop["Laptop instance (macOS)"]
        LUI[Desktop app and dashboard]
        LSvc[Service and app MCP server]
        LDB[(SQLite with ownership records)]
        LKC[Keychain]
        LAg[Task agents and Hermes]
        LSvc --- LDB
        LSvc --- LKC
        LSvc --> LAg
        LUI --> LSvc
    end
    subgraph VPS["VPS instance (Linux, headless)"]
        VSvc[Service and app MCP server]
        VDB[(SQLite with ownership records)]
        VKS[Encrypted credential store]
        VAg[Task agents and Hermes]
        VSvc --- VDB
        VSvc --- VKS
        VSvc --> VAg
    end
    Browser[Browser of the user]
    LSvc <-->|"Mutual TLS: sync log, sealed logins, handoffs"| VSvc
    LSvc -->|Owns| SrcA[Its connections and tasks]
    VSvc -->|Owns| SrcB[Its connections and tasks]
    Browser -.->|"SSH tunnel to the dashboard"| VSvc
```

Each instance runs the same service, which includes the [app MCP server](agents-and-app-mcp.md#the-app-mcp-server). The macOS build adds the desktop window, the Keychain and the local-only sources.

The Linux build is headless. It keeps secrets in an encrypted file. The [phase 1 status](#phase-1-status) gives the sources of the key. The Linux build runs under systemd or Docker.

Each instance has the managed [Hermes orchestrator](hermes-orchestrator.md) installed. Only the owner of the orchestrator runs it.

Because the workspace data syncs, the user can see and act on the tasks of all instances from each dashboard. The owner of the item then does the work.

## Pairing

```mermaid
sequenceDiagram
    actor User
    participant A as Reachable instance (VPS)
    participant B as Other instance (laptop)
    User->>A: Add instance
    A-->>User: One-time code, valid for 10 minutes
    User->>B: Join with the address and the code
    B->>A: Connect and read the certificate of A
    B->>A: Certificate of B and proof keyed by the code
    alt The proof is correct
        A->>A: Spend the code and trust B
        A-->>B: Certificate of A and proof keyed by the code
        B->>B: Check the proof and trust A
        B->>A: First exchange
        A-->>B: Changes, and the workspace key if its rank is higher
    else The proof is wrong
        A-->>B: Refuse and count one wrong proof
    end
```

1. On the reachable instance, usually the VPS, the user opens Settings → Instances and selects **Add instance**. The app shows a one-time code that is valid for 10 minutes. It shows this button only if the instance has a sync listener.
2. On the other instance, the user selects **Join**. The user enters the address of the first instance and the code. The laptop always dials out, so it can pair with a VPS that cannot reach the laptop.
3. Each instance shows the name, the platform and the key fingerprint of the other instance for reference. A valid code is the confirmation of the user, so neither instance asks again.
4. Each instance stores the public certificate of the other instance. All later traffic uses mutual TLS with these pinned certificates. The app does not use the code again.
5. The first exchange sends the workspace key through that channel. This key encrypts the logins in the sync log.

The [phase 2 design](#phase-2-design) gives the proof and the limits of the code. The user installs the app on the second machine before step 2. The [VPS guide](../vps.md) and [VPS setup over SSH](guided-setup.md#vps-setup-over-ssh) give the procedures.

Instances sync only when one instance can reach the other directly. The laptop can dial a VPS if the network and the server firewall permit it. Two laptops can sync only on the same network, or through an address that one of them exposes. A VPN that the user operates is an example of such an address.

The app does not send sync traffic through a third party. When an instance cannot reach a peer, the Instances view shows `unreachable`. After 2 minutes without contact, it shows “Silent; its work moves here after 15 minutes”.

The dashboard of a VPS listens on loopback only. The user opens it with `ssh -L`, or with `deploy/vps-open.sh`. The app does not open a public web port. The sync port is not a web port, and only a paired certificate gets past the pairing request.

### Remove an instance

**Remove** in Settings → Instances does these steps:

1. It revokes the key of the peer. The revocation syncs, so each instance that it can reach also refuses the peer.
2. It rotates the workspace key and seals each login again.
3. It puts a mark on each connection. The connection row then shows “Reconnect to revoke the login VPS kept”, with the name of the removed instance.
4. The items of the removed instance then go through [takeover](#takeover-when-an-owner-is-gone).

A removed instance keeps the logins that it already had. The app cannot erase them remotely. For this reason, the user must connect each account again. The effect on the old login depends on the provider.

## What syncs

| Data | Synced | Notes |
| --- | --- | --- |
| Tasks, threads, options, decisions, questions, answers | Yes | Each field has its own version. See [conflicts](#conflicts). |
| Ownership records and handoffs | Yes | They travel only through the paired channel. They have no signature. See [Not implemented](#not-implemented). |
| Projects, rules, skills, style and Markdown revisions in the workspace database | Yes | The memory files of Hermes do not sync yet. See [Not implemented](#not-implemented). |
| Activity metadata and content | Yes | |
| Proposed actions, approvals, delivery records and receipts | Yes | |
| **Logins** in the credential store of the app: connector tokens, app passwords, refresh tokens | Yes | The workspace key encrypts them from end to end. Each instance decrypts them into its own Keychain or encrypted store. Logs do not contain them. |
| AI subscription sign-ins for Claude Code, Codex and Hermes | No | The user signs in on each instance. See [shared agent setup](agents-and-app-mcp.md#shared-agent-setup). |
| Worktrees | Only with a handoff | They travel as a Git bundle. |
| Repository checkouts | No | Projects link repositories by origin URL. Each instance maps that URL to its own local path, if it has one. |
| Identity, peers and added checkouts of the instance | No | They stay on their instance. |
| Settings for the AI CLI, the orchestrator subscription, the slots and the preference | No | Each instance has its own values. |

Sync uses an append-only log of changes on each instance. Hybrid logical clocks give the order of the changes. The instances exchange their logs through the paired channel, and each instance applies the changes that it did not see before. A daily [storage cleanup](performance.md#storage-cleanup) deletes the entries that a later entry replaced.

The data stays in the data directory of each instance. Put that directory on an encrypted disk. The [VPS guide](../vps.md) also tells the user this.

## Ownership protocol

Two instances can lose contact at any time. Neither instance can know if the other one sleeps or if only the network failed. Without a third machine, a rule that uses timeouts or majorities cannot let both instances work safely.

This protocol gives each item to one owner. Usually, ownership moves only when the owner hands the item over. Each instance continues to work on the items that it owns, with or without its peers.

```mermaid
stateDiagram-v2
    [*] --> Owned: An instance creates the item at epoch 1
    Owned --> Offered: The owner offers the idle item at epoch + 1
    Offered --> Owned: The receiver confirms and becomes the owner
    Offered --> Owned: The receiver declines and the old owner continues
    Offered --> Cancelled: No answer for 10 minutes
    Cancelled --> Owned: The receiver acknowledges and the old owner continues
    Cancelled --> Owned: The owner sees the confirmation of the receiver
    Owned --> Owned: Takeover after 15 minutes of silence, at epoch + 2
    note right of Offered
        Neither instance acts
        until ownership is clear
    end note
```

### Rules

1. **Creation.** The instance that creates an item owns it at epoch 1.
   - Only the owner of a connection creates tasks from the evidence of that connection. The evidence key prevents duplicate tasks.
   - The orchestrator can call `dispatch_task` on an instance that does not own the connection. The app then forwards the call to the owner of the connection. If the owner is unreachable, the dispatch waits.
   - The user can type a task. The instance on which the user types it creates the task.
   - If capacity makes another instance the better choice, the creator then hands the task over. See rule 3.
2. **Action.** An instance acts on an item only while its own records show it as the owner at the latest epoch. It must also have no pending offer for the item. To act is to run an agent, write to the thread or worktree of the task, poll, refresh a token or dispatch a write. The [known risks](#known-risks) give one exception for tokens.
3. **Handoff.** The current owner hands the item over in this sequence:
   1. The receiver asks for the item, or the owner offers it.
   2. The owner offers only an idle item. No agent and no send operates for that item. The delivery state is already in the record of the task.
   3. The owner writes an offer with the item, the new epoch and the new owner. For a task with a worktree, the worktree bundle travels with the offer. From then on, the owner does not act on the item.
   4. The receiver stores the owner record and confirms. Only then does it act.
   5. If the receiver does not confirm, the offer stays in the sync log and goes out with the next exchange. The receiver ignores an offer for an epoch that it already holds. The [cancellation rule](#handoff-through-the-log) applies after 10 minutes.
4. **Fencing.** Each synced change to a task or a connection carries the epoch of the writer. Peers refuse a change from an older epoch. When an instance receives a record with a higher epoch than its own, it stops work on that item at once.
5. **Sends.** Before an external write, the owner records a *send intent* with the action version and the epoch. The intent stays on disk, so a crash does not erase it. The intent and its outcome travel with the task.
   - After a restart, a task with an open send becomes `uncertain`. The app never sends it again blindly.
   - A new owner does not send a version that already has an intent, unless a reconciliation shows that the provider did not get it.
   - Today the user does the reconciliation. The user tells the app if the message arrived.
   - [Known risks](#known-risks) gives one path in which a takeover does not obey this rule.

During a handoff, only the owner can offer the next epoch. For this reason, two instances cannot own an item at the same epoch after a handoff. This does not use a shared clock, a quorum or a third instance. Equal epochs can occur only when the user pairs two workspaces, or when two instances take over at the same time. The [ownership records](#ownership-records) section tells how the app corrects that.

### Planned absence

The user or the system usually announces an absence. Before it sleeps, quits or stops, an instance hands its items to a peer that it can reach and that can do the work. A macOS instance uses the will-sleep notification of the system and the quit signal. A headless instance uses the stop signal of its service.

An item stays with its owner if no peer can take it. Agents that operate at that time get a maximum of 20 seconds to finish. If an agent does not finish, its task stays with its owner. On a stop, the app stops that agent and queues the task again at the next start.

When the instance comes back, it can ask for items back under the usual capacity preferences. [Phase 3](#preparation-for-an-absence) gives the details.

### Takeover when an owner is gone

An owner cannot always hand over its items. Examples are a crash, a dead disk, a lost laptop, or a laptop that slept before it handed over its items.

The other instances take over the items automatically. They do it after 15 minutes of silence, or at once when the user removes the owner. The app does not ask the user. See [automatic takeover](#automatic-takeover) for the rules.

When the old instance connects again, it sees the higher epoch and stops. The new owner keeps the unsynced work of the old instance on the related tasks as discarded attempts.

This is the only path where duplicate work is possible. It occurs only if the silent instance still operated, could not reach its peers, and could still reach the internet.

The app has separate protection for sends. A task that was in the `sending` state becomes `uncertain`. The user must approve the pending version of a task after takeover. This applies even where a rule lets the app send it without approval, because a send is an external write.

## Conflicts

Ownership prevents conflicts in the work on tasks. Conflicts occur only for data that the user edits by hand on two instances that have no contact.

- **Editable fields.** Titles, rules, project membership and snooze time use the last writer for each field. The hybrid logical clock decides. If the clocks are equal, the instance ID decides.
- **Task state.** The state is a field like the others. Ownership makes this safe, because only the owner moves the state forward.
- **Answers.** Two answers to one question from different instances also use the last writer for each field. The app does not yet show the answer that lost. See [Not implemented](#not-implemented).
- **Approvals.** Two approvals of the same action version are one approval. An approval of an older version never authorizes a newer version. An approval on an instance that is not the owner syncs to the owner, and the owner sends.
- **Skills and style.** Each revision is a separate record, so both revisions sync. A field of one record uses the last writer. The app does not yet ask the user to merge them. See [Not implemented](#not-implemented).
- **Discovery.** Two instances without contact can find the same item. Only the owner of the connection makes tasks from its evidence, so the same email never becomes two tasks.

## Dividing work

Each instance sends its capacity with each exchange, usually every 5 seconds. The capacity contains:

- free and total agent slots. The default is 2 on a Mac and the CPU count minus one on a VPS. The user can change the value.
- if the selected task CLI is ready, and if Hermes is ready
- the origins of the repositories for which it has checkouts, and if it can clone
- its platform
- its state: `active`, `sleeping` or `stopping`
- if it uses battery power
- the preference of the user: **Run here first**, **Overflow only** or **Never run agents**

An instance is **eligible** for a task if it is active, its task CLI is ready and its preference is not **Never run agents**. For a repository, it must have a checkout or be able to clone. For a check that only one platform can do, it must have that platform. See [checks this machine cannot run](task-execution.md#checks-this-machine-cannot-run). A task that uses a desktop-only source stays with its owner.

When the owner has no free slot or is not eligible, it offers the queued task to the best eligible peer. It ranks the peers in this order:

1. **Run here first** before **Overflow only**
2. An instance that does not use battery power
3. The largest number of free slots
4. The lowest instance ID, which always gives the same result

If the owner cannot reach a peer, the task stays in the queue of its owner. It waits for a free slot or for a peer. An idle instance with free slots can ask its peers for queued tasks for which it is eligible.

**Connections.** Connections go to an always-on owner if possible. After the user pairs a VPS, the Mac offers its connections to the VPS. It keeps the desktop-only sources, such as local folders, desktop chats and the frontmost app. A macOS instance always owns those.

**Tokens.** A task can use a connection that a peer owns. The task then uses the synced login. If the token expired, the instance that uses it refreshes it. See [known risks](#known-risks).

**Orchestrator.** The orchestrator also goes to an always-on owner. If the laptop cannot reach a VPS, it runs the orchestrator only if it already owns it. In all cases, the laptop continues discovery for the connections that it owns, with one new CLI run for each item.

**Manual moves.** The user can move a task with **Run on…** in the task detail. This does a handoff, which includes the worktree bundle. The app does not push anything to a hosting provider.

## Instances view

Settings → **Instances** shows this instance, and then each peer. For this instance it shows:

- the name, the platform and the fingerprint
- the sync port, or a note that it dials out
- the number of items that it owns
- the instance that runs the assistant
- the added checkouts

For each peer it shows:

- the name, the platform and the fingerprint
- the connection state and the time of the last exchange
- the free and total slots, the preference and the battery state
- the number of items that it owns

It also shows a removed instance that still owns items, for example work on its local folders.

The view has **Add instance**, **Join**, **Add checkout**, **Rename**, **Remove**, the preference and the slots. Takeover is automatic, so it has no button.

Each row in the inbox, the task list and the board shows the owner of the task. This includes the tasks that this instance owns. The user can filter the task list and the board by instance. See the [dashboard specification](dashboard.md#acceptance-criteria).

## Failures

| Situation | Behavior |
| --- | --- |
| The laptop sleeps. | Before it sleeps, it hands its tasks and connections to the VPS. The VPS continues to poll, discover and work. Desktop-only sources stop, and they get the missed activity after the laptop wakes. |
| The VPS is unreachable. | The laptop continues to work on all the items that it owns, and it can send. The items of the VPS wait for it. Their rows name the VPS as the owner, and the Instances view shows that the VPS has no contact. After 15 minutes of silence, the [takeover](#automatic-takeover) rules apply. New tasks that the user creates on the laptop run there. |
| The instances have no contact, but both are online. | Each instance continues with the items that it owns. No item gets work or a send from both, unless a [takeover](#takeover-when-an-owner-is-gone) occurs. After they connect again, the evidence key merges the proposals. The app then divides the queued work again. |
| The laptop crashes before it hands over its items. | After 15 minutes of silence, the VPS takes over the tasks and connections that it can serve. |
| A coding task waits for an answer when its owner becomes silent. | The new owner keeps the question on the screen and runs no agent for it. After the user answers, the task starts a new worktree from the checkout of the new owner. The app queues a task again if an agent worked on it. |
| An instance stops for a time and continues after a takeover. | Its next synced change carries an old epoch, and the peers refuse it. The instance gets the higher epoch and stops work on the item. |
| Something interrupts a handoff. | The owner still owns the item. It does not act until the receiver confirms or acknowledges the cancellation. No item gets two owners or no owner. |
| The clocks of the peers differ. | Ownership in a handoff does not use the clocks. A large difference changes only the order of fields that the user edits by hand. |
| A peer has a different app version. | The sync protocol has a version number. The two instances must have the same protocol version. If not, the exchange fails with “Update both instances to the same version to sync.”, and the peer shows as `unreachable`. |
| The clone of a repository fails during a handoff. | The receiver declines, and the owner continues at once. The owner does not offer that task to that instance again for one hour. |

## Security boundaries

- Paired instances fully trust each other, also with logins. Pair only machines that you control.
- Logins travel only through the paired channel. The workspace key encrypts them in the sync log. The secret store of each instance protects them at rest.
- Handoff and ownership records come only from a paired peer through mutual TLS. They have no signature of their own yet. See [Not implemented](#not-implemented).
- Agents on each instance reach the workspace only through the [app MCP server](agents-and-app-mcp.md). Their capabilities are limited to their task. They never see the credentials of a connector.
- The headless instance has no endpoint that gives access without authentication. Its loopback dashboard uses the same session for each launch as the desktop.

## Implementation phases

1. **Headless service on Linux.** The service does not depend on AppKit. The phase adds the encrypted credential store, an install script and a Docker image. The setups *Laptop* and *VPS* operate.
2. **Pairing, sync and ownership.** The workspace state and the logins sync. Each agent run, poll and send checks ownership, even with one instance. The phase adds handoffs, fencing, send intents and the Instances view.
3. **Capacity.** The phase adds the division of work by capacity, handoffs before an absence, worktree bundles, **Run on…** and automatic takeover.

Each phase must satisfy its [acceptance criteria](#acceptance-criteria).

## Phase 1 status

Implemented:

- **The same service runs headless on Linux.** The default data directory is `$XDG_DATA_HOME/memyselfai`.
  - `--port` sets a constant port for SSH tunnels.
  - `--launch-file` writes the one-time dashboard link to a file that only its owner can read.
  - `SIGUSR1` makes a new link.
  - `--bind` is for containers that publish their port on loopback.
- **Encrypted credential store** (`vault.py`). If the macOS Keychain is not available, the app seals the credentials of the connectors with AES-256-GCM. The seal of each record includes its identity, so another identity cannot use the ciphertext. The store uses the `cryptography` package.
- **Key of the store.** The key comes from a systemd credential or from a key file. If neither exists, the app creates a `0600` file in the data directory.
- **Docker image and compose file.** The image runs as a user that is not root. It keeps all persistent data in one volume. It publishes the dashboard port on loopback only.
- **systemd installer** (`deploy/install-vps.sh`). It adds a dedicated user and sandbox directives. If `systemd-creds` is available, it also adds an encrypted credential that only this host can read.
- **`deploy/vps-open.sh`.** It opens the tunnel and a new link.

Not done yet:

- Nobody made sure that Google browser sign-in operates on a server.
- The installer passed a syntax check and a run in a container without systemd. It did not run on a real systemd host.

## Phase 2 design

This section gives the details of phase 2. If it is narrower than the sections above, this section applies. [Phase 3 design](#phase-3-design) applies over both.

### Transport

An instance that peers must reach starts a sync listener with `--sync-port`. The default is off. The listener uses HTTPS with mutual TLS.

Each instance has a self-signed P-256 certificate. The app makes it with `openssl` when it first uses the identity. The SHA-256 fingerprint of the certificate is the identity of the instance.

The listener trusts only the certificates of paired peers. All requests except the pairing request must have a client certificate from a trusted peer.

A laptop usually has no listener and dials out. One exchange carries changes in both directions. Thus a peer that cannot dial back still gets all the changes. The instances exchange every 5 seconds, and immediately after a local change.

### Pairing code

1. **Add instance** shows a code with 120 random bits. It is valid for 10 minutes. Only one code exists at a time.
2. **Join** connects to the address and reads the certificate of the listener. It sends its own certificate and an HMAC of both fingerprints. The code is the key of the HMAC.
3. The listener checks the proof and answers with its own proof. The code is then spent. An attacker between the two instances must know the code to continue. Five wrong proofs also spend the code.
4. Both instances trust each other at once, because the code proves both ends. Both show both fingerprints. **Remove** cancels a pairing at any time.
5. The first exchange sends the workspace key. The instance with the higher key rank gives its key to the other one. The rank is the key version. If the versions are equal, a hash of the key decides.

The data on both instances merges. The instance that joins can already contain data.

### The change log

After an instance gets its first peer, each write to synced data also adds a change to its log. A change contains the origin instance, the origin sequence, the hybrid logical clock, the record, the field, the value and the ownership epoch.

Instances exchange log entries by their local sequence. They store and forward the entries of a third instance. For this reason, three instances get the same data through any path that connects them.

- An instance applies each change once. The origin and the sequence identify it.
- Fields use the last writer on the clock. If the clocks are equal, the instance ID decides.
- The state of a task is a field like the others. The app does not merge it from an event log.
- The app adds activity entries and never merges them.
- When an instance first gets a peer, it writes all its current records to the log as a baseline.

The identity and the peers of the instance do not sync. The settings for the AI CLI and the subscription of the orchestrator also do not sync. Phase 3 adds the slots and the preference to this list.

### Logins

Logins in the credential store of the app travel as `@secret` changes. The store is the macOS Keychain or the encrypted file. The app seals each login with the workspace key. The receiver opens the seal and writes the login into its own store.

The seal is an HMAC-SHA256 keystream with a separate HMAC-SHA256 tag. The tag covers the identity, the nonce and the ciphertext. This uses only the standard library, because the Mac service has no `cryptography` package.

Logins that other tools hold do not sync: Google sign-ins through a browser profile, and AI subscriptions. The `gh` sign-in is the exception for Git:

- Every 10 minutes, each instance looks for the logins of the connected GitHub accounts in its GitHub CLI. It copies each token into the app store as `github-cli:<login>`. The token then syncs with a seal, like the other logins.
- Peers use it to clone and fetch repositories from `https://github.com/`. They also use it for GitHub API calls when the GitHub CLI has no login on that instance. A local CLI login always comes first.
- The app gives the token to Git as an HTTP header through the environment. It never puts it in arguments, configuration or logs.
- A clone with this token uses HTTPS, although the Mac that registered the repository can use a different protocol.
- For a repository, a peer uses the login of the account that connected it. If there is none, it uses the only connected account.

A connection that depends on one of these logins polls only from an instance where that login exists. Connections through a Google browser profile are always desktop-only.

### Ownership records

The `owners` records contain `{item, owner, epoch}` for `task:<id>`, `connection:<id>` and `orchestrator`. When an instance creates a task or a connection, it writes the owner record before the row. Thus a peer never sees the row without its owner.

At start, an instance claims each item that has no record. It also claims the orchestrator if no instance owns it.

Owner records merge by the higher epoch, not by the clock. Two records can have the same epoch and different owners. This occurs when the user pairs two workspaces that each held the item, or when two instances take over at the same time. The lower instance ID then wins on both instances, and the app logs the event.

### Handoff through the log

Handoffs are records in the synced log. Thus they operate even if only one instance can dial the other.

```mermaid
sequenceDiagram
    participant O as Owner
    participant L as Synced log
    participant R as Receiver
    O->>O: Check that the item is idle
    O->>L: Offer with epoch + 1, and bundle if necessary
    Note over O: The owner stops work on the item
    L->>R: Next exchange
    alt The receiver can take the item
        R->>L: Owner record at epoch + 1 and answer confirmed
        L->>O: Next exchange
        Note over R: The receiver acts
    else The import fails
        R->>L: Answer declined with the reason
        L->>O: Next exchange
        Note over O: The owner acts again
    else No answer for 10 minutes
        O->>L: Mark the offer as cancelled
        L->>R: Next exchange
        alt The receiver did not confirm
            R->>L: Answer cancel_ack
            L->>O: Next exchange
            Note over O: The owner acts again
        else The receiver confirmed before
            L->>O: Higher owner record
            Note over R: The handoff is complete
        end
    end
```

1. The owner writes the offer `{item, epoch: current+1, from, to}`. From then on, it does not act on the item. It offers only an idle item: no agent operates, and no send is open.
2. The receiver gets the offer. It checks that its owner record is at `epoch-1` and that the owner did not cancel the offer. It then writes the owner record `{owner: itself, epoch}` and answers `confirmed`. Only then does it act.
3. If 10 minutes pass with no answer, the owner marks the offer as cancelled. The receiver answers `cancel_ack` only if it did not confirm before. The owner acts again only after it sees `cancel_ack`. If it sees the higher owner record of the receiver, the handoff is complete.

An offer is pending until the receiver answers `cancel_ack` or `declined`, or until its owner record arrives. While the offer is pending, neither instance acts.

### Fencing

A change to a task or a connection carries the owner epoch that the writer knows. A peer refuses a change with an older epoch than its own record. It logs “Refused change from an older owner”.

### Checks in the engine

- The scheduler runs agents, polls connections, discovers events and sends only for the items that this instance owns. It checks ownership again before it saves the result of an agent.
- The owner of a connection processes its events.
- The user can approve a task on an instance that does not own it. The app records the approval for that exact version and syncs it. The owner then sends that version.
- The orchestrator can dispatch evidence from a connection that a peer owns. The app then records a dispatch request, and the owner of the connection creates the task.
- Before a send, the owner records a send intent on the task. It contains the version, the epoch and the instance.
- If a crash interrupts a send, the task becomes `uncertain` at the restart. The user reconciles it. The app never sends it again blindly.

### Instances view in phase 2

Phase 2 added the [Instances view](#instances-view) with **Add instance**, **Join** and **Remove**. It first also had **Confirm**, **Reject** and handover buttons. Phase 3 removed them, because pairing, the placement of connections and takeover are now automatic. [Remove an instance](#remove-an-instance) gives the effect of **Remove**.

Phase 2 did not contain handoffs by capacity, planned absence, worktree bundles, **Run on…** and takeover. Phase 3 added them.

## Phase 3 design

This section tells how phase 3 divides the work and hands it over before an absence. If it is narrower than the sections above, this section applies.

### Capacity on every exchange

[Dividing work](#dividing-work) gives the content of the capacity. The capacity of a peer is fresh for 60 seconds after its last exchange.

The slots and the preference are settings of each instance in Settings → Instances. They do not sync. The default is 2 slots on a Mac and the CPU count minus one on other platforms, with a minimum of 1. An instance runs a maximum of one task for each slot. Before phase 3, the maximum was 6 tasks.

### Pinned tasks

Some tasks stay with their owner, for the division of work and for absences:

- tasks with local evidence, such as a folder or a desktop chat
- tasks from a connection through a Google browser profile
- app self-checks and app findings
- coding and bug tasks for which nobody selected a repository yet. The selection uses the checkouts of that instance.

A task with a repository can move only to an instance that has a checkout of the same origin or can clone it. See [worktree handoff](#worktree-handoff). The user can still move a pinned task with **Run on…**.

### Scheduling

Each owner does this check approximately every 5 seconds. It examines each queued task that it owns, that is not pinned and that is due. It does not offer the same task again for 60 seconds.

```mermaid
flowchart TD
    Q[Queued task that is due] --> P{Is it pinned?}
    P -->|Yes| Stay[Keep it here]
    P -->|No| F{"Is this instance eligible, with a free slot?"}
    F -->|No| B{Is there a fresh eligible peer with a free slot?}
    F -->|Yes| O{Is the preference here Overflow only?}
    O -->|No| Stay
    O -->|Yes| R{Does the best peer have the preference Run here first?}
    R -->|No| Stay
    R -->|Yes| Offer
    B -->|No| Wait[Keep it in the queue]
    B -->|Yes| Offer[Offer it to the best peer]
```

1. The owner keeps the task if it is eligible and has a free slot. An *Overflow only* instance is the exception. It offers the task if a fresh *Run here first* peer is eligible and has a free slot.
2. If it cannot keep the task, it offers the task to the best fresh eligible peer with a free slot. The rank is the same as in [dividing work](#dividing-work).
3. If there is no such peer, the task stays in the queue.

### Pulling

An instance pulls work if it is eligible, is active and has free slots after its own work. It asks for queued tasks that are not pinned. The owner of the task must be a fresh peer that has no free slot or is not eligible. The instance asks a maximum of once in 60 seconds for each task. The request goes through the log, and the owner offers the task only while it is idle.

### Preparation for an absence

The service prepares for an absence after one of these signals:

- **Sleep on a Mac.** The desktop host registers for the power notifications of the system. On “will sleep”, it sends `SIGUSR2` to the service. It then holds the sleep for a maximum of 25 seconds, or until the service answers with `SIGUSR1`.
- **Quit or stop.** `SIGTERM` comes when the user quits the Mac app, or from `systemctl stop` or `docker stop`. The service prepares and then exits. systemd waits for a maximum of 60 seconds, and Docker for 30 seconds.

```mermaid
sequenceDiagram
    participant H as Desktop host or service manager
    participant S as Service
    participant P as Best fresh peer
    H->>S: SIGUSR2 before sleep, or SIGTERM before stop
    S->>S: Report sleeping or stopping, start no new task
    loop Every 0.3 seconds, for a maximum of 20 seconds
        S->>P: Offer each idle item
        P-->>S: Confirm
    end
    alt Sleep
        S->>H: SIGUSR1
        H->>H: Let the Mac sleep
    else Stop
        S->>S: Stop the agents and exit
    end
```

During the preparation, the instance reports `sleeping` or `stopping`. It starts no new task and pulls nothing. For a maximum of 20 seconds, it waits until its agents and sends finish. It hands each idle item to the best fresh peer that can take it:

- tasks that are not pinned and not closed. This includes tasks that wait for an approval or an answer, so the user can still act from the other instance.
- backlog tickets, but only together with their connection. See [several instances](ticket-board.md#several-instances).
- connections that the peer can poll. Connections through a Google browser profile or a `gh` sign-in stay.
- the orchestrator, if Hermes on the peer is ready

The instance exchanges every 0.3 seconds until the peers confirm all offers or the time ends. An offer without an answer at the end stays pending, and the usual cancellation after 10 minutes applies.

If an agent still operates at the end, its task stays with its owner. After a stop, the app queues that task again at the restart, as before.

If the instance has no fresh peer, it does not wait, and the work stays with it.

After the Mac wakes, the instance continues its usual work. It gets tasks back only through [pulling](#pulling). Connections stay with the peer until a preference or a takeover moves them.

### Run on

The task detail shows **Run on** with the name of each paired instance. It records a move request for that task. The owner offers the task when it is idle.

The app does not show the button for a task that is done, dismissed, skipped, `sending` or `uncertain`. For a task with a repository, the app refuses the request in these cases:

- The target is a fresh peer that has no checkout of the origin and cannot clone.
- The user moves the task to this instance, and this instance has no checkout. The message tells the user to add one.

### Worktree handoff

A coding task can move after it has a repository. The receiver must have a checkout of the same origin or be able to clone it.

```mermaid
flowchart TD
    Offer[Owner makes a snapshot and a bundle] --> Size{Is the bundle larger than 4 MB?}
    Size -->|Yes| Stay[The task stays with its owner]
    Size -->|No| Has{Does the receiver have a checkout of the origin?}
    Has -->|Yes| Import[Import the bundle into a private task clone]
    Has -->|No| Clone[Clone the origin into checkouts/]
    Clone -->|Success| Import
    Clone -->|Failure| Decline[Decline with the reason]
    Import -->|Success| Confirm[Confirm and become the owner]
    Import -->|Failure| Decline
    Decline --> Resume[The old owner continues at once]
```

#### Checkouts by origin

The repository paths in a project belong to the instance that registered them. Each instance tells its peers the normalized origin URLs of its checkouts, such as `github.com/owner/repo`. These are the project repositories that exist on that machine. They also include the checkouts that the user added with Settings → Instances → **Add checkout**. Added checkouts stay local.

#### Project folders on other instances

The instance that registers a project folder records three values in the synced `origins` map of the project. The values are the origin, the remote URL and the ID of the instance. It also adds them for folders that the user registered before this map existed.

All other instances treat that path as a name on another machine:

- They never run Git on the path, and they never ask for access to it.
- Only the owner of a task looks for its checkout and asks the user for one. See [checkout questions](performance.md#checkout-questions).
- When they prepare a task, they use their own checkout of the same origin. If they have none, they clone the remote into `checkouts/` in their data directory.
- A simple lookup never clones.
- If a clone fails, the app logs it and ignores the folder for that task.

The app uses the recorded origin to match events to projects, and for the ignore list. Thus an ignored project stays ignored on each instance. If the user edits a project on a peer, the app keeps the folders of the other machine and does not examine them.

#### Bundle at offer

When the owner offers a task with a worktree, it makes a snapshot of the worktree. The snapshot includes uncommitted and untracked files. The app makes the snapshot commit with a temporary index, so it does not change the index and the files of the user.

The app then writes a Git bundle of the task branch and the snapshot. The bundle starts at a base commit:

- The base is the merge base of the task branch and the remote-tracking branches of the clone.
- A private task clone can have no remote-tracking branches. The base is then the commit from which the clone started.
- If the base is the tip of the branch, the bundle starts one commit earlier. This includes the branch reference.

The bundle travels with the offer as a synced `bundles` record. The app cannot send a bundle larger than 4 MB, so that task stays. The app deletes the record after the receiver confirms.

#### Import before confirmation

1. The receiver creates its own private task clone (`clones/task-<id>`) from its checkout of the origin. See [task execution](task-execution.md).
2. It fetches the branches of the checkout into the clone for the history.
3. It checks the bundle in the clone. If the base commit is missing, it fetches `origin` into the checkout one time. If the task works on a pull request, it also fetches the head of that pull request into the clone.
4. It moves the branch `memyselfai/task-<id>` of the clone to the commit from the bundle. It restores the snapshot as uncommitted changes.
5. Only then does it confirm.

The import does not change the branches or the files in the checkout of the user. If the import fails, the receiver answers `declined` with the reason, and the owner continues at once. The sender keeps its own worktree.

#### Clone when missing

An instance with Git tells its peers that it can clone. A receiver without a checkout clones the origin of the task into `checkouts/` in its data directory. It uses the synced GitHub login or its own Git credentials. It then imports the bundle. A clone reads the repository and writes nothing to it, so the app does not ask the user.

- An instance clones one repository at a time. It uses a temporary folder near the target, and it renames the folder only after the clone is complete.
- A caller that waits for the same origin uses the finished clone. A failed clone leaves nothing that a later task can use by mistake.
- If the clone fails, the receiver declines. The owner does not offer that task to that instance again for one hour.
- The user can still use **Add checkout** to give the app an existing clone.

### Permission limits

**Only writes and sends involve the user.** The coordination between instances never asks the user for anything. This applies to pairing after the code, handoffs, the placement of connections, takeover and clones.

The user approves only an action that writes to a repository or sends something, such as mail, messages or calendar events. The usual [dry mode and rules](delegation-and-style.md) apply.

### Always-on preference

**Connections and the orchestrator prefer an always-on instance.** A Mac instance that sees an active peer on another platform offers it each connection that the peer can poll. It does this approximately once in a minute, while the connection is idle. It also offers the orchestrator if Hermes on the peer is ready.

If that peer stops and hands the items back, the Mac offers them again when the peer is active. The view has no handover buttons.

### Automatic takeover

Approximately every 5 seconds, each instance looks for peers that were silent for 15 minutes. It also looks for removed peers that still own items.

```mermaid
flowchart TD
    S[A peer is silent for 15 minutes or removed] --> Rank{Is this the best live instance?}
    Rank -->|No| Leave[Leave the items to the better instance]
    Rank -->|Yes| Serve{Can this instance serve the item?}
    Serve -->|No| Stay[The item stays with the silent owner]
    Serve -->|Yes| Take[Write an owner record at epoch + 2]
    Take --> Kind{"What was the state of the task?"}
    Kind -->|"Sending, or uncertain"| Unc[Mark it uncertain and keep the draft]
    Kind -->|"With a worktree, question"| Ask[Keep the question and run no agent]
    Kind -->|"With a worktree, other state"| Fresh[Queue it for a new worktree]
    Kind -->|"No worktree, working or reviewing"| Queue[Queue it again]
    Kind -->|"No worktree, review"| Hold[Keep the draft for approval by the user]
```

1. **One instance takes over.** Only the best live instance does it. The rank prefers an active instance, then one that is not a Mac, then one without battery power, then the lowest instance ID. If two instances take over at the same time, the rule for equal epochs keeps the lower instance ID.
2. **It takes the items that it can serve:**
   - tasks without local evidence or a desktop source
   - connections that can move
   - the orchestrator, if its own Hermes is ready
3. **Repositories.** It takes a task with a repository only if it has a checkout of the origin or can clone it. If the clone fails, the app logs it and the task stays with the silent owner.
4. **Epoch.** For each item, it writes an owner record at epoch + 2. This also overrides a handoff that the old owner offered immediately before it became silent.
5. **The old instance returns.** It applies the higher epoch and stops work on those items. Peers refuse its changes from the older epoch. The new owner keeps a maximum of 20 refused task changes on the task as discarded attempts. The capacity schedule and the connection preference then divide the items as usual.

The state of a task after takeover depends on its worktree. The app cannot get a worktree that stayed on the silent instance.

- **Task with an open send.** A `sending` or `uncertain` task is `uncertain` after takeover, with or without a worktree. It keeps its draft. The app does not send again until the user reconciles the task.
- **Task with a worktree.** It starts again from a new worktree. The app queues the task and removes its draft. The reason on the task tells the user this.
- **Task with a worktree that waits for an answer.** It keeps its question and does not run at takeover. It gets its new worktree after the user answers. An earlier version queued it again, and its agent asked the same question again. In 10 days of real use, this caused 355 of 721 repeated questions.
- **Task without a worktree.** A task that an agent worked on or reviewed goes back to the queue. A task that waits for approval keeps its draft, but the user must approve the version before the app sends it.

The checkout of the new owner stays the checkout of the task, even when no project registers that folder. Thus the preparation does not ask where the checkout is.

A laptop that was offline also sees its VPS as silent, and it can take over the items of the VPS. While the laptop is offline, it cannot poll or send. After it connects again, the preferences move the connections back to the VPS.

### Known risks

- **Two active instances.** During a takeover, two instances can both reach the internet but not each other. Both can then work on the same item.
- **Token refresh.** An instance that is not the owner can refresh an expired token during a send. If the provider rotates the refresh token, the login of the owner can become invalid until the new one syncs.

## Phase 2 status

Implemented in `sync.py`, with checks in the engine, the app MCP server and the dashboard:

- The identity of the instance, pairing with a one-time code, and the mutual TLS listener (`--sync-port`). Since phase 3, the code gives trust at once. The installer and the Docker image set the listener to port 8802.
- The change log with hybrid logical clocks, the last writer for each field, the relay through any peer, and a baseline at the first pairing. Activity and logins sync. The workspace key seals the logins.
- Owner records, task creation by the owner of the connection (dispatch requests), and handoffs through the log with the 10-minute cancellation.
- Fencing by epoch, the relay of approvals to the owner, and send intents.
- Settings → Instances, owner labels on the rows of tasks and connections, and **Remove** with key rotation and reconnect marks.

Results of the tests:

- `tests/test_sync.py` covers the seals, the log and the ownership. For the log, it covers convergence, repeated changes, edits without contact and local-only settings. For the logins, it covers their absence from captured exchanges and the key rotation. For ownership, it covers handoffs, cancellation, the race of cancellation and confirmation, fencing and move requests.
- Pairing through real mutual TLS on loopback gives matching fingerprints and immediate trust on both instances. The listener refuses wrong, reused and expired codes, and a client certificate without a pairing.
- With two full engines, a task runs only on its owner. The owner sends after an approval on the other instance. After a handoff, only the VPS polls the connection. An orchestrator dispatch goes to the owner of the connection.
- The fault harness runs two and three instances for 400 random steps for each seed. It makes partitions, crashes, offers, timeouts and new items. Some crashes occur between the send intent and the send.
- After each step, no item has two instances that act on it, and no fixture write goes out twice. After the network heals, each item has exactly one owner.
- The harness fails if the owner can act during an offer. It also fails if the owner can continue after a cancellation without the acknowledgement of the receiver.

A test from end to end between a Mac and the Docker image gave these results:

- The listener refused a wrong code, and the fingerprints matched.
- One task went in each direction. The first exchange took 10.7 seconds, and later exchanges took approximately 5 seconds.
- A login arrived in the encrypted store of the VPS, with no plaintext in `vault.json`.
- The VPS polled a connection immediately after it became the owner at epoch 2.

Nobody tested these yet:

- pairing across the internet with a real VPS
- sync with a large workspace. The baseline sends each record and each activity entry.
- the Instances view in a browser

## Phase 3 status

Implemented:

- the capacity in each exchange, the slots and the preference of each instance, and the slot limit
- pinned tasks, scheduling and pulling in `Engine.balance`
- planned absence in `Engine.prepare_absence` and the sleep hook in the desktop host
- the `SIGTERM` procedure, with longer stop timeouts for systemd and Docker
- **Run on…** in the task detail, the peer state and preference in Instances, and the slots and preference in Settings → Instances
- worktree handoff, automatic takeover and the always-on preference

The class `CapacityTests` in `tests/test_sync.py` shows these results:

- A laptop with no free slot hands a new task to the VPS.
- An *Overflow only* VPS leaves work on a laptop with free slots. It sends its own new task to that laptop.
- Pinned tasks never move automatically.
- An idle VPS pulls work from a full laptop.
- An instance obeys the slot limit.
- An absence hands these items to the VPS: tasks that wait for approval, queued tasks, a mail connection and the orchestrator. A task with local evidence and a `gh` connection stay.
- Nothing new starts during the preparation, and the work continues after the Mac wakes.
- If there is no peer, the work stays.
- **Run on…** moves a task.

The scheduling and absence tests fail if a developer removes the offer step or the connection filter.

A test from end to end between a laptop service on a Mac and the Docker image gave these results:

- `SIGUSR2` handed a connection to the VPS. The service signalled the host after 3.8 seconds.
- A task stayed on the laptop because the VPS had no ready task CLI.
- `docker compose stop` handed the connection back to the active laptop at epoch 3. It finished in 8.6 seconds.

The desktop host compiles and links with the power hook.

`tests/test_sync.py` also tests worktree handoff and takeover with real Git repositories. It uses a bare origin and one clone for each instance:

- **Worktree moves.** A coding task moves to the VPS with its worktree. The new private clone comes from the checkout of the VPS, on the task branch with its commit. The modified, untracked and deleted files arrive as uncommitted changes. The worktree and the index of the sender do not change, and the app deletes the bundle record.
- **No checkout.** A receiver without a checkout clones the origin into its data directory and imports the worktree. If the clone fails, it declines. The owner continues at once and does not offer that task to that instance again for one hour.
- **No repository yet.** A coding task without a repository stays.
- **GitHub login for Git.** The Mac copies the GitHub CLI token of a connected account into the synced store. It does not copy the same token again. Peers list it for sync and select the login of the account of the repository. They give it to Git only for `https://github.com/`, in the environment and not in the arguments.
- **Project folders across instances.** A project on the laptop records its origin. The VPS uses its own checkout of that origin, or clones it when it prepares a task. It never reports the folder of the laptop as inaccessible. An ignored project stays ignored on the VPS.

For automatic takeover, the tests show these results:

- Nothing occurs after 5 minutes of silence.
- After 15 minutes, the VPS writes epoch 3 over epoch 1, without a step by the user.
- A `sending` task becomes `uncertain`, and a `working` task goes back to the queue. These two tasks have no worktree.
- A task that waits for approval keeps its draft, but rules do not send it automatically.
- A task with local evidence stays with the silent instance.
- When the old owner connects again, the VPS refuses its old change and keeps it on the task as a discarded attempt. The old owner stops.
- If the user removes an instance, takeover occurs at once.
- A laptop does not take over while a server with a better rank is live. If there is no such server, the laptop takes over.
- A task with a worktree starts again from the checkout of the new owner, with no worktree.

For the **always-on preference**, a Mac instance hands a mail connection and the orchestrator to a Linux peer without a click.

The suite passes on macOS, and on Debian with Git 2.39.

Nobody tested these yet:

- a real Mac sleep through the desktop app. The host code compiles, but it did not go through a real sleep.
- the battery check on a laptop that uses battery power

## Acceptance criteria

`tests/test_sync.py` covers the criteria for phases 2 and 3, unless an item gives a different file. A tester must do the items with the mark *(manual)*.

Phase 1:

1. On a new Linux VM, the install command starts a headless instance under systemd. The loopback dashboard opens through `ssh -L` with the session secret. *(manual)*
2. After a restart of the VM, the tasks and the connections still exist. *(manual)*
3. The credentials on disk are encrypted (`tests/test_vault.py`). They never appear in logs. *(manual for the logs)*

Phase 2, pairing and sync:

4. Pairing with a valid code succeeds and shows matching fingerprints on both instances. An expired, reused or wrong code fails (`PairingTests`).
5. A task from the laptop appears on the VPS in less than 30 seconds, and a task from the VPS appears on the laptop. `PairingTests` covers the two directions, but not the time.
6. After a handoff, a connection from the laptop polls from the VPS. The user does not sign in again there (`EngineTests`).
7. The captured sync traffic contains no plaintext credential (`LogTests`).
8. The user edits one title on two instances that have no contact. After they connect, both instances show the later edit (`LogTests`).
9. The removal of an instance rotates the workspace key (`LogTests`). It also asks the user to reconnect each connection. *(manual for the reconnect mark)*

Phase 2, ownership:

10. A fault harness runs two and three instances with random disconnections, pauses, crashes and restarts, also during handoffs (`FaultTests`). Without a takeover, these conditions are true:
    - Two instances never act on the same item.
    - The app dispatches each fixture write a maximum of one time.
    - No item is without an owner at the end.
11. With the VPS stopped, the laptop continues to run and send for its own tasks. *(manual)*
12. A crash between the send intent and the receipt causes a reconciliation and not a blind send (`FaultTests`).
13. Peers refuse a change that carries an old epoch (`OwnershipTests`).

Phase 3:

14. If the slots of the laptop are full, the laptop hands a new task to the VPS (`CapacityTests`).
15. If the VPS has the preference *Overflow only* and the laptop has free slots, the task runs on the laptop (`CapacityTests`).
16. The app does not automatically move a task with a desktop-only source to the VPS (`CapacityTests`).
17. Before the laptop sleeps, it hands its tasks and connections to the VPS (`CapacityTests`). A real sleep of a Mac is *(manual)*.
18. A coding task that moves keeps its worktree edits (`WorktreeHandoffTests`).
19. After an automatic takeover, the old instance stops when it connects again (`TakeoverTests`).
20. After an automatic takeover, a task with an open send is `uncertain`, with or without a worktree. The app sends nothing again before a reconciliation (`TakeoverTests`, `WorktreeHandoffTests`).

## Not implemented

- **Signed records.** Handoff and ownership records must have a signature from the key of the instance that wrote them. A peer then cannot forge the handoff of another instance. Today, paired instances fully trust each other.
- **Token refresh by the owner.** Only the owner must refresh a rotating refresh token. An instance that has an expired token must ask the owner to refresh it.
- **Reconciliation by the app.** After a crash or a takeover, the app must read the provider through the connector to find if a send arrived.
- **Two answers to one question.** The earlier answer by the clock must apply. The card must show the later answer as “also answered on VPS: …”, so that the user can reply again.
- **Merge question for Markdown.** If the user edits skills, style or the memory of Hermes on two instances without contact, the app must keep both versions. The card must show a merge question. The earlier version stays active until the user answers.
- **Sync of the Hermes memory files.** These files stay in the data directory of their instance.
- **Data directory from a backup.** The instance must find that its log is behind its own earlier position at the peers. It must then get a new instance ID, give up each item that it owned at an older epoch, and sync again.
- **Clock difference.** The Instances view must show a clock difference of more than 30 seconds.
- **Different protocol versions.** Two instances must sync if both support the lower version. If not, the Instances view must ask the user to update one of them.
- **Install command in the pairing dialog.** **Add instance** must also show the command that installs and starts the other instance.
- **Desktop access to the VPS dashboard.** The desktop app must open the dashboard of the VPS through the paired channel, without an SSH tunnel.
- **Passphrase.** If the OS credential service is not available, the headless instance must accept a passphrase at start as the source of the key.
- **Revocation at the provider.** **Reconnect to revoke old login** must sign in again and revoke the earlier grant where the provider permits it.
- **Agent readiness in the Instances view.** Each peer row must show which of Claude Code, Codex and Hermes are ready.
- **Empty battery.** An instance must hand over its items before its battery is empty. Today, only sleep, quit and stop start a handoff.
- **Command palette.** The command palette must have **Run on…**.
- **Cleanup after a move.** The sender must remove its copy of a worktree that moved. Today, it keeps the copy.

## Future work: organisation gateway

A gateway can hold OAuth app registrations for many users. It gives a simpler sign-in, but it puts a third party in the trust path. If we build it, it must be an optional component. It must only broker the sign-in and return the tokens to the instances of the user. It must never hold the tokens itself. This specification gives no more details.

## Open questions

- Is Docker acceptable as the primary VPS install? The alternative is a single binary with a systemd unit as the first target.
- Is the CPU count minus one the correct default for the slots on a VPS? It assumes approximately 2 GB of memory for each agent. Confirm it with a measurement when phase 1 operates.
- Is 15 minutes of silence the correct delay for takeover? With a shorter delay, work continues sooner. But a takeover from an owner that still operates without contact becomes more likely. The user selected automatic takeover and not a question.
