#!/bin/bash
# =============================================================================
# Set Up Automated Build Watching on This Mac
# =============================================================================
# Run once on the remote Mac to configure:
#   1. Prerequisite verification (gh, aws, npm, recorder app)
#   2. Slack webhook for error notifications
#   3. Cron job to poll for new builds every 15 minutes
#   4. Energy saver settings to prevent sleep
#
# Safe to re-run — all steps are idempotent.
#
# Usage:
#   ./scripts/setup-cron.sh
#   ./scripts/setup-cron.sh --screen screen_2  # Forward to watch-builds.sh
# =============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WEBHOOK_FILE="$HOME/.innervision-slack-webhook"
SCREEN_ARG=""

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

while [[ $# -gt 0 ]]; do
    case "$1" in
        --screen)
            SCREEN_ARG="$2"
            shift 2
            ;;
        --help|-h)
            echo "Usage: $0 [--screen NAME]"
            exit 0
            ;;
        *)
            echo -e "${RED}Unknown option: $1${NC}"
            exit 1
            ;;
    esac
done

echo -e "${YELLOW}Innervision Build Watcher Setup${NC}"
echo ""

# -----------------------------------------------------------------------------
# 1. Prerequisites
# -----------------------------------------------------------------------------

echo -e "${BLUE}Checking prerequisites...${NC}"
errors=0

check_cmd() {
    if command -v "$1" &>/dev/null; then
        echo -e "  ${GREEN}✓${NC} $1"
    else
        echo -e "  ${RED}✗${NC} $1 — $2"
        errors=$((errors + 1))
    fi
}

check_cmd gh "Install with: brew install gh"
check_cmd aws "Install with: brew install awscli"
check_cmd npm "Install with: brew install node"

INSTALL_DIR="${INNERVISION_INSTALL_DIR:-$HOME/innervision-recorder}"
APP_BIN="$INSTALL_DIR/Innervision Desktop.app/Contents/MacOS/Innervision Desktop"
if [[ -x "$APP_BIN" ]]; then
    echo -e "  ${GREEN}✓${NC} Innervision Desktop"
else
    echo -e "  ${RED}✗${NC} Innervision Desktop — run: ./scripts/update-recorder.sh"
    errors=$((errors + 1))
fi

if gh auth status &>/dev/null 2>&1; then
    echo -e "  ${GREEN}✓${NC} gh authenticated"
else
    echo -e "  ${RED}✗${NC} gh not authenticated — run: gh auth login"
    errors=$((errors + 1))
fi

if aws sts get-caller-identity &>/dev/null; then
    echo -e "  ${GREEN}✓${NC} AWS credentials valid"
else
    echo -e "  ${YELLOW}!${NC} AWS credentials expired — run: aws sso login"
fi

if [[ "$errors" -gt 0 ]]; then
    echo ""
    echo -e "${RED}Fix the above errors before continuing.${NC}"
    exit 1
fi

echo ""

# -----------------------------------------------------------------------------
# 2. Slack webhook
# -----------------------------------------------------------------------------

echo -e "${BLUE}Configuring Slack notifications...${NC}"

if [[ -f "$WEBHOOK_FILE" ]] && [[ -s "$WEBHOOK_FILE" ]]; then
    echo -e "  ${GREEN}✓${NC} Webhook already configured ($WEBHOOK_FILE)"
else
    echo "  Paste your Slack incoming webhook URL (or press Enter to skip):"
    echo "  (Create one at https://api.slack.com/apps → Incoming Webhooks)"
    echo -n "  > "
    read -r webhook_url
    if [[ -n "$webhook_url" ]]; then
        echo "$webhook_url" > "$WEBHOOK_FILE"
        chmod 600 "$WEBHOOK_FILE"
        echo -e "  ${GREEN}✓${NC} Saved to $WEBHOOK_FILE"
    else
        echo -e "  ${YELLOW}!${NC} Skipped — Slack notifications will be disabled"
    fi
fi

echo ""

# -----------------------------------------------------------------------------
# 3. Cron job
# -----------------------------------------------------------------------------

echo -e "${BLUE}Installing cron job...${NC}"

WATCH_SCRIPT="$SCRIPT_DIR/watch-builds.sh"
CRON_CMD="$WATCH_SCRIPT --once"
if [[ -n "$SCREEN_ARG" ]]; then
    CRON_CMD="$WATCH_SCRIPT --once --screen $SCREEN_ARG"
fi
CRON_LINE="*/15 * * * * $CRON_CMD >> \$HOME/watch-builds.log 2>&1"

if crontab -l 2>/dev/null | grep -qF "watch-builds.sh"; then
    echo -e "  ${GREEN}✓${NC} Cron entry already installed"
    echo "  Current entry:"
    crontab -l 2>/dev/null | grep "watch-builds.sh" | sed 's/^/    /'
else
    (crontab -l 2>/dev/null; echo "$CRON_LINE") | crontab -
    echo -e "  ${GREEN}✓${NC} Installed: $CRON_LINE"
fi

echo ""

# -----------------------------------------------------------------------------
# 4. Energy saver (prevent sleep)
# -----------------------------------------------------------------------------

echo -e "${BLUE}Configuring energy saver...${NC}"

current_sleep=$(pmset -g | grep '^ sleep' | awk '{print $2}' 2>/dev/null || echo "unknown")
if [[ "$current_sleep" == "0" ]]; then
    echo -e "  ${GREEN}✓${NC} Sleep already disabled"
else
    echo "  Current sleep setting: $current_sleep"
    echo -n "  Disable sleep to keep recordings running? [Y/n] "
    read -r confirm
    if [[ -z "$confirm" || "$confirm" =~ ^[Yy] ]]; then
        sudo pmset -a displaysleep 0 sleep 0 disksleep 0
        echo -e "  ${GREEN}✓${NC} Sleep disabled"
    else
        echo -e "  ${YELLOW}!${NC} Skipped — the Mac may sleep during recordings"
    fi
fi

echo ""

# -----------------------------------------------------------------------------
# 5. Verification
# -----------------------------------------------------------------------------

echo -e "${BLUE}Verifying setup...${NC}"

echo "  Crontab:"
crontab -l 2>/dev/null | grep "watch-builds" | sed 's/^/    /' || echo "    (none)"

if [[ -f "$WEBHOOK_FILE" ]] && [[ -s "$WEBHOOK_FILE" ]]; then
    echo -n "  Sending test Slack message... "
    webhook="$(cat "$WEBHOOK_FILE")"
    if curl -sf -X POST -H 'Content-type: application/json' \
        --data '{"text":"[watch-builds] Setup complete — this Mac is now monitoring for new builds."}' \
        "$webhook" >/dev/null 2>&1; then
        echo -e "${GREEN}OK${NC}"
    else
        echo -e "${RED}FAILED${NC} — check your webhook URL in $WEBHOOK_FILE"
    fi
fi

echo ""
echo -e "${GREEN}Setup complete.${NC}"
echo ""
echo "The watcher will check for new builds every 15 minutes."
echo "Logs: ~/watch-builds.log"
echo "To test now: $WATCH_SCRIPT --once --dry-run"
