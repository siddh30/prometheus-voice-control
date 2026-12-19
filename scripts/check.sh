#!/usr/bin/env bash
# Pre-push check script for prometheus-voice-control
# Run before every push. Exits non-zero if any check fails.
set -uo pipefail
cd "$(dirname "$0")/.."

FAILED=0

echo "=== 1. py_compile all source files ==="
if uv run python -m py_compile $(find src -name '*.py') scripts/*.py 2>&1; then
    echo "PASS"
else
    echo "FAIL"; FAILED=1
fi

echo ""
echo "=== 2. Import every module ==="
if uv run python - <<'EOF'
import sys
sys.path.insert(0, 'src')
from voicectl.agents.google_adk_agent import PrometheusBrowserAgent
from voicectl.agents.slot_router import SlotRouter
from voicectl.agents.browser import default_browser, PlaywrightBrowser
from voicectl.telemetry.phoenix_tracer import setup_phoenix_tracing
print("All imports OK")
EOF
then
    echo "PASS"
else
    echo "FAIL"; FAILED=1
fi

echo ""
echo "=== 3. Run phase3 tests ==="
if uv run python scripts/test_phase3.py; then
    echo "PASS"
else
    echo "FAIL (exit $?)"; FAILED=1
fi

echo ""
if [ "$FAILED" -eq 0 ]; then
    echo "=== ALL CHECKS PASSED ==="
else
    echo "=== CHECKS FAILED ==="
fi
exit $FAILED