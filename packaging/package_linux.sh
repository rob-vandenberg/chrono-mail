#!/usr/bin/env bash
# --- Version ------------------------------------------------------------
# package_linux.sh 5.1.677
# --- Version history ----------------------------------------------------
# v5.1.677: The application icon is art/chrono-mail.svg (G-51): the package's copy is made from it before every build
# v5.0.670: The package names use hyphens: chrono-mail-<version>-amd64.deb and -x86_64.rpm (the generic build.sh)
# v0.5.127: Initial: the .deb and .rpm from the program folder
#
# Makes dist/chrono-mail-<version>-amd64.deb and dist/chrono-mail-<version>-x86_64.rpm from the program folder that
# packaging/build_linux.sh built (it runs that first when the folder is missing or --build is given). Needs nfpm.
# The version is the one in pyproject.toml. See packaging/PACKAGING.md.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml | head -1)"
export VERSION

# The application icon is art/chrono-mail.svg (G-51): the program's copy is made from it before every build, never kept in git.
cp art/chrono-mail.svg src/chrono_mail/ui/resources/chrono-mail.svg

if [[ "${1:-}" == "--build" || ! -x build/linux/chrono-mail.dist/chrono-mail ]]; then
    packaging/build_linux.sh
fi

mkdir -p dist
nfpm package --config packaging/nfpm.yaml --packager deb --target "dist/chrono-mail-${VERSION}-amd64.deb"
nfpm package --config packaging/nfpm.yaml --packager rpm --target "dist/chrono-mail-${VERSION}-x86_64.rpm"
ls -lh dist/chrono-mail-"${VERSION}"-*
