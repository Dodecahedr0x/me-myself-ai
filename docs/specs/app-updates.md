# Updating the app from GitHub releases

**Status** — Implemented in the macOS app and the release workflow. Covers [US-38](../user-stories.md). Builds on the [desktop runtime](desktop-runtime.md).

## Intent

A user installs MeMyselfAI once, into Applications, and it stays current without reinstalling it or opening anything by hand. New versions are published as GitHub releases of this repository. The installed app finds them, installs them and restarts itself. Agent work interrupted by the restart is queued again, as on any quit.

## Publishing a release

Pushing a tag named `v<major>.<minor>[.<patch>]` runs `.github/workflows/release.yml`. It builds the app on an Apple silicon and an Intel macOS runner with `MEMYSELFAI_VERSION` set to the tag without its `v`. The build script stamps that version into `CFBundleShortVersionString` and `CFBundleVersion`. Each build is zipped with `ditto` as `MeMyselfAI-macos-arm64.zip` or `MeMyselfAI-macos-x86_64.zip`, next to a `.sha256` file. One job then creates the GitHub release for the tag with all four files. When the repository secret `OAUTH_CLIENTS_JSON` is set, the build writes it to `oauth-clients.json` first, so the release is a preconfigured build. Without the secret the release has no bundled sign-in clients.

A build without `MEMYSELFAI_VERSION` keeps the version in `desktop/Info.plist`.

## Which copies update

Only a copy installed in `/Applications` or `~/Applications` updates itself. A build left in `build/`, a task worktree or a translocated download never updates. A developer's or agent's build therefore always runs the code it was built from. A copy whose folder the user cannot write to does not update either. It shows the new version in its menu instead.

## Checking

An installed copy checks 30 seconds after launch, then every six hours, and when the user chooses **Check for Updates…** in the app menu or the menu bar menu. It reads `https://api.github.com/repos/Dodecahedr0x/me-myself-ai/releases/latest` over HTTPS without credentials. That endpoint skips drafts and prereleases. The tag's version is compared with the running version number by number, so `0.10` is newer than `0.9`. An update needs a newer version and an asset named for this Mac's architecture.

**About MeMyselfAI** in the app menu shows the running version. The menu bar menu also shows a line under the service state: the running version and *up to date*, *checking*, *downloading*, *installing* or the reason the last attempt failed. A failed automatic check is retried at the next interval. A failure never stops the services.

Choosing **Check for Updates…** also shows a toast, because the menu line is out of sight once the menu closes. The toast is a small floating panel at the top centre of the dashboard window, or at the top right of the screen when the window is hidden or minimised. It never takes focus. It shows a spinner and *checking for updates…* at once, then follows the same line through *downloading* and *installing*. When the check ends it shows the outcome, *up to date*, the failure or *updates only from Applications*, and fades out after four seconds. VoiceOver announces each line. Choosing the item while a check is already running shows that check's progress rather than starting another one. Automatic checks show no toast.

## Verifying

