# Updating the app from GitHub releases

**Status** — Implemented in the macOS app and the release workflow. Covers [US-38](../user-stories.md). This specification uses the [desktop runtime](desktop-runtime.md).

## Purpose

A user installs MeMyselfAI one time, into Applications. The app then stays current, and the user does not install it again or open a file by hand.

The new versions are GitHub releases of this repository. The installed app finds them, installs them and starts again. The restart stops agent work, and the app puts that work in the queue again, as it does each time the user quits.

```mermaid
flowchart TD
    Release["The maintainer runs scripts/release.sh"] --> Tag["Push a version tag with the evaluation results"]
    Tag --> Build["The release workflow builds and signs two apps"]
    Build --> Release["GitHub release with zips and hashes"]
    Release --> Check["An installed copy reads the latest release"]
    Check --> Newer{"Newer version, with an asset for this Mac?"}
    Newer -->|No| Current["The menu shows: up to date"]
    Newer -->|Yes| Write{"Can the user write to the folder?"}
    Write -->|No| Show["The menu shows the new version only"]
    Write -->|Yes| Download["Download the zip"]
    Download --> Valid{"Are the hash, the signature and the version correct?"}
    Valid -->|No| Fail["The copy stays unchanged and the menu shows why"]
    Valid -->|Yes| Replace["Replace the app, quit and open the new app"]
    Fail -->|Next interval| Check
```

## Publishing a release

