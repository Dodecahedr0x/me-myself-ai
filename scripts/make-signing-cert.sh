#!/bin/sh
# Makes the long-lived self-signed certificate that release builds are signed with.
# macOS keeps a granted permission, such as Documents access, only while the app's designated
# requirement still matches; signing every release with this one certificate keeps it matching.
# See docs/specs/app-updates.md#signing.
#
# Usage: scripts/make-signing-cert.sh <output-dir>
# Writes signing.p12, signing.p12.base64 and signing.password. Store the base64 file as the
# repository secret MACOS_SIGNING_CERT_P12 and the password as MACOS_SIGNING_CERT_PASSWORD.
# Keep the folder somewhere safe: a new certificate makes every installed copy ask for its
# permissions once more.
set -eu
out=${1:?usage: make-signing-cert.sh <output-dir>}
mkdir -p "$out"
chmod 700 "$out"
umask 077
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
openssl req -x509 -newkey rsa:3072 -sha256 -days 7300 -nodes \
    -keyout "$work/key.pem" -out "$work/cert.pem" -subj "/CN=MeMyselfAI Release Signing" \
    -addext "basicConstraints=critical,CA:false" \
    -addext "keyUsage=critical,digitalSignature" \
    -addext "extendedKeyUsage=critical,codeSigning" 2>/dev/null
openssl rand -base64 24 | tr -d '\n' > "$out/signing.password"
# -legacy keeps the bundle readable by macOS `security import`.
legacy=
if openssl pkcs12 -help 2>&1 | grep -q -- -legacy; then legacy=-legacy; fi
openssl pkcs12 -export $legacy -inkey "$work/key.pem" -in "$work/cert.pem" -name "MeMyselfAI Release Signing" \
    -passout "file:$out/signing.password" -out "$out/signing.p12"
base64 < "$out/signing.p12" | tr -d '\n' > "$out/signing.p12.base64"
openssl x509 -in "$work/cert.pem" -noout -subject -enddate
printf '%s\n' "$out"
