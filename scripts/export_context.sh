#!/bin/sh
# Collects what Hermes (on the Spark, no display, cannot run the app) needs to see about a failure on this Mac:
# the live release, the agent/browser config keys, and the recent daemon log. Prints it and copies it to the clipboard.
#   scripts/export_context.sh [LOG_LINES]      default 80
# Review it before pasting: the log can contain what you said and page text. Never commit the output.
N="${1:-80}"
APP="$HOME/Library/Application Support/VoiceControl"
cd "$(dirname "$0")/.."
OUT="$(
  echo "== when =="; date
  echo "== live release =="; readlink "$APP/current" 2>/dev/null || echo "none"
  echo "== app running =="; pgrep -fl "Voice Control.app/Contents/MacOS/VoiceControl" || echo "no"
  echo "== model server through the tunnel =="; curl -s -o /dev/null -w '%{http_code}\n' -m 4 localhost:8000/health || echo "unreachable"
  echo "== git =="; git log --oneline -3; git status --short | head -10
  echo "== config keys =="; grep -nE '^(agent|browser|stt):|^  (backend|model):' config.yaml | head -12
  echo "== daemon.log (last $N lines, noise filtered) =="
  grep -vE 'LiteLLM|OpenTelemetry|^\|' "$APP/data/daemon.log" 2>/dev/null | tail -n "$N"
)"
printf '%s\n' "$OUT"
printf '%s\n' "$OUT" | pbcopy 2>/dev/null && echo "(copied to the clipboard)" >&2
