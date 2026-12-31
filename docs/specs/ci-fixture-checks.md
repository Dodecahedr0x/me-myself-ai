# Fixture checks on pull requests

**Status** — Implemented in `.github/workflows/tests.yml`. Extends [US-19](../user-stories.md) and the [self-improvement workflow](self-improvement.md). The [release workflow](app-updates.md#publishing-a-release) is separate.

## Purpose

Each pull request shows a test result next to its code review. This includes a pull request that the app prepares for its own repository. The maintainer sees from the pull request alone if the fixture suites pass on the head revision. It is not necessary to check it out.

```mermaid
flowchart LR
    PR["Pull request opened, reopened or updated"] --> Workflow["Workflow: Tests"]
    Push["Push to main"] --> Workflow
    Workflow --> Mac["Fixture suites (macOS)"]
    Workflow --> Linux["Python fixtures (Linux service)"]
    Mac --> Result["Two results on the head commit"]
    Linux --> Result
    Result --> Decision["The maintainer decides about the merge"]
```

## What runs, and when

The workflow `Tests` runs on each `pull_request` event: opened, reopened and head updated. It also runs on each push to `main`. A newer head on the same pull request cancels the older run. Thus each head commit has its own result.

| Check | Runner | Commands |
| --- | --- | --- |
| Fixture suites (macOS) | `macos-15`, Python 3.13, Node.js 22 | `python3 -m unittest discover -s tests -v`, then `node --test tests/test_google_identity.cjs` |
| Python fixtures (Linux service) | `ubuntu-24.04`, the `python3` of Ubuntu with `python3-cryptography` and `bubblewrap` | `python3 -m unittest discover -s tests -v` |

### The two checks

The issue that started this work asked for the macOS check. macOS is the platform of the app. This check runs the tests that need macOS: the macOS command sandbox and the runtime of the bundled Google Workspace connector.

The Linux check runs the suite in the same conditions as the headless VPS service. The vault tests need `cryptography`, and one sandbox test needs bubblewrap. These tests run in the Linux check and are not skipped there.

If a test cannot run on a runner, its `skipUnless` or `skipIf` skips it with a reason. Do not delete such a test.

Bubblewrap needs unprivileged user namespaces, and Ubuntu 24.04 blocks them through AppArmor. The Linux check removes that restriction on its runner with `kernel.apparmor_restrict_unprivileged_userns=0`. The runner then agrees with Debian, which the VPS image uses.

### What a failure does

If a command exits with a code that is not zero, its check fails. A failed check does not automatically block a merge. The repository has no branch protection rule, and the maintainer decides about the merge, as with reviews.

The check does not build the app. `./scripts/build-app.sh` stays a local step for each change ([AGENTS.md](../../AGENTS.md)). It runs in CI only for release tags.

## Bugs the first runs found

- **Duplicate certificate extension.** The macOS runner has OpenSSL 1.1 as the `openssl` on its `PATH`.
  - The default configuration of OpenSSL 1.1 also adds `basicConstraints`. Thus an instance identity from that version contained the extension two times.
  - OpenSSL 3 then refuses the certificate as a trust anchor, and each paired instance reports that it cannot connect to the other.
  - `sync.make_identity` now gives its own minimal configuration. OpenSSL 1.1, OpenSSL 3 and LibreSSL then all make the same extensions.
- **Missed GitHub login.** The setup guide sometimes did not find the signed-in GitHub CLI login in the first two minutes after the start of the machine. The cause was a cache that started at monotonic time 0. The cache now starts empty.

## Permission boundary

- The workflow uses no secrets. Its token has `contents: read` only, and the checkout keeps no credentials (`persist-credentials: false`).
- No step signs in to a connector, Keychain or an AI CLI.
- The tests use temporary workspaces, fixture accounts such as `work@example.test`, and simulated deliveries.
- The test of the connector runtime replaces the browser launcher of the operating system. It cancels the consent before any request to Google.
- Pull requests from forks get the same read-only token.

## Local equivalent

```sh
python3 -m unittest discover -s tests -v
node --test tests/test_google_identity.cjs
```

On a Mac without `cryptography`, the four vault tests are skipped. The bubblewrap test is always skipped on a Mac. All these tests run in the Linux check.

## Acceptance criteria

The run of the workflow on a pull request shows these results. No test file covers the workflow itself.

1. When a person or the app opens or updates a pull request, the two checks run. Each check reports its result on the head commit.
2. A push to `main` runs the two checks.
3. A fixture that fails on purpose fails its check. A later revision that passes gets its own successful result on the same pull request.
4. The run log shows no secrets, no connector sign-in and no AI sign-in.

## Open questions

- Must branch protection make the checks mandatory? At this time they only give information.
