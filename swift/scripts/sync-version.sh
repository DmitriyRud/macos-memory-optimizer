#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
PYPROJECT="${REPO_ROOT}/pyproject.toml"
OUT_FILE="${REPO_ROOT}/swift/MMOApp/Sources/MMOCore/AppVersion.swift"

VERSION="$(python3 -c 'import pathlib, sys, tomllib; print(tomllib.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))["project"]["version"])' "${PYPROJECT}")"

if [[ -z "${VERSION}" ]]; then
    echo "Error: could not read project.version from ${PYPROJECT}" >&2
    exit 1
fi

cat > "${OUT_FILE}" <<EOF
// Generated from pyproject.toml by swift/scripts/sync-version.sh. Do not edit by hand.

public let appVersion = "${VERSION}"
EOF

echo "Synced ${OUT_FILE} to ${VERSION}"
