#!/bin/bash
# Install dependencies for Prometheus Voice Control using uv
# This script should be run on the Mac after pulling the code

set -e

echo "🚀 Installing Prometheus Voice Control dependencies..."
echo ""

# Check if uv is installed
if ! command -v uv &> /dev/null; then
    echo "❌ uv is not installed. Please install it first:"
    echo "   curl -LsSf https://astral.sh/uv/install.sh | sh"
    exit 1
fi

echo "✅ uv found: $(uv --version)"
echo ""

# Sync dependencies
echo "📦 Syncing Python dependencies with uv..."
uv sync

echo ""
echo "✅ Python dependencies installed successfully!"
echo ""

# Check if Node.js and npm are installed
if command -v node &> /dev/null && command -v npm &> /dev/null; then
    echo "✅ Node.js found: $(node --version)"
    echo "✅ npm found: $(npm --version)"
    echo ""

    # Install Playwright MCP
    echo "🎭 Installing Playwright MCP..."
    npm install -g @playwright/mcp

    echo ""
    echo "✅ Playwright MCP installed successfully!"
else
    echo "⚠️  Node.js or npm not found. Please install them to use browser automation."
    echo "   Visit: https://nodejs.org/"
fi

echo ""
echo "🎉 Installation complete!"
echo ""
echo "Next steps:"
echo "1. Set up the tunnel to the Spark (LAN at home, Tailscale away): scripts/spark_tunnel.sh install"
echo "2. Start Phoenix: ./scripts/phoenix.sh"
echo "3. Run tests: python scripts/test_phase3.py"