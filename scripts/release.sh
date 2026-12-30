#!/bin/sh
# Evaluate the newest commit of main with the local Claude and Codex subscriptions, then push its version tag.
# GitHub builds and publishes the tag. See docs/specs/evaluations.md#on-releases.
set -eu
cd "$(dirname "$0")/.."

stop() {
    echo "$1" >&2
    exit 1
}

version=${1:-}
printf '%s\n' "$version" | grep -Eqx 'v[0-9]+\.[0-9]+(\.[0-9]+)?' || stop "Usage: scripts/release.sh v<major>.<minor>[.<patch>]"
test -z "$(git status --porcelain)" || stop "The checkout is not clean. Commit or remove the changes."
git fetch -q --tags origin main
test "$(git rev-parse HEAD)" = "$(git rev-parse FETCH_HEAD)" || stop "Check out the newest commit of origin/main."
if git rev-parse -q --verify "refs/tags/$version" >/dev/null; then stop "The tag $version exists."; fi

log=$(mktemp -d)
trap 'rm -rf "$log"' EXIT
{ python3 -m evals || touch "$log/failed"; } | tee "$log/output"
test ! -e "$log/failed" || stop "The evaluations failed. No tag was made."
for agent in claude codex; do
    grep -Eq "^Evaluated with $agent: [1-9][0-9]* passed$" "$log/output" || stop "There is no result for $agent. No tag was made."
done

{ echo "MeMyselfAI ${version#v}"; echo; grep '^Evaluated with ' "$log/output"; } > "$log/message"
git tag -a "$version" -F "$log/message"
git push -q origin "refs/tags/$version"
echo "Pushed $version. GitHub builds and publishes it."
