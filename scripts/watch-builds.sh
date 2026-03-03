#!/bin/bash
# =============================================================================
# Watch for New CI Builds & Run Recordings
# =============================================================================
# Polls GitHub Actions for the latest successful "Native Build" run. When a new
# build is detected, updates the recorder app and runs batch recording.
#
# Designed for cron:
#   */15 * * * * /path/to/scripts/watch-builds.sh --once >> ~/watch-builds.log 2>&1
#
# Usage:
#   ./scripts/watch-builds.sh --once                   # Single check (for cron)
#   ./scripts/watch-builds.sh --once --dry-run         # Check without acting
#   ./scripts/watch-builds.sh --once --screen screen_2 # Filter frames
# =============================================================================

set -euo pipefail

# Source user profile for remaining env vars (AWS_PROFILE, etc.).
# Done BEFORE PATH and GH_TOKEN so cron-safe overrides always win.
for f in "$HOME/.zprofile" "$HOME/.bash_profile" "$HOME/.profile"; do
    if [[ -f "$f" ]]; then source "$f" 2>/dev/null || true; break; fi
done

# Cron runs with a minimal environment and no Keychain access.
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"

# gh stores its token in macOS Keychain, which cron can't reach.
# Use file-based token created with: gh auth token > ~/.gh_token
[[ -f "$HOME/.gh_token" ]] && export GH_TOKEN="$(cat "$HOME/.gh_token")"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

REPO="InnervisionHQ/innervision-apps"
WORKFLOW_NAME="Native Build"
MARKER_FILE="$HOME/.innervision-last-run-id"
LOCK_FILE="$HOME/.innervision-watch-builds.lock"
PAUSE_FILE="$HOME/.innervision-watch-builds.paused"
MIN_DISK_GB=10

APPS_DIR="$HOME/workflows"
S3_BUCKET="s3://eval-dataset-v0/recordings"
SCREEN_ARG=""
DRY_RUN=false
RUN_ONCE=false

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

while [[ $# -gt 0 ]]; do
    case "$1" in
        --once)
            RUN_ONCE=true
            shift
            ;;
        --screen)
            SCREEN_ARG="$2"
            shift 2
            ;;
        --dry-run)
            DRY_RUN=true
            shift
            ;;
        --help|-h)
            echo "Usage: $0 [options]"
            echo ""
            echo "Options:"
            echo "  --once          Run a single check-and-record cycle (for cron)"
            echo "  --screen NAME   Forward --screen to record.sh (e.g. screen_2)"
            echo "  --dry-run       Check for new builds but don't update/record"
            echo "  -h, --help      Show this help message"
            exit 0
            ;;
        *)
            echo -e "${RED}Unknown option: $1${NC}"
            exit 1
            ;;
    esac
done

if [[ "$RUN_ONCE" != true ]]; then
    echo -e "${RED}--once is required (this script is designed for cron)${NC}"
    exit 1
fi

# -----------------------------------------------------------------------------
# Slack notifications
# -----------------------------------------------------------------------------

notify_slack() {
    local msg="$1"
    local webhook
    webhook="${SLACK_WEBHOOK_URL:-$(cat "$HOME/.innervision-slack-webhook" 2>/dev/null || true)}"
    [[ -z "$webhook" ]] && return 0
    curl -sf -X POST -H 'Content-type: application/json' \
        --data "{\"text\":\"[watch-builds] $msg\"}" "$webhook" >/dev/null 2>&1 || true
}

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"
}

fail() {
    log "ERROR: $1"
    notify_slack "$1"
    exit 1
}

# -----------------------------------------------------------------------------
# Preflight health checks
# -----------------------------------------------------------------------------

