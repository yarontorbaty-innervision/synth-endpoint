#!/bin/bash
# =============================================================================
# Run Offline Screen Recordings
# =============================================================================
# Records each pre-generated workflow app in a directory using the Innervision
# Desktop recorder, then uploads selected outputs to S3.
#
# Usage:
#   ./scripts/record.sh --apps-dir ./output --bucket s3://my-bucket/recordings
#   ./scripts/record.sh -a ./output -b s3://bucket --startup-wait 8
#   ./scripts/record.sh -a ./output -b s3://bucket --batch-id my-run-1
# =============================================================================

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"

INSTALL_DIR="${INNERVISION_INSTALL_DIR:-$HOME/innervision-recorder}"
OUTPUT_BASE="${OUTPUT_BASE:-$PROJECT_ROOT/recordings}"
APP_NAME="Innervision Desktop.app"
APP_BIN="$INSTALL_DIR/$APP_NAME/Contents/MacOS/Innervision Desktop"

STARTUP_WAIT=20
PAUSE_BETWEEN=20
APPS_DIR="" # Directory of workflow app folders
S3_BUCKET=""
BATCH_ID="$(date +%Y%m%d-%H%M%S)"
SCREEN_ID=""

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

while [[ $# -gt 0 ]]; do
    case "$1" in
        --apps-dir|-a)
            APPS_DIR="$2"
            shift 2
            ;;
        --bucket|-b)
            S3_BUCKET="$2"
            shift 2
            ;;
        --output|-o)
            OUTPUT_BASE="$2"
            shift 2
            ;;
        --startup-wait)
            STARTUP_WAIT="$2"
            shift 2
            ;;
        --pause)
            PAUSE_BETWEEN="$2"
            shift 2
            ;;
        --batch-id)
            BATCH_ID="$2"
            shift 2
            ;;
        --screen)
            SCREEN_ID="$2"
            shift 2
            ;;
        --help|-h)
            echo "Usage: $0 [options]"
            echo ""
            echo "Options:"
            echo "  -a, --apps-dir DIR     Directory of workflow app folders (required)"
            echo "  -b, --bucket URI       S3 destination (required, e.g. s3://my-bucket/recordings)"
            echo "  -o, --output DIR       Base output directory (default: <project>/recordings)"
            echo "      --startup-wait SEC Seconds to wait for recorder to start (default: 20)"
            echo "      --pause SEC        Seconds to wait between recordings (default: 20)"
            echo "      --batch-id TAG     S3 prefix / batch identifier (default: YYYYMMDD-HHMMSS)"
            echo "      --screen NAME      Only upload frames from this screen (e.g. screen_2)"
            echo "  -h, --help             Show this help message"
            echo ""
            echo "Environment variables:"
            echo "  INNERVISION_INSTALL_DIR  App location (default: ~/innervision-recorder)"
            echo "  OUTPUT_BASE              Recording output (default: <project>/recordings)"
            exit 0
            ;;
        *)
            echo -e "${RED}Unknown option: $1${NC}"
            exit 1
            ;;
    esac
done

if [[ -z "$APPS_DIR" ]]; then
    echo -e "${RED}--apps-dir is required${NC}"
    echo "Run $0 --help for usage."
    exit 1
fi

if [[ -z "$S3_BUCKET" ]]; then
    echo -e "${RED}--bucket is required${NC}"
    echo "Run $0 --help for usage."
    exit 1
fi

if [[ ! -x "$APP_BIN" ]]; then
    echo -e "${RED}App not found at: $APP_BIN${NC}"
    echo "Run update-recorder.sh first."
    exit 1
fi

if ! aws sts get-caller-identity &>/dev/null; then
    echo -e "${RED}AWS credentials are invalid or expired. Run: aws sso login${NC}"
    exit 1
fi

