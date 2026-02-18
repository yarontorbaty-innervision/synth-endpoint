#!/bin/bash
# =============================================================================
# Bundle Standalone Node.js for Synth Endpoint Studio
# =============================================================================
# Downloads Node.js and pre-installs electron + electron-builder.
# This allows the packaged app to generate and package new Electron apps.
# =============================================================================

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WEBAPP_DIR="$(dirname "$SCRIPT_DIR")"
NODE_DIR="$WEBAPP_DIR/node-bundle"

# Node.js version to bundle
NODE_VERSION="20.11.0"

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

echo -e "${YELLOW}📦 Bundling Standalone Node.js${NC}"
echo "   Version: $NODE_VERSION"
echo "   Target: $NODE_DIR"
echo ""

# Detect platform
IS_WIN=false
if [[ "$OSTYPE" == "darwin"* ]]; then
    if [[ $(uname -m) == "arm64" ]]; then
        PLATFORM="darwin-arm64"
    else
        PLATFORM="darwin-x64"
    fi
elif [[ "$OSTYPE" == "linux"* ]]; then
    PLATFORM="linux-x64"
elif [[ "$OSTYPE" == "msys" ]] || [[ "$OSTYPE" == "cygwin" ]] || [[ "$OSTYPE" == "win32" ]]; then
    PLATFORM="win-x64"
    IS_WIN=true
else
    echo -e "${RED}❌ Unsupported platform: $OSTYPE${NC}"
    exit 1
fi

echo "   Platform: $PLATFORM"

# Clean existing bundle
if [ -d "$NODE_DIR" ]; then
    echo "   Removing existing bundle..."
    rm -rf "$NODE_DIR"
fi

mkdir -p "$NODE_DIR"

# Download Node.js (Windows uses .zip, others use .tar.gz)
if [ "$IS_WIN" = true ]; then
    DOWNLOAD_URL="https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-${PLATFORM}.zip"
    ARCHIVE="$NODE_DIR/node.zip"
else
    DOWNLOAD_URL="https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-${PLATFORM}.tar.gz"
    ARCHIVE="$NODE_DIR/node.tar.gz"
fi

echo ""
echo -e "${YELLOW}📥 Downloading Node.js...${NC}"
echo "   URL: $DOWNLOAD_URL"

curl -L -o "$ARCHIVE" "$DOWNLOAD_URL"

echo ""
echo -e "${YELLOW}📦 Extracting...${NC}"
if [ "$IS_WIN" = true ]; then
    unzip -q "$ARCHIVE" -d "$NODE_DIR"
else
    tar -xzf "$ARCHIVE" -C "$NODE_DIR"
fi
rm "$ARCHIVE"

# Rename to simpler path
mv "$NODE_DIR/node-v${NODE_VERSION}-${PLATFORM}" "$NODE_DIR/node"

# Set binary paths based on platform
if [ "$IS_WIN" = true ]; then
    NODE_BIN="$NODE_DIR/node/node.exe"
    NPM_BIN="$NODE_DIR/node/npm.cmd"
else
    NODE_BIN="$NODE_DIR/node/bin/node"
    NPM_BIN="$NODE_DIR/node/bin/npm"
fi

if [ ! -f "$NODE_BIN" ]; then
    echo -e "${RED}❌ Node binary not found at $NODE_BIN${NC}"
    exit 1
fi

echo -e "   ${GREEN}✓${NC} Node extracted: $NODE_BIN"

# Verify Node works
echo ""
echo -e "${YELLOW}🔍 Verifying Node.js...${NC}"
"$NODE_BIN" --version
"$NPM_BIN" --version

# Create a template app with pre-installed dependencies
echo ""
echo -e "${YELLOW}📦 Creating app template with pre-installed dependencies...${NC}"

TEMPLATE_DIR="$NODE_DIR/app-template"
mkdir -p "$TEMPLATE_DIR"

# Create minimal package.json
cat > "$TEMPLATE_DIR/package.json" << 'EOF'
{
  "name": "synth-generated-app",
  "version": "1.0.0",
  "main": "main.js",
  "dependencies": {
    "electron": "^28.0.0"
  },
  "devDependencies": {
    "electron-builder": "^24.0.0"
  },
  "scripts": {
    "start": "electron .",
    "build": "electron-builder",
    "build:mac": "electron-builder --mac",
    "build:win": "electron-builder --win"
  }
}
EOF

# Install dependencies
echo "   Installing electron and electron-builder..."
cd "$TEMPLATE_DIR"
"$NPM_BIN" install --prefer-offline 2>&1 | head -20

echo -e "   ${GREEN}✓${NC} Dependencies installed"

# Verify electron is installed
if [ -d "$TEMPLATE_DIR/node_modules/electron" ]; then
    echo -e "   ${GREEN}✓${NC} electron installed"
else
    echo -e "${RED}❌ electron not found${NC}"
fi

if [ -d "$TEMPLATE_DIR/node_modules/electron-builder" ]; then
    echo -e "   ${GREEN}✓${NC} electron-builder installed"
else
    echo -e "${RED}❌ electron-builder not found${NC}"
fi

# Calculate sizes
NODE_SIZE=$(du -sh "$NODE_DIR/node" | cut -f1)
TEMPLATE_SIZE=$(du -sh "$TEMPLATE_DIR" | cut -f1)
TOTAL_SIZE=$(du -sh "$NODE_DIR" | cut -f1)

echo ""
echo -e "${GREEN}✅ Node.js bundle complete!${NC}"
echo "   Location: $NODE_DIR"
echo "   Node.js: $NODE_SIZE"
echo "   Template: $TEMPLATE_SIZE"
echo "   Total: $TOTAL_SIZE"
echo ""
if [ "$IS_WIN" = true ]; then
    echo "   To use in Electron (Windows):"
    echo "   const nodePath = path.join(process.resourcesPath, 'node', 'node.exe');"
    echo "   const npmPath = path.join(process.resourcesPath, 'node', 'npm.cmd');"
else
    echo "   To use in Electron (macOS/Linux):"
    echo "   const nodePath = path.join(process.resourcesPath, 'node', 'bin', 'node');"
    echo "   const npmPath = path.join(process.resourcesPath, 'node', 'bin', 'npm');"
fi
