#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
root=$(pwd)
bundle="$root/build/MeMyselfAI.app"
contents="$bundle/Contents"
resources="$contents/Resources"
mkdir -p "$contents/MacOS" "$resources/ui" "$root/build/ModuleCache"
cp desktop/Info.plist "$contents/Info.plist"
# Releases stamp their tag's version, which the in-app updater compares. See docs/specs/app-updates.md.
if [ -n "${MEMYSELFAI_VERSION:-}" ]; then
    plutil -replace CFBundleShortVersionString -string "$MEMYSELFAI_VERSION" "$contents/Info.plist"
    plutil -replace CFBundleVersion -string "$MEMYSELFAI_VERSION" "$contents/Info.plist"
fi
cp desktop/MeMyselfAI.icns "$resources/"
rm -rf "$resources"/*.py "$resources/engine" "$resources/worker" "$resources/prompts" "$resources/skills"
cp desktop/launch_service.py ./*.py "$resources/"
for package in engine worker; do
    mkdir -p "$resources/$package"
    cp "$package"/*.py "$resources/$package/"
done
# The server setup over SSH streams these to the VPS and runs its installer. See docs/specs/guided-setup.md.
mkdir -p "$resources/deploy"
cp deploy/install-vps.sh deploy/container-start.sh "$resources/deploy/"
mkdir -p "$resources/prompts"
cp prompts/*.py prompts/*.md "$resources/prompts/"
mkdir -p "$resources/tests"
cp tests/test_bug_integration.py tests/test_http.py "$resources/tests/"
mkdir -p "$resources/vendor/google-workspace"
cp vendor/google-workspace/darwin-v0.0.8.tar.gz vendor/google-workspace/LICENSE vendor/google-workspace/account-email.cjs "$resources/vendor/google-workspace/"
sh scripts/bundle-google-runtime.sh "$root/build/runtime-cache" "$contents"
cp -R ui/. "$resources/ui/"
python3 - "$resources/oauth-clients.json" <<'PY'
import json
import sys
from pathlib import Path
from signin import CLIENTS_FILE, registration

target = Path(sys.argv[1])
if CLIENTS_FILE.exists():
    supplied = json.loads(CLIENTS_FILE.read_text())
    if not isinstance(supplied, dict) or set(supplied) - {"email", "slack"}:
        raise SystemExit("oauth-clients.json must contain email or slack desktop app registrations.")
    clients = {kind: registration(kind, fields) for kind, fields in supplied.items()}
    target.write_text(json.dumps(clients))
else:
    target.unlink(missing_ok=True)
PY
xcrun swiftc -target "$(uname -m)-apple-macosx12.0" -swift-version 5 -O -module-cache-path "$root/build/ModuleCache" \
    -framework AppKit -framework IOKit -framework UserNotifications -framework WebKit desktop/main.swift desktop/Updater.swift desktop/Toast.swift -o "$contents/MacOS/MeMyselfAI"
test -x "$contents/MacOS/MeMyselfAI"
plutil -lint "$contents/Info.plist" >/dev/null
# Releases sign with one long-lived certificate so macOS keeps granted permissions across updates.
# Local builds without it are ad-hoc signed. See docs/specs/app-updates.md#signing.
codesign --force --sign "${MEMYSELFAI_SIGNING_IDENTITY:--}" "$bundle"
codesign --verify "$bundle"
printf '%s\n' "$bundle"