S3_BUCKET_NAME="${S3_BUCKET#s3://}"
S3_BUCKET_NAME="s3://${S3_BUCKET_NAME%%/*}"
if ! aws s3 ls "$S3_BUCKET_NAME" &>/dev/null; then
    echo -e "${RED}Cannot access S3 bucket: $S3_BUCKET_NAME${NC}"
    exit 1
fi

mkdir -p "$OUTPUT_BASE"

# -----------------------------------------------------------------------------
# Slack notifications
# -----------------------------------------------------------------------------

notify_slack() {
    local msg="$1"
    local webhook
    webhook="${SLACK_WEBHOOK_URL:-$(cat "$HOME/.innervision-slack-webhook" 2>/dev/null || true)}"
    [[ -z "$webhook" ]] && return 0
    curl -sf -X POST -H 'Content-type: application/json' \
        --data "{\"text\":\"[innervision-recorder] $msg\"}" "$webhook" >/dev/null 2>&1 || true
}

# -----------------------------------------------------------------------------
# Validate that a recording session captured the expected keyframe types.
# Returns non-zero if any critical type is missing (permissions likely revoked).
# -----------------------------------------------------------------------------

validate_session() {
    local session_dir="$1"
    local workflow_name="$2"
    local screen_glob="${SCREEN_ID:-screen_*}"
    local warnings=()

    local has_pending
    has_pending="$(find "$session_dir" -type d -name pending -print -quit 2>/dev/null)"
    if [[ -z "$has_pending" ]]; then
        warnings+=("No pending/ directory — recording may have failed entirely")
    else
        local periodic click keyboard
        periodic=$(find "$session_dir" -path "*/pending/keyframe_periodic_${screen_glob}_*" -print -quit 2>/dev/null)
        click=$(find "$session_dir" -path "*/pending/keyframe_${screen_glob}_*" \
            ! -name "keyframe_periodic_*" ! -name "keyframe_kb_*" \
            ! -name "keyframe_scroll_*" ! -name "keyframe_scenecut_*" \
            ! -name "keyframe_drag_*" ! -name "keyframe_gesture_*" \
            -print -quit 2>/dev/null)
        keyboard=$(find "$session_dir" -path "*/pending/keyframe_kb_${screen_glob}_*" -print -quit 2>/dev/null)

        [[ -z "$periodic" ]] && warnings+=("No periodic keyframes — Screen Recording permission may be revoked")
        [[ -z "$click" ]]    && warnings+=("No click keyframes — Accessibility permission may be revoked")
        [[ -z "$keyboard" ]] && warnings+=("No keyboard keyframes — Input Monitoring permission may be revoked")
    fi

    if [[ ${#warnings[@]} -gt 0 ]]; then
        for w in "${warnings[@]}"; do
            echo -e "${YELLOW}  WARNING: $w${NC}"
        done
        notify_slack "$workflow_name: ${warnings[*]}"
        return 1
    fi
    return 0
}

# -----------------------------------------------------------------------------
# Upload selected files from a recording session to S3
# -----------------------------------------------------------------------------

upload_session() {
    local workflow_name="$1"
    local workflow_json="$2"
    local session_dir="$3"
    local s3_prefix="$S3_BUCKET/$BATCH_ID/$workflow_name"
    local staging_dir="$session_dir/_upload_staging"

    echo -e "${BLUE}  Uploading to $s3_prefix${NC}"

    # Stage files into a flat structure for a single bulk upload
    rm -rf "$staging_dir"
    mkdir -p "$staging_dir/frames"
    cp "$workflow_json" "$staging_dir/workflow.json"
    if [[ -f "$session_dir/session_log.json" ]]; then
        cp "$session_dir/session_log.json" "$staging_dir/session_log.json"
    fi
    if [[ -n "$SCREEN_ID" ]]; then
        find "$session_dir" -path "*/pending/keyframe*_${SCREEN_ID}_*" \( -name "*.jpg" -o -name "*.json" \) -exec cp {} "$staging_dir/frames/" \;
    else
        find "$session_dir" -path "*/pending/keyframe*" \( -name "*.jpg" -o -name "*.json" \) -exec cp {} "$staging_dir/frames/" \;
    fi

    aws s3 sync "$staging_dir" "$s3_prefix/"
    rm -rf "$staging_dir"

    echo -e "${GREEN}  Upload complete${NC}"
}

# -----------------------------------------------------------------------------
# Main — iterate over pre-generated apps, record each, optionally upload
# -----------------------------------------------------------------------------

apps=()
for dir in "$APPS_DIR"/*/; do
    name="$(basename "$dir")"
    if [[ -d "$dir/app" ]]; then
        apps+=("$name")
    else
        echo -e "${YELLOW}Skipping $name (no app/ subdirectory)${NC}"
    fi
done

if [[ ${#apps[@]} -eq 0 ]]; then
    echo -e "${RED}No app folders found in $APPS_DIR${NC}"
    exit 1
fi

total=${#apps[@]}
succeeded=0
failed=0

echo -e "${YELLOW}Innervision Batch Recorder${NC}"
echo "  Apps:       $total"
echo "  Output:     $OUTPUT_BASE/$BATCH_ID/"
echo "  S3 bucket:  $S3_BUCKET/$BATCH_ID/"
echo ""

for i in "${!apps[@]}"; do
    idx=$((i + 1))
    workflow_name="${apps[$i]}"
    app_dir="$APPS_DIR/$workflow_name/app"
    workflow_json="$APPS_DIR/$workflow_name/workflow.json"
    session_dir="$OUTPUT_BASE/$BATCH_ID/$workflow_name"
    mkdir -p "$session_dir"

    echo -e "${BLUE}[$idx/$total]${NC} $workflow_name"

    rec_log="$session_dir/recorder.log"
    rec_user_data="$(mktemp -d)"
    "$APP_BIN" --user-data-dir="$rec_user_data" --cli --offline --output "$session_dir" >"$rec_log" 2>&1 &
    rec_pid=$!
    sleep "$STARTUP_WAIT"

    if ! kill -0 "$rec_pid" 2>/dev/null; then
        echo -e "${RED}[$idx/$total]${NC} Recorder died during startup. Log: $rec_log"
        failed=$((failed + 1))
        continue
    fi

    echo -e "${BLUE}[$idx/$total]${NC} Running app..."
    app_ok=true
    (cd "$app_dir" && npm start -- --auto-run --output "$session_dir") || app_ok=false

    kill -INT "$rec_pid" 2>/dev/null || true
    wait "$rec_pid" 2>/dev/null || true
    rm -rf "$rec_user_data"

    # Rename timestamped session log to a stable name
    raw_log="$(find "$session_dir" -maxdepth 1 -name "session_log_*.json" -print -quit)"
    if [[ -n "$raw_log" ]]; then
        mv "$raw_log" "$session_dir/session_log.json"
    fi

    if [[ "$app_ok" == true ]]; then
        if ! validate_session "$session_dir" "$workflow_name"; then
            echo -e "${RED}[$idx/$total]${NC} Capture validation failed — aborting batch"
            failed=$((failed + 1))
            break
        fi
        upload_session "$workflow_name" "$workflow_json" "$session_dir"
        rm -rf "$session_dir"
        succeeded=$((succeeded + 1))
        echo -e "${GREEN}[$idx/$total]${NC} Done"
    else
        failed=$((failed + 1))
        echo -e "${RED}[$idx/$total]${NC} App failed — recording saved to $session_dir"
    fi

    if [[ "$idx" -lt "$total" ]]; then
        sleep "$PAUSE_BETWEEN"
    fi
done

echo ""
echo -e "${GREEN}Batch complete: $succeeded/$total succeeded${NC}"
if [[ "$failed" -gt 0 ]]; then
    echo -e "${RED}  $failed failed${NC}"
fi
if [[ "$succeeded" -gt 0 || "$failed" -gt 0 ]]; then
    echo "Recordings in: $OUTPUT_BASE/$BATCH_ID/"
fi
