#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SWIFT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
PKG_DIR="${SWIFT_DIR}/MMOApp"
RESOURCES_DIR="${PKG_DIR}/Sources/MMOApp/Resources"

CONFIG="debug"
if [[ "${1:-}" == "--release" ]]; then
    CONFIG="release"
elif [[ -n "${1:-}" ]]; then
    echo "Usage: $0 [--release]" >&2
    exit 2
fi

APP_NAME="macOS Memory Optimizer"
OUT_DIR="${SWIFT_DIR}/build"
APP_BUNDLE="${OUT_DIR}/${APP_NAME}.app"
CONTENTS_DIR="${APP_BUNDLE}/Contents"
MACOS_DIR="${CONTENTS_DIR}/MacOS"
BUNDLE_RESOURCES_DIR="${CONTENTS_DIR}/Resources"

echo "Building MMOApp (${CONFIG})..."
(cd "${PKG_DIR}" && swift build -c "${CONFIG}" --product MMOApp)

BIN_DIR="$(cd "${PKG_DIR}" && swift build -c "${CONFIG}" --show-bin-path)"
BINARY_PATH="${BIN_DIR}/MMOApp"
RESOURCE_BUNDLE_PATH="${BIN_DIR}/MMOApp_MMOApp.bundle"

if [[ ! -x "${BINARY_PATH}" ]]; then
    echo "Error: built binary not found at ${BINARY_PATH}" >&2
    exit 1
fi

if [[ ! -f "${RESOURCES_DIR}/AppIcon.icns" ]]; then
    echo "Error: AppIcon.icns not found at ${RESOURCES_DIR}/AppIcon.icns" >&2
    exit 1
fi

rm -rf "${APP_BUNDLE}"
mkdir -p "${MACOS_DIR}" "${BUNDLE_RESOURCES_DIR}"

cp "${BINARY_PATH}" "${MACOS_DIR}/MMOApp"
chmod +x "${MACOS_DIR}/MMOApp"

cp "${RESOURCES_DIR}/AppIcon.icns" "${BUNDLE_RESOURCES_DIR}/AppIcon.icns"
if [[ -f "${RESOURCES_DIR}/AppIcon-1024.png" ]]; then
    cp "${RESOURCES_DIR}/AppIcon-1024.png" "${BUNDLE_RESOURCES_DIR}/AppIcon-1024.png"
fi

# The CLI travels with the app: the app looks here and never searches for a source checkout.
REPO_ROOT="$(cd "${SWIFT_DIR}/.." && pwd)"
PYPROJECT="${REPO_ROOT}/pyproject.toml"
APP_VERSION="$(python3 -c 'import pathlib, sys, tomllib; print(tomllib.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))["project"]["version"])' "${PYPROJECT}")"
if [[ -z "${APP_VERSION}" ]]; then
    echo "Error: could not read project.version from ${PYPROJECT}" >&2
    exit 1
fi

CLI_SOURCE="${REPO_ROOT}/src/mmo"
CLI_TARGET="${BUNDLE_RESOURCES_DIR}/mmo-cli/mmo"
if [[ ! -f "${CLI_SOURCE}/__main__.py" ]]; then
    echo "Error: mmo package not found at ${CLI_SOURCE}" >&2
    exit 1
fi
mkdir -p "${CLI_TARGET}"
cp "${CLI_SOURCE}"/*.py "${CLI_TARGET}/"

# Copy SwiftPM resource bundle next to Contents/ so Bundle.module resolves inside the .app bundle.
if [[ -d "${RESOURCE_BUNDLE_PATH}" ]]; then
    cp -R "${RESOURCE_BUNDLE_PATH}" "${APP_BUNDLE}/MMOApp_MMOApp.bundle"
fi

cat > "${CONTENTS_DIR}/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDevelopmentRegion</key>
    <string>en</string>
    <key>CFBundleDisplayName</key>
    <string>macOS Memory Optimizer</string>
    <key>CFBundleExecutable</key>
    <string>MMOApp</string>
    <key>CFBundleIconFile</key>
    <string>AppIcon</string>
    <key>CFBundleIdentifier</key>
    <string>dev.methodgrain.macos-memory-optimizer</string>
    <key>CFBundleInfoDictionaryVersion</key>
    <string>6.0</string>
    <key>CFBundleName</key>
    <string>macOS Memory Optimizer</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>${APP_VERSION}</string>
    <key>CFBundleVersion</key>
    <string>1</string>
    <key>LSMinimumSystemVersion</key>
    <string>15.0</string>
    <key>LSUIElement</key>
    <true/>
    <key>NSHighResolutionCapable</key>
    <true/>
    <key>NSPrincipalClass</key>
    <string>NSApplication</string>
</dict>
</plist>
PLIST

plutil -lint "${CONTENTS_DIR}/Info.plist"

echo "Built app bundle: ${APP_BUNDLE}"
echo "Launch with: open \"${APP_BUNDLE}\""
