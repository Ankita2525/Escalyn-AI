#!/bin/sh
# Build the release ZIP from committed files only, then prove it survives a clean extraction:
# executable bits intact, no .env or credential files. Outside a git checkout, see below.
set -eu
cd "$(dirname "$0")/.."
OUT=${1:-/tmp/escalyn-ai.zip}
case "$OUT" in /*) ;; *) OUT="$PWD/$OUT" ;; esac

# Workspaces that are not git checkouts (e.g. unpacked from a ZIP) use the source-manifest
# packager: same exclusions and checks, plus a SHA-256 manifest and a reproducible archive.
if [ "${PACKAGE_MODE:-auto}" = "manifest" ] || ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  exec python3 -I scripts/package_manifest.py "$OUT"
fi

if [ -n "$(git status --porcelain)" ]; then
  echo "Commit first: the ZIP contains only committed files." >&2
  exit 1
fi
rm -f "$OUT"
git archive --format=zip --prefix=escalyn-ai/ -o "$OUT" HEAD

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
unzip -q "$OUT" -d "$TMP"
status=0
for path in $(git ls-files -s | awk '$1 == "100755" { print $4 }'); do
  [ -x "$TMP/escalyn-ai/$path" ] || { echo "not executable after extraction: $path" >&2; status=1; }
done
for path in $(git ls-files 'scripts/*.sh'); do
  [ -x "$TMP/escalyn-ai/$path" ] || { echo "script lost its executable bit: $path" >&2; status=1; }
done
secrets=$(find "$TMP" \( -name '.env' -o -name '.env.*' -o -name '*.pem' -o -name '*.key' \) \
  ! -name '.env.example')
[ -z "$secrets" ] || { echo "secret-like files in the ZIP: $secrets" >&2; status=1; }
# Real keys have long random bodies; the short placeholders in tests do not match.
if grep -rEl 'gsk_[A-Za-z0-9]{40,}|-----BEGIN [A-Z ]*PRIVATE KEY-----' "$TMP"; then
  echo "key-like content in the files above" >&2
  status=1
fi
[ "$status" -eq 0 ] && echo "Packaged and verified: $OUT" || rm -f "$OUT"
exit "$status"
