#!/bin/bash
# =============================================================================
# Run Offline Screen Recordings
# =============================================================================
# Runs one or more headless screen recordings using the Innervision Desktop app.
#
# Usage:
#   ./scripts/record.sh                                    # Single 30s recording
#   ./scripts/record.sh --duration 60                      # Single 60s recording
#   ./scripts/record.sh --loop 5 --duration 30             # 5 recordings, 30s each
#   ./scripts/record.sh --loop 3 --command ./run-workflow.sh  # Run a command during each recording
# =============================================================================

set -e

INSTALL_DIR="${INNERVISION_INSTALL_DIR:-$HOME/innervision-recorder}"
OUTPUT_BASE="${INNERVISION_OUTPUT_DIR:-$HOME/innervision-recordings}"
APP_NAME="Innervision Desktop.app"
APP_BIN="$INSTALL_DIR/$APP_NAME/Contents/MacOS/Innervision Desktop"

DURATION=30
LOOP_COUNT=1
WORKFLOW_CMD=""
PAUSE_BETWEEN=2

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

while [[ $# -gt 0 ]]; do
    case "$1" in
        --duration|-d)
            DURATION="$2"
            shift 2
            ;;
        --loop|-n)
            LOOP_COUNT="$2"
            shift 2
            ;;
        --command|-c)
            WORKFLOW_CMD="$2"
            shift 2
            ;;
        --output|-o)
            OUTPUT_BASE="$2"
            shift 2
            ;;
        --pause)
            PAUSE_BETWEEN="$2"
            shift 2
            ;;
        --help|-h)
            echo "Usage: $0 [options]"
            echo ""
            echo "Options:"
            echo "  -d, --duration SEC   Recording duration in seconds (default: 30)"
            echo "  -n, --loop COUNT     Number of recordings to make (default: 1)"
            echo "  -c, --command CMD    Command to run during each recording (instead of timer)"
            echo "  -o, --output DIR     Base output directory (default: ~/innervision-recordings)"
            echo "      --pause SEC      Seconds to wait between loop iterations (default: 2)"
            echo "  -h, --help           Show this help message"
            echo ""
            echo "Environment variables:"
            echo "  INNERVISION_INSTALL_DIR  App location (default: ~/innervision-recorder)"
            echo "  INNERVISION_OUTPUT_DIR   Recording output (default: ~/innervision-recordings)"
            exit 0
            ;;
        *)
            echo -e "${RED}Unknown option: $1${NC}"
            exit 1
            ;;
    esac
done

if [[ ! -x "$APP_BIN" ]]; then
    echo -e "${RED}App not found at: $APP_BIN${NC}"
    echo "Run update-recorder.sh first."
    exit 1
fi

mkdir -p "$OUTPUT_BASE"

run_single_recording() {
    local session_num="$1"
    local session_dir="$OUTPUT_BASE/session-$(date +%Y%m%d-%H%M%S)"
    mkdir -p "$session_dir"

    if [[ -n "$WORKFLOW_CMD" ]]; then
        echo -e "${BLUE}[$session_num/$LOOP_COUNT]${NC} Starting recording -> $session_dir"
        "$APP_BIN" --cli --offline --output "$session_dir" &
        local pid=$!
        sleep 2

        echo -e "${BLUE}[$session_num/$LOOP_COUNT]${NC} Running: $WORKFLOW_CMD"
        eval "$WORKFLOW_CMD" || true

        echo -e "${BLUE}[$session_num/$LOOP_COUNT]${NC} Workflow done, stopping recording..."
        kill -INT "$pid" 2>/dev/null || true
        wait "$pid" 2>/dev/null || true
    else
        echo -e "${BLUE}[$session_num/$LOOP_COUNT]${NC} Recording ${DURATION}s -> $session_dir"
        "$APP_BIN" --cli --offline --duration "$DURATION" --output "$session_dir"
    fi

    echo -e "${GREEN}[$session_num/$LOOP_COUNT]${NC} Done"
}

echo -e "${YELLOW}Innervision Offline Recorder${NC}"
echo "  Sessions: $LOOP_COUNT"
if [[ -n "$WORKFLOW_CMD" ]]; then
    echo "  Mode:     workflow command"
else
    echo "  Duration: ${DURATION}s per session"
fi
echo "  Output:   $OUTPUT_BASE"
echo ""

for i in $(seq 1 "$LOOP_COUNT"); do
    run_single_recording "$i"

    if [[ "$i" -lt "$LOOP_COUNT" ]]; then
        sleep "$PAUSE_BETWEEN"
    fi
done

echo ""
echo -e "${GREEN}All $LOOP_COUNT session(s) complete.${NC}"
echo "Recordings in: $OUTPUT_BASE"