A push of a tag with the name `v<major>.<minor>[.<patch>]` starts `.github/workflows/release.yml`. The maintainer makes the tag with `scripts/release.sh v<version>`, which first runs the [evaluations](evaluations.md#on-releases) with Claude and Codex. The workflow refuses a tag without their results.

1. The workflow builds the app on an Apple silicon macOS runner and on an Intel macOS runner. `MEMYSELFAI_VERSION` contains the tag without its `v`.
2. The build script writes that version into `CFBundleShortVersionString` and `CFBundleVersion`.
3. The workflow uses `ditto` to put each build into a zip file, `MeMyselfAI-macos-arm64.zip` or `MeMyselfAI-macos-x86_64.zip`. It makes a `.sha256` file for each zip.
4. After the builds are successful, one job makes the GitHub release for the tag, with all four files.

If the repository secret `OAUTH_CLIENTS_JSON` contains a value, the workflow writes it to `oauth-clients.json` before the build. Thus the release is a preconfigured build. Without the secret, the release has no bundled sign-in clients.

A build without `MEMYSELFAI_VERSION` keeps the version in `desktop/Info.plist`.

## Which copies update

Only a copy in `/Applications` or `~/Applications` updates itself. A build in `build/`, a build in a task worktree and a translocated download never update. Thus a build of a developer or an agent always runs the code that it came from.

If the user cannot write to the folder of a copy, that copy does not update. It shows the new version in its menu as an alternative.

## Checking

An installed copy looks for an update at these times:

- 30 seconds after launch.
- Every six hours after that.
- When the user selects **Check for Updates…** in the app menu or in the menu bar menu.
- When the user selects **Check for updates** in Settings → General.

The copy reads `https://api.github.com/repos/Dodecahedr0x/me-myself-ai/releases/latest` over HTTPS without credentials. That endpoint does not include drafts and prereleases.

The app compares the version of the tag with its own version, number by number. Thus `0.10` is newer than `0.9`. An update must have a newer version and an asset with the name for the architecture of this Mac.

### Where the version shows

The sidebar of the dashboard shows the version of the app below the name. The app gives the version to the service in `MEMYSELFAI_APP_VERSION`, and the service reports it as `app_version`. A service that starts without the app has no version, for example on the Linux server. The sidebar then shows only the name.

**About MeMyselfAI** in the app menu also shows the version. The menu bar menu shows a line below the service state. The line contains one of these texts:

- The version, with “up to date”, “checking for updates…” or “updates only from Applications”.
- The version that the app downloads or installs at that moment.
- The reason that the last update failed.

After a failed automatic check, the app tries again at the next interval. A failure never stops the services.

### The row in Settings

In the Mac app, **Settings → General** has an **App updates** row. It shows the same line as the menu bar menu, and it has **Check for updates**. The row changes when the updater changes, without a reload.

The page asks the app through the WebKit message handler `appUpdate`. The message `status` returns the line. The message `check` starts a check and returns the line. The app answers only the main frame of its own dashboard. In a browser there is no handler, and the row is not there.

### The toast

**Check for Updates…** also shows a toast, because the user cannot see the menu line after the menu closes. The toast is a small floating panel. It is at the top centre of the dashboard window. If the window is hidden or minimised, the toast is at the top right of the screen. It never takes the focus.

- The toast immediately shows a spinner and “checking for updates…”. It then shows the same text as the menu line during the download and the installation.
- When the check ends, the toast shows the result: “up to date”, the failure, or “updates only from Applications”. It fades out after four seconds.
- VoiceOver announces each line.
- If a check is already in progress, the toast shows the progress of that check. The app does not start a second one.
- Automatic checks show no toast.

## Verifying

The app downloads the zip into a temporary folder on the same volume as the installed app.

The app must have the SHA-256 of the asset. It reads the hash from the `digest` field of the release API. If that field is empty, it reads the `.sha256` file of the release for that asset. The app refuses the download if there is no hash or if the hash is different.

The app expands the zip with `ditto`. It accepts the content only if all these conditions are true:

1. The zip contains exactly one `MeMyselfAI.app`.
2. `codesign --verify --deep --strict` passes.
3. The new app agrees with the designated requirement of the installed copy. See [Signing](#signing).
4. The bundle identifier is `local.memyselfai.desktop`.
5. The version is the same as the version of the release.

## Signing

macOS keeps each permission that the user gives, for example access to Documents. It connects the permission to the designated requirement of the app. For an ad-hoc signature, that requirement is the hash of that one build. The releases up to 0.5.1 had ad-hoc signatures. Thus each update looked like a new app and asked for its permissions again.

### The certificate

One self-signed certificate with a long life, “MeMyselfAI Release Signing”, signs the releases for this reason. The requirement of each release is then `identifier "local.memyselfai.desktop" and certificate leaf = H"<certificate hash>"`. A later release agrees with it, and macOS keeps the permissions.

- `scripts/make-signing-cert.sh` makes the certificate one time.
- The repository secret `MACOS_SIGNING_CERT_P12` contains its PKCS#12 bundle in base64. The secret `MACOS_SIGNING_CERT_PASSWORD` contains the password.
- The release workflow imports the certificate into a temporary keychain. It gives the certificate to the build as `MEMYSELFAI_SIGNING_IDENTITY`.
- If one of the two secrets is missing, the release fails. The workflow never publishes an ad-hoc build.
- A build without `MEMYSELFAI_SIGNING_IDENTITY`, for example a local build or a task build, keeps an ad-hoc signature.

### Which updates a copy accepts

| Installed copy | Update signed with the same certificate | Update with a different certificate or an ad-hoc signature |
| --- | --- | --- |
| Signed with the certificate | The copy accepts it. | The copy refuses it. The menu tells the user that the same certificate did not sign the new app. |
| Ad-hoc signature | The copy accepts it. | The copy accepts it if the build is intact. |

The requirement of an ad-hoc copy is the hash of its own build, and no other build agrees with it. Thus an ad-hoc copy accepts any intact build one time. The first change from an ad-hoc copy to a signed copy asks for the permissions one last time.

### What the certificate does not prove

The certificate is not from Apple. Thus Gatekeeper does not accept it for a first download. After a download with a browser, the user must open the app one time from Finder.

The signature proves that a release came from a person who holds the key of the certificate. It does not prove who that person is. Trust continues to depend on three things: HTTPS to GitHub, the hash that GitHub reports for the asset, and the secrecy of the key. A person who can publish releases and read the secrets of the repository can send code to installed copies.

If a new certificate replaces this one, each installed copy refuses updates until the user installs the app again by hand. Thus the project keeps the key and does not rotate it.

The system Python that the app runs reads the Keychain items of the service. The app binary does not read them. Thus an update does not change the access to them.

## Installing and restarting

```mermaid
sequenceDiagram
    participant Old as Old app
    participant Helper
    participant Services
    participant New as New app
    Old->>Old: Replace the bundle in place
    Old->>Helper: Start the helper with the path and the arguments
    Old->>Services: Quit, and stop the agents
    Services-->>Old: Stopped, in 30 seconds or less
    Old-->>Helper: The old process exits
    Helper->>New: open -n with the same arguments
    New->>Services: Copy the build into app-runtime and start
    Services->>Services: Put the stopped tasks in the queue again
```

1. After all the checks pass, the app replaces itself in place with `FileManager.replaceItemAt`. This function keeps the old copy until the new one is in place.
2. The app starts a small helper, which waits for the old process to exit.
3. The app quits through the usual quit path. The services stop their agents.
4. The helper opens the new app with `open -n` and the same arguments. Thus macOS does not activate a different copy with the same bundle identifier, and the app keeps a `--data` workspace.
5. At launch, the service copies the new build into `app-runtime/`, because its signature seal changed. The app puts the stopped tasks in the queue again, as the [desktop runtime](desktop-runtime.md) describes.

If the replacement fails, the old app continues to operate and the menu shows why. An update changes nothing in the workspace data.

### Why the quit starts from the main run loop

The app starts the quit from the main run loop, not from the update task. A quit that waits for the service runs a nested event loop. The main queue delivers the exit of the service, and that queue cannot run while one of its jobs is still in progress.

Versions 0.2.0 and 0.2.1 started the quit from the update task. They stopped at “Stopping services…” with the new bundle already in place.

## Acceptance criteria

No file in `tests/` covers the updater itself, because it is Swift code. The release workflow examines the signature, the version and the architecture of each build. To test the other criteria, use installed copies and a local feed.

For tests, the environment variable `MEMYSELFAI_UPDATE_FEED` replaces the URL of the releases. The app accepts only `https` feeds, or `http` on `127.0.0.1`.

1. A `v0.2.0` tag makes a release with arm64 and x86_64 zips and their `.sha256` files. The bundles in the zips report version `0.2.0`.
2. A copy of version `0.1.0` is in `~/Applications`, and the latest release of its feed is `0.2.0`. The copy downloads the release and replaces itself without user action. Then `0.2.0` operates from the same path with the same `--data` folder.
3. The app refuses a download if its hash is different from the published digest. The installed copy stays unchanged and the menu shows the failure.
4. A build that operates from `build/` never looks for an update and never installs one.
5. After the installation, the old process exits in the 30-second stop limit. The new process starts from the same path without user action. This is also true while a different copy of the app operates from a different location.
6. The sidebar and **About MeMyselfAI** show the same version of the app. Without `MEMYSELFAI_APP_VERSION`, the sidebar shows no version. (`tests/test_app_version.py`)
7. The app stays as it is if the latest release is equal or older, or has no asset for this architecture. The menu shows “up to date”.
8. **Check for Updates…** shows a toast with a spinner and “checking for updates…” almost immediately. The toast does not take the focus from the window. It then shows the result and fades out approximately four seconds later.
9. A build from `build/` shows “updates only from Applications” in a toast in the same way. The check after 30 seconds and the checks every six hours show no toast.
10. Two release builds with the certificate report the same designated requirement. The user gives a permission to the first build, such as Documents access. After the update, the second build does not ask for it again.
11. A copy signed with the certificate refuses an update that has an ad-hoc signature or a different certificate. The installed copy stays unchanged and the menu shows why.
12. An ad-hoc copy, such as 0.5.1, accepts the first signed release.
13. If a release tag is pushed without the signing secrets, its workflow fails and publishes nothing.

14. In the Mac app, **Settings → General** shows the **App updates** row. **Check for updates** moves the row to “checking for updates…” and then to the result. A build from `build/` shows “updates only from Applications”. In a browser, the row is not there.

## Open questions

- The restart stops agents that are in operation. A later version can wait until no agent operates, or until the Mac is idle.
- There is no switch that sets automatic installation to off.
