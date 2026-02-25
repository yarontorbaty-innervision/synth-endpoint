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

if ! gh auth status &>/dev/null 2>&1; then
    echo -e "${RED}Not authenticated. Run: gh auth login${NC}"
    exit 1
fi

mkdir -p "$INSTALL_DIR"
cd "$INSTALL_DIR"

echo -e "${YELLOW}Downloading latest build from CI...${NC}"

DOWNLOAD_ARGS=(-R "$REPO" -n "$ARTIFACT_NAME" -D .)
if [[ -n "$RUN_ID" ]]; then
    DOWNLOAD_ARGS+=(--run-id "$RUN_ID")
fi

rm -rf "$APP_NAME" ./*.zip

if ! gh run download "${DOWNLOAD_ARGS[@]}"; then
    echo -e "${RED}Download failed. Check that the artifact exists and you have repo access.${NC}"
    exit 1
fi

ZIP_FILE=$(ls -1 *.zip 2>/dev/null | head -1)
if [[ -z "$ZIP_FILE" ]]; then
    echo -e "${RED}No .zip file found in download.${NC}"
    exit 1
fi

echo -e "${YELLOW}Extracting...${NC}"
unzip -o -q "$ZIP_FILE"
rm -f "$ZIP_FILE"

xattr -cr "$APP_NAME" 2>/dev/null || true

echo ""
echo -e "${GREEN}Updated: $INSTALL_DIR/$APP_NAME${NC}"
echo ""
echo "If this is the first install, open the app once via Finder to grant"
echo "Screen Recording, Input Monitoring, and Accessibility permissions."