preflight() {
    if ! pgrep -x WindowServer >/dev/null 2>&1; then
        fail "No GUI session (WindowServer not running). Auto-login may not be configured."
    fi

    local free_gb
    free_gb=$(df -g / | awk 'NR==2 {print $4}')
    if [[ "$free_gb" -lt "$MIN_DISK_GB" ]]; then
        fail "Low disk space: ${free_gb}GB free (minimum ${MIN_DISK_GB}GB)"
    fi

    if ! aws sts get-caller-identity &>/dev/null; then
        fail "AWS credentials invalid or expired. Run: aws sso login"
    fi

    if ! gh auth token &>/dev/null; then
        fail "GitHub CLI not authenticated. Run: gh auth login"
    fi
}

# -----------------------------------------------------------------------------
# Poll for the latest successful build
# -----------------------------------------------------------------------------

get_latest_run() {
    gh run list -R "$REPO" -w "$WORKFLOW_NAME" -b main --status success -L 1 \
        --json databaseId,headSha -q '.[0]' 2>/dev/null
}

get_last_processed_id() {
    cat "$MARKER_FILE" 2>/dev/null || echo ""
}

write_marker() {
    echo "$1" > "$MARKER_FILE"
}

# -----------------------------------------------------------------------------
# Main
# -----------------------------------------------------------------------------

# Honor pause file (touch ~/.innervision-watch-builds.paused to pause)
if [[ -f "$PAUSE_FILE" ]]; then
    log "Paused (remove $PAUSE_FILE to resume)"
    exit 0
fi

# Prevent overlapping runs (recording batches can take 30+ minutes)
if [[ -f "$LOCK_FILE" ]]; then
    lock_pid="$(cat "$LOCK_FILE" 2>/dev/null)"
    if [[ -n "$lock_pid" ]] && kill -0 "$lock_pid" 2>/dev/null; then
        log "Another run is still active (PID $lock_pid) — skipping"
        exit 0
    fi
    rm -f "$LOCK_FILE"
fi
echo $$ > "$LOCK_FILE"
trap 'rm -f "$LOCK_FILE"' EXIT

log "Starting preflight checks..."
preflight
log "Preflight OK"

log "Polling for latest successful '$WORKFLOW_NAME' run..."
latest_run="$(get_latest_run)"

if [[ -z "$latest_run" ]]; then
    log "No successful runs found for '$WORKFLOW_NAME'"
    exit 0
fi

latest_id="$(echo "$latest_run" | python3 -c "import sys,json; print(json.load(sys.stdin)['databaseId'])")"
head_sha="$(echo "$latest_run" | python3 -c "import sys,json; print(json.load(sys.stdin).get('headSha','unknown')[:8])")"
last_id="$(get_last_processed_id)"

if [[ "$latest_id" == "$last_id" ]]; then
    log "No new build (latest: $latest_id)"
    exit 0
fi

log "New build detected: $latest_id ($head_sha) (previous: ${last_id:-none})"

if [[ "$DRY_RUN" == true ]]; then
    log "Dry run — skipping update and record"
    exit 0
fi

# Count workflows that will be recorded
workflow_count=$(find "$APPS_DIR" -mindepth 2 -maxdepth 2 -type d -name app 2>/dev/null | wc -l | tr -d ' ')
notify_slack "New build detected — run $latest_id ($head_sha). Updating recorder and recording $workflow_count workflow(s)."

# Update the recorder app
log "Running update-recorder.sh --run-id $latest_id ..."
if ! "$SCRIPT_DIR/update-recorder.sh" --run-id "$latest_id"; then
    fail "update-recorder.sh failed for run $latest_id"
fi
log "Recorder updated"

# Build record.sh arguments
record_args=(-a "$APPS_DIR" -b "$S3_BUCKET" --batch-id "${latest_id}-$(date +%Y%m%d-%H%M%S)")
if [[ -n "$SCREEN_ARG" ]]; then
    record_args+=(--screen "$SCREEN_ARG")
fi

# Run batch recording
log "Running record.sh ${record_args[*]} ..."
if ! "$SCRIPT_DIR/record.sh" "${record_args[@]}"; then
    notify_slack "record.sh failed for build $latest_id"
    log "record.sh failed — marking build as processed to avoid retry loop"
fi

write_marker "$latest_id"
log "Done. Marker updated to $latest_id"
