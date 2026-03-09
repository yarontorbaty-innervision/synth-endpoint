#!/bin/bash
# =============================================================================
# Update Innervision Desktop Recorder
# =============================================================================
# Downloads the latest signed macOS build from CI artifacts.
#
# Usage:
#   ./scripts/update-recorder.sh              # Download latest from main
#   ./scripts/update-recorder.sh --run-id 123  # Download specific CI run
# =============================================================================

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_DIR="${INNERVISION_INSTALL_DIR:-$HOME/innervision-recorder}"
APP_NAME="Innervision Desktop.app"
ARTIFACT_NAME="innervision-desktop-darwin-universal-portable"
REPO="InnervisionHQ/innervision-apps"

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

RUN_ID=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --run-id)
            RUN_ID="$2"
            shift 2
            ;;
        --install-dir)
            INSTALL_DIR="$2"
            shift 2
            ;;
        --help|-h)
            echo "Usage: $0 [options]"
            echo ""
            echo "Options:"
            echo "  --run-id ID       Download from a specific GitHub Actions run"
            echo "  --install-dir DIR  Install location (default: ~/innervision-recorder)"
            echo "  --help             Show this help message"
            exit 0
            ;;
        *)
            echo -e "${RED}Unknown option: $1${NC}"
            exit 1
            ;;
    esac
done

if ! command -v gh &>/dev/null; then
    echo -e "${RED}gh CLI not found. Install with: brew install gh${NC}"
    exit 1
fi

if ! gh auth token &>/dev/null; then
    echo -e "${RED}Not authenticated. Run: gh auth login${NC}"
    exit 1
fi

mkdir -p "$INSTALL_DIR"

STAGING_DIR="$(mktemp -d)"
trap 'rm -rf "$STAGING_DIR"' EXIT

echo -e "${YELLOW}Downloading latest build from CI...${NC}"

DOWNLOAD_ARGS=(-R "$REPO" -n "$ARTIFACT_NAME" -D "$STAGING_DIR")

if ! gh run download $RUN_ID "${DOWNLOAD_ARGS[@]}"; then
    echo -e "${RED}Download failed. Check that the artifact exists and you have repo access.${NC}"
    exit 1
fi

ZIP_FILE=$(ls -1 "$STAGING_DIR"/*.zip 2>/dev/null | head -1)
if [[ -n "$ZIP_FILE" ]]; then
    echo -e "${YELLOW}Extracting...${NC}"
    unzip -o -q "$ZIP_FILE" -d "$STAGING_DIR"
    rm -f "$ZIP_FILE"
fi

if [[ ! -d "$STAGING_DIR/$APP_NAME" ]]; then
    echo -e "${RED}$APP_NAME not found in download (no .zip and no .app directory).${NC}"
    ls -la "$STAGING_DIR" >&2
    exit 1
fi

# Strip only the quarantine flag (Gatekeeper), NOT all xattrs.
# Preserves com.apple.macl which links the app to TCC consent records.
xattr -dr com.apple.quarantine "$STAGING_DIR/$APP_NAME" 2>/dev/null || true

if [[ -d "$INSTALL_DIR/$APP_NAME" ]]; then
    # In-place update: rsync over existing bundle to preserve TCC permissions.
    # This is how Sparkle/Chrome update — never rm -rf the old bundle.
    echo -e "${YELLOW}Updating existing installation in place...${NC}"
    rsync -rl --delete --inplace "$STAGING_DIR/$APP_NAME/" "$INSTALL_DIR/$APP_NAME/"
else
    echo -e "${YELLOW}First install...${NC}"
    cp -a "$STAGING_DIR/$APP_NAME" "$INSTALL_DIR/$APP_NAME"
    echo ""
    echo "Open the app once via Finder to grant"
    echo "Screen Recording, Input Monitoring, and Accessibility permissions."
fi

echo ""
echo -e "${GREEN}Updated: $INSTALL_DIR/$APP_NAME${NC}"
