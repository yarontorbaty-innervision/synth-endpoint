#!/bin/bash
# =============================================================================
# Generate Electron App from Workflow
# =============================================================================
# Quick script to generate a new app from a workflow JSON or prompt.
#
# Usage:
#   ./scripts/generate-app.sh -w workflow.json -o ./my-app
#   ./scripts/generate-app.sh -p "Login workflow for CRM" -o ./crm-app
#   ./scripts/generate-app.sh -p "Payment processing" -s sap -o ./payment-app
# =============================================================================

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"
ANALYZER_DIR="$PROJECT_ROOT/analyzer"

# Colors
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

# Defaults
STYLE="modern"
NAME="Generated App"
ITERATIONS=3

usage() {
    echo "Usage: $0 [options]"
    echo ""
    echo "Options:"
    echo "  -w, --workflow FILE    Generate from workflow JSON file"
    echo "  -p, --prompt TEXT      Generate from text prompt"
    echo "  -o, --output DIR       Output directory (required)"
    echo "  -n, --name NAME        App name (default: 'Generated App')"
    echo "  -s, --style STYLE      UI style: modern, sap, dos, win95 (default: modern)"
    echo "  -i, --iterations N     Number of data iterations (default: 3)"
    echo "  -k, --api-key KEY      Gemini API key for LLM generation"
    echo "  --llm-structure        Use LLM to design workflow structure"
    echo "  -h, --help             Show this help"
    echo ""
    echo "Examples:"
    echo "  $0 -w examples/sample-workflow.json -o ./my-app"
    echo "  $0 -p 'Login and payment workflow' -s sap -o ./payment-app"
    echo "  $0 -p 'Restaurant order system' -k \$GEMINI_KEY --llm-structure -o ./restaurant"
    echo ""
}

# Parse arguments
WORKFLOW=""
PROMPT=""
OUTPUT=""
LLM_STRUCTURE=""
API_KEY=""

while [[ $# -gt 0 ]]; do
    case $1 in
        -w|--workflow)
            WORKFLOW="$2"
            shift 2
            ;;
        -p|--prompt)
            PROMPT="$2"
            shift 2
            ;;
        -o|--output)
            OUTPUT="$2"
            shift 2
            ;;
        -n|--name)
            NAME="$2"
            shift 2
            ;;
        -s|--style)
            STYLE="$2"
            shift 2
            ;;
        -i|--iterations)
            ITERATIONS="$2"
            shift 2
            ;;
        -k|--api-key)
            API_KEY="$2"
            shift 2
            ;;
        --llm-structure)
            LLM_STRUCTURE="--llm-structure"
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "Unknown option: $1"
            usage
            exit 1
            ;;
    esac
done

# Validate
if [ -z "$WORKFLOW" ] && [ -z "$PROMPT" ]; then
    echo "Error: Either --workflow or --prompt is required"
    usage
    exit 1
fi

# Resolve paths to absolute before any cd changes cwd
if [ -n "$WORKFLOW" ]; then
    WORKFLOW="$(cd "$(dirname "$WORKFLOW")" && pwd)/$(basename "$WORKFLOW")"
fi

# Default output to the directory containing the workflow
if [ -z "$OUTPUT" ] && [ -n "$WORKFLOW" ]; then
    OUTPUT="$(dirname "$WORKFLOW")"
fi

if [ -z "$OUTPUT" ]; then
    echo "Error: Output directory (-o) is required"
    usage
    exit 1
fi

OUTPUT="$(mkdir -p "$OUTPUT" && cd "$OUTPUT" && pwd)"

# Setup Python environment
echo -e "${YELLOW}🐍 Activating Python environment...${NC}"
cd "$ANALYZER_DIR"
source venv/bin/activate

# Generate
if [ -n "$WORKFLOW" ]; then
    echo -e "${GREEN}📋 Generating app from workflow: $WORKFLOW${NC}"
    # Copy workflow into output dir (skip if already there)
    if [ "$WORKFLOW" != "$OUTPUT/workflow.json" ]; then
        cp "$WORKFLOW" "$OUTPUT/workflow.json"
    fi
    python -c "
from analyzer.generator import generate_electron_app
from pathlib import Path
generate_electron_app(Path('$OUTPUT/workflow.json'), Path('$OUTPUT/app'))
"
else
    echo -e "${GREEN}✨ Generating app from prompt: '$PROMPT'${NC}"
    python -m analyzer.cli from-prompt \
        -p "$PROMPT" \
        -o "$OUTPUT/workflow.json" \
        -n "$NAME" \
        -s "$STYLE" \
        -i "$ITERATIONS" \
        --generate-app \
        -a "$OUTPUT/app" \
        ${API_KEY:+-k "$API_KEY"} \
        $LLM_STRUCTURE
fi

echo ""
echo -e "${GREEN}✅ App generated!${NC}"
echo ""
echo "   Workflow: $OUTPUT/workflow.json"
echo "   App:      $OUTPUT/app"
echo ""
echo "To run the app:"
echo "   cd $OUTPUT/app && npm start"
echo ""
echo "To package for distribution:"
echo "   cd $OUTPUT/app && npm run build:mac"
