#!/bin/bash
# =============================================================================
# Synth Endpoint Studio - Quick Start Script
# =============================================================================
# This script sets up and launches the Synth Endpoint Studio app.
#
# Usage:
#   ./scripts/run-synth.sh           # Start the app
#   ./scripts/run-synth.sh --build   # Build packaged app
#   ./scripts/run-synth.sh --clean   # Clean and reinstall
# =============================================================================

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"
WEBAPP_DIR="$PROJECT_ROOT/webapp"
ANALYZER_DIR="$PROJECT_ROOT/analyzer"

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

print_header() {
    echo ""
    echo -e "${BLUE}╔════════════════════════════════════════════════════════════╗${NC}"
    echo -e "${BLUE}║${NC}  🎛️  ${GREEN}Synth Endpoint Studio${NC}                                  ${BLUE}║${NC}"
    echo -e "${BLUE}║${NC}     Self-healing workflow playback with VLM verification    ${BLUE}║${NC}"
    echo -e "${BLUE}╚════════════════════════════════════════════════════════════╝${NC}"
    echo ""
}

check_dependencies() {
    echo -e "${YELLOW}🔍 Checking dependencies...${NC}"
    
    # Check Node.js
    if ! command -v node &> /dev/null; then
        echo -e "${RED}❌ Node.js not found. Please install Node.js 18+${NC}"
        exit 1
    fi
    echo -e "   ${GREEN}✓${NC} Node.js $(node --version)"
    
    # Check npm
    if ! command -v npm &> /dev/null; then
        echo -e "${RED}❌ npm not found${NC}"
        exit 1
    fi
    echo -e "   ${GREEN}✓${NC} npm $(npm --version)"
    
    # Check Python
    if ! command -v python3 &> /dev/null; then
        echo -e "${RED}❌ Python 3 not found. Please install Python 3.9+${NC}"
        exit 1
    fi
    echo -e "   ${GREEN}✓${NC} Python $(python3 --version | cut -d' ' -f2)"
    
    echo ""
}

setup_python_venv() {
    echo -e "${YELLOW}🐍 Setting up Python environment...${NC}"
    
    cd "$ANALYZER_DIR"
    
    if [ ! -d "venv" ]; then
        echo "   Creating virtual environment..."
        python3 -m venv venv
    fi
    
    source venv/bin/activate
    
    echo "   Installing Python dependencies..."
    pip install -q -r requirements.txt 2>/dev/null || pip install -r requirements.txt
    
    echo -e "   ${GREEN}✓${NC} Python environment ready"
    echo ""
}

setup_webapp() {
    echo -e "${YELLOW}📦 Setting up webapp...${NC}"
    
    cd "$WEBAPP_DIR"
    
    if [ ! -d "node_modules" ]; then
        echo "   Installing npm dependencies..."
        npm install
    fi
    
    echo -e "   ${GREEN}✓${NC} Webapp ready"
    echo ""
}

start_app() {
    echo -e "${GREEN}🚀 Starting Synth Endpoint Studio...${NC}"
    echo ""
    
    cd "$WEBAPP_DIR"
    npm start
}

build_app() {
    local platform="${1:-auto}"
    
    echo -e "${YELLOW}📦 Building Synth Endpoint Studio...${NC}"
    
    cd "$WEBAPP_DIR"
    
    # Ensure dependencies
    if [ ! -d "node_modules" ]; then
        npm install
    fi
    
    # Ensure electron-builder is available
    if ! npm list electron-builder &>/dev/null; then
        echo "   Installing electron-builder..."
        npm install --save-dev electron-builder
    fi
    
    case "$platform" in
        mac)
            echo "   Building for macOS..."
            npx electron-builder --mac
            ;;
        win)
            echo "   Building for Windows..."
            npx electron-builder --win
            ;;
        all)
            echo "   Building for macOS..."
            npx electron-builder --mac
            echo ""
            echo "   Building for Windows..."
            npx electron-builder --win
            ;;
        auto|*)
            # Build for current platform
            if [[ "$OSTYPE" == "darwin"* ]]; then
                echo "   Building for macOS..."
                npx electron-builder --mac
            elif [[ "$OSTYPE" == "msys" ]] || [[ "$OSTYPE" == "win32" ]]; then
                echo "   Building for Windows..."
                npx electron-builder --win
            else
                echo "   Building for Linux..."
                npx electron-builder --linux
            fi
            ;;
    esac
    
    echo ""
    echo -e "${GREEN}✓ Build complete!${NC}"
    echo "   Output: $WEBAPP_DIR/dist/"
    ls -la "$WEBAPP_DIR/dist/" 2>/dev/null | grep -E '\.(dmg|zip|exe|AppImage)$' | awk '{print "   - " $NF}'
}

clean_install() {
    echo -e "${YELLOW}🧹 Cleaning and reinstalling...${NC}"
    
    # Clean webapp
    cd "$WEBAPP_DIR"
    rm -rf node_modules package-lock.json
    npm install
    
    # Clean Python venv
    cd "$ANALYZER_DIR"
    rm -rf venv
    python3 -m venv venv
    source venv/bin/activate
    pip install -r requirements.txt
    
    echo -e "${GREEN}✓ Clean install complete!${NC}"
}

# =============================================================================
# Main
# =============================================================================

print_header

case "${1:-}" in
    --build)
        check_dependencies
        setup_python_venv
        setup_webapp
        build_app "auto"
        ;;
    --build-all)
        check_dependencies
        setup_python_venv
        setup_webapp
        build_app "all"
        ;;
    --build-mac)
        check_dependencies
        setup_python_venv
        setup_webapp
        build_app "mac"
        ;;
    --build-win)
        check_dependencies
        setup_python_venv
        setup_webapp
        build_app "win"
        ;;
    --clean)
        check_dependencies
        clean_install
        ;;
    --help|-h)
        echo "Usage: $0 [option]"
        echo ""
        echo "Options:"
        echo "  (none)        Start Synth Endpoint Studio"
        echo "  --build       Build for current platform"
        echo "  --build-all   Build for macOS + Windows"
        echo "  --build-mac   Build for macOS only"
        echo "  --build-win   Build for Windows only"
        echo "  --clean       Clean and reinstall all dependencies"
        echo "  --help        Show this help message"
        echo ""
        echo "Note: Cross-compilation from macOS to Windows works."
        echo "      Cross-compilation from Windows to macOS does NOT work."
        echo ""
        ;;
    *)
        check_dependencies
        setup_python_venv
        setup_webapp
        start_app
        ;;
esac
