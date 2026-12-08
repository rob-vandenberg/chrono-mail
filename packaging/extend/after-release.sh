#!/usr/bin/env bash
# --- Version ------------------------------------------------------------
# after-release.sh 5.1.677
# --- Version history ----------------------------------------------------
# v5.1.677: Back, for every release: each release carries both file names (the owner, 2026-12-08, D-375)
# v5.0.670: Initial: the release also carries each installer under its old name (the owner, 2026-12-06, D-375)
#
# Chrono Mail's own step at the end of ./release.sh (packaging/extend/, G-18). Every release gets a copy of each
# installer under its old name with underscores, so copies installed from 4.8.669 or older, which look only for
# chrono-mail_<version>_amd64.deb, _x86_64.rpm and _x64_setup.exe, find it, and updating stays easy for everyone. Each
# file is taken from the release itself, so the copy is exactly what the release holds; a file that is not in the
# release (the Windows setup when the Windows computer did not add it) is said and skipped (D-375).
# Run it again by hand once a skipped file is in the release: files with the same name are replaced.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml | head -1)"
REPOSITORY="$(git remote get-url origin | sed -E 's#^(https://github\.com/|git@github\.com:)##; s#\.git$##')"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

declare -A OLD_NAMES=(
    ["chrono-mail-$VERSION-amd64.deb"]="chrono-mail_${VERSION}_amd64.deb"
    ["chrono-mail-$VERSION-x86_64.rpm"]="chrono-mail_${VERSION}_x86_64.rpm"
    ["chrono-mail-$VERSION-x64-setup.exe"]="chrono-mail_${VERSION}_x64_setup.exe"
)
ASSETS="$(gh release view "$VERSION" --repo "$REPOSITORY" --json assets --jq '.assets[].name')"
for name in "chrono-mail-$VERSION-amd64.deb" "chrono-mail-$VERSION-x86_64.rpm" "chrono-mail-$VERSION-x64-setup.exe"; do
    old="${OLD_NAMES[$name]}"
    if ! grep -qxF "$name" <<<"$ASSETS"; then
        echo "  $name is not in release $VERSION: no copy under its old name."
        continue
    fi
    gh release download "$VERSION" --repo "$REPOSITORY" --pattern "$name" --dir "$WORK"
    mv "$WORK/$name" "$WORK/$old"
    gh release upload "$VERSION" --repo "$REPOSITORY" --clobber "$WORK/$old"
    echo "  added $old"
done
