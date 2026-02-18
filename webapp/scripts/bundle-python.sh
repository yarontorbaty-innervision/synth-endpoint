#!/bin/bash
# =============================================================================
# Bundle Standalone Python for Synth Endpoint Studio
# =============================================================================
# Downloads python-build-standalone and installs required packages.
# This creates a self-contained Python environment for distribution.
# =============================================================================

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WEBAPP_DIR="$(dirname "$SCRIPT_DIR")"
PYTHON_DIR="$WEBAPP_DIR/python-bundle"

# Python version to bundle
PYTHON_VERSION="3.11.7"

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

echo -e "${YELLOW}🐍 Bundling Standalone Python${NC}"
echo "   Version: $PYTHON_VERSION"
echo "   Target: $PYTHON_DIR"
echo ""

# Detect platform
IS_WIN=false
if [[ "$OSTYPE" == "darwin"* ]]; then
    if [[ $(uname -m) == "arm64" ]]; then
        PLATFORM="aarch64-apple-darwin"
        TRIPLE="aarch64-apple-darwin"
    else
        PLATFORM="x86_64-apple-darwin"
        TRIPLE="x86_64-apple-darwin"
    fi
elif [[ "$OSTYPE" == "linux"* ]]; then
    PLATFORM="x86_64-unknown-linux-gnu"
    TRIPLE="x86_64-unknown-linux-gnu"
elif [[ "$OSTYPE" == "msys" ]] || [[ "$OSTYPE" == "cygwin" ]] || [[ "$OSTYPE" == "win32" ]]; then
    PLATFORM="x86_64-pc-windows-msvc-shared"
    TRIPLE="x86_64-pc-windows-msvc-shared"
    IS_WIN=true
else
    echo -e "${RED}❌ Unsupported platform: $OSTYPE${NC}"
    exit 1
fi

echo "   Platform: $PLATFORM"

# Clean existing bundle
if [ -d "$PYTHON_DIR" ]; then
    echo "   Removing existing bundle..."
    rm -rf "$PYTHON_DIR"
fi

mkdir -p "$PYTHON_DIR"

# Download URL for python-build-standalone
# https://github.com/indygreg/python-build-standalone/releases
DOWNLOAD_URL="https://github.com/indygreg/python-build-standalone/releases/download/20240107/cpython-${PYTHON_VERSION}+20240107-${TRIPLE}-install_only.tar.gz"

echo ""
echo -e "${YELLOW}📥 Downloading Python standalone...${NC}"
echo "   URL: $DOWNLOAD_URL"

TARBALL="$PYTHON_DIR/python.tar.gz"
curl -L -o "$TARBALL" "$DOWNLOAD_URL"

echo ""
echo -e "${YELLOW}📦 Extracting...${NC}"
tar -xzf "$TARBALL" -C "$PYTHON_DIR"
rm "$TARBALL"

# The extracted structure is python/bin/python3 (Unix) or python/python.exe (Windows)
if [ "$IS_WIN" = true ]; then
    PYTHON_BIN="$PYTHON_DIR/python/python.exe"
else
    PYTHON_BIN="$PYTHON_DIR/python/bin/python3"
fi

if [ ! -f "$PYTHON_BIN" ]; then
    echo -e "${RED}❌ Python binary not found at $PYTHON_BIN${NC}"
    exit 1
fi

echo -e "   ${GREEN}✓${NC} Python extracted: $PYTHON_BIN"

# Verify Python works
echo ""
echo -e "${YELLOW}🔍 Verifying Python...${NC}"
"$PYTHON_BIN" --version

# Install pip packages
echo ""
echo -e "${YELLOW}📦 Installing dependencies...${NC}"

# Core packages needed for analyzer CLI and session generation
CORE_PACKAGES="click pydantic pyyaml httpx pillow python-dotenv"

# Video/image processing (lighter alternatives to full ML stack)
MEDIA_PACKAGES="opencv-python-headless numpy imageio imageio-ffmpeg"

# OS control for orchestrator
CONTROL_PACKAGES="pyautogui pynput"

# Build tools for creating standalone executables
BUILD_PACKAGES="pyinstaller"

# Platform-specific packages
if [[ "$OSTYPE" == "darwin"* ]]; then
    PLATFORM_PACKAGES="pyobjc-framework-Quartz"
elif [ "$IS_WIN" = true ]; then
    # Windows: pywin32 for automation support
    PLATFORM_PACKAGES="pywin32"
else
    PLATFORM_PACKAGES=""
fi

"$PYTHON_BIN" -m pip install --upgrade pip --quiet
"$PYTHON_BIN" -m pip install $CORE_PACKAGES --quiet
echo -e "   ${GREEN}✓${NC} Core: $CORE_PACKAGES"

"$PYTHON_BIN" -m pip install $MEDIA_PACKAGES --quiet
echo -e "   ${GREEN}✓${NC} Media: $MEDIA_PACKAGES"

"$PYTHON_BIN" -m pip install $CONTROL_PACKAGES --quiet
echo -e "   ${GREEN}✓${NC} Control: $CONTROL_PACKAGES"

if [ -n "$PLATFORM_PACKAGES" ]; then
    "$PYTHON_BIN" -m pip install $PLATFORM_PACKAGES --quiet
    echo -e "   ${GREEN}✓${NC} Platform: $PLATFORM_PACKAGES"
fi

"$PYTHON_BIN" -m pip install $BUILD_PACKAGES --quiet
echo -e "   ${GREEN}✓${NC} Build: $BUILD_PACKAGES"

# Verify packages
echo ""
echo -e "${YELLOW}🔍 Verifying packages...${NC}"
"$PYTHON_BIN" -c "
import click
import pydantic
import yaml
import httpx
from PIL import Image
import cv2
import numpy
import pyautogui
print('All packages OK')
"

# Create a wrapper script
if [ "$IS_WIN" = true ]; then
    WRAPPER="$PYTHON_DIR/python/run-orchestrator.bat"
    cat > "$WRAPPER" << 'EOF'
@echo off
REM Orchestrator launcher - uses bundled Python
set SCRIPT_DIR=%~dp0
"%SCRIPT_DIR%python.exe" %*
EOF
else
    WRAPPER="$PYTHON_DIR/python/run-orchestrator.sh"
    cat > "$WRAPPER" << 'EOF'
#!/bin/bash
# Orchestrator launcher - uses bundled Python
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="$SCRIPT_DIR/bin/python3"
exec "$PYTHON" "$@"
EOF
    chmod +x "$WRAPPER"
fi

# Calculate size
SIZE=$(du -sh "$PYTHON_DIR" | cut -f1)

echo ""
echo -e "${GREEN}✅ Python bundle complete!${NC}"
echo "   Location: $PYTHON_DIR"
echo "   Size: $SIZE"
echo ""
if [ "$IS_WIN" = true ]; then
    echo "   To use in Electron (Windows):"
    echo "   const pythonPath = path.join(process.resourcesPath, 'python', 'python.exe');"
else
    echo "   To use in Electron (macOS/Linux):"
    echo "   const pythonPath = path.join(process.resourcesPath, 'python', 'bin', 'python3');"
fi