The app downloads the zip into a temporary folder on the same volume as the installed app. It needs the asset's SHA-256 from the release API's `digest` field, or else the release's `.sha256` file for that asset. It refuses the download when neither is present or the hash differs. It expands the zip with `ditto` and accepts it only when it holds exactly one `MeMyselfAI.app`, `codesign --verify --deep --strict` passes, it meets the installed copy's designated requirement (see [Signing](#signing)), the bundle identifier is `local.memyselfai.desktop` and its version equals the release's.

## Signing

macOS remembers a permission the user grants, such as access to Documents, against the app's designated requirement. An ad-hoc signature's requirement is the hash of that one build, so while releases up to 0.5.1 were ad-hoc signed, every update looked like a new app and asked for its permissions again.

Releases are therefore signed with one long-lived self-signed certificate, *MeMyselfAI Release Signing*. The requirement of every release is then `identifier "local.memyselfai.desktop" and certificate leaf = H"<certificate hash>"`, which a later release meets, so granted permissions stay granted. `scripts/make-signing-cert.sh` makes the certificate once. Its PKCS#12 bundle, base64-encoded, is the repository secret `MACOS_SIGNING_CERT_P12`, and its password is `MACOS_SIGNING_CERT_PASSWORD`. The release workflow imports it into a temporary keychain and passes it to the build as `MEMYSELFAI_SIGNING_IDENTITY`. Without both secrets the release fails rather than publish an ad-hoc build. A build without `MEMYSELFAI_SIGNING_IDENTITY`, such as a local or task build, stays ad-hoc signed.

An installed copy signed with the certificate accepts only an update that meets its own designated requirement. An update signed by another certificate, or ad-hoc, is refused and the menu says it isn't signed by the same certificate. An ad-hoc copy's requirement is its own build hash, so it accepts any intact build once. That first move from an ad-hoc to a signed copy asks for permissions one last time.

The certificate is not from Apple, so it does not satisfy Gatekeeper for a first download; installing from a browser download still needs the user to open the app once from Finder. Its signature proves a release came from whoever holds the certificate's key, not who they are. Trust still rests on HTTPS to GitHub, the hash GitHub reports for the asset and the secrecy of the key. Anyone who can publish releases and read the repository's secrets can ship code to installed copies. Replacing the certificate makes every installed copy refuse updates until the user reinstalls it by hand, so the key is kept, not rotated.

The Keychain items the service stores are read by the system Python the app runs, not the app binary, so their access is unaffected by updates.

## Installing and restarting

With a verified bundle, the app replaces itself in place with `FileManager.replaceItemAt`, which keeps the old copy until the new one is in place. It then quits through the normal quit path. The quit is started from the main run loop, not from inside the update task: a quit that waits for the service runs a nested event loop, and the service's exit is delivered on the main queue, which cannot run while a main-queue job is still executing. Version 0.2.0 and 0.2.1 called it from inside the task and hung in *Stopping services…* with the new bundle already in place. Services stop their agents, and those tasks are queued again on the next start, as the [desktop runtime](desktop-runtime.md) describes. A small helper waits for the old process to exit and opens the new app with `open -n` and the same arguments, so another running copy with the same bundle identifier is not activated in its place, so a `--data` workspace is kept. At launch the service copies the new build into `app-runtime/` because its signature seal changed.

If replacing fails, the old app keeps running and the menu shows why. Nothing in the workspace data changes during an update.

## Acceptance criteria

1. A `v0.2.0` tag produces a release with arm64 and x86_64 zips and their `.sha256` files, and the bundles inside report version `0.2.0`.
2. A copy of version `0.1.0` in `~/Applications`, pointed at a feed whose latest release is `0.2.0`, downloads it, replaces itself and is running `0.2.0` from the same path, with the same `--data` folder, without user action.
3. A download whose hash differs from the published digest is refused. The installed copy is unchanged and the menu shows the failure.
4. A build run from `build/` never checks or installs.
5. After installing, the old process exits within the 30-second stop limit and the new one starts from the same path, with no user action, even while another copy of the app is running elsewhere.
6. **About MeMyselfAI** shows the running version.
7. A latest release that is equal or older, or that has no asset for this architecture, leaves the app as it is and the menu shows *up to date*.
8. Choosing **Check for Updates…** shows a toast with a spinner and *checking for updates…* within a moment, without taking focus from the window. It then shows the outcome and fades out about four seconds later. A build run from `build/` shows *updates only from Applications* the same way. The 30-second and six-hourly checks show no toast.
9. Two release builds signed with the certificate report the same designated requirement, and a permission granted to the first, such as Documents access, is not asked for again after updating to the second.
10. A certificate-signed copy refuses an update that is ad-hoc signed or signed by another certificate. The installed copy is unchanged and the menu shows why.
11. An ad-hoc copy, such as 0.5.1, accepts the first signed release.
12. A release tag pushed without the signing secrets fails its workflow and publishes nothing.

For testing, the environment variable `MEMYSELFAI_UPDATE_FEED` replaces the releases URL. The app accepts only `https` feeds, or `http` on `127.0.0.1`.

## Open questions

- The restart interrupts running agents. A later version could wait until no agent is running, or until the Mac is idle.
- There is no switch to turn automatic installs off.
