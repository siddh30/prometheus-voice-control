#!/bin/sh
# Deploy the working copy to the live Voice Control app (agent.backend=adk; browser.backend as set in config.yaml, default chrome = your real Chrome, no prompts).
#
#   scripts/deploy.sh             the whole thing, end to end:
#                                 signing certificate (create/trust if needed) -> model server + tunnel if needed
#                                 -> tests -> quit the app -> clear Accessibility/Input Monitoring grants ONLY if the
#                                 signing identity changed -> config + release (v1, v2, ...) -> open the app
#   scripts/deploy.sh rollback    point the app at the previous release (no code change)
#
# It always quits Voice Control gracefully first. It edits only agent.backend and browser.backend in config.yaml (a copy is
# kept as config.yaml.bak), never overwrites the file, never kills a process, never starts a second model server and never
# touches Phoenix (the app starts its own).
set -e
SRC="$(cd "$(dirname "$0")/.." && pwd)"
CFG="$SRC/config.yaml"
BASE="$HOME/Library/Application Support/VoiceControl"
APP="$HOME/Applications/Voice Control.app"
ID="Voice Control Local Signing"

fail() { echo "FAIL: $1" >&2; exit 1; }
ok()   { echo "ok:   $1"; }
app_running() { pgrep -f "Voice Control.app/Contents/MacOS/VoiceControl" > /dev/null; }
healthy() { [ "$(curl -s -m 5 -o /dev/null -w '%{http_code}' http://localhost:8000/health || true)" = 200 ]; }

quit_app() {
  app_running || return 0
  echo "quitting Voice Control..."
  osascript -e 'tell application "Voice Control" to quit' > /dev/null 2>&1 || true
  i=0; while app_running; do i=$((i+1)); [ $i -gt 20 ] && fail "Voice Control did not quit"; sleep 1; done
  ok "app quit"
}

ensure_model() {
  if healthy; then ok "model server answers at localhost:8000"; return 0; fi
  echo "model server not answering; starting the container on the Spark..."
  ssh -o BatchMode=yes -o ConnectTimeout=10 spark docker start qwen4-35b-vllm > /dev/null || fail "could not reach the Spark / start qwen4-35b-vllm"
  if ! lsof -iTCP:8000 -sTCP:LISTEN > /dev/null 2>&1; then
    # A background tunnel that survives network changes and picks LAN at home, Tailscale away.
    echo "installing the Spark tunnel (localhost:8000 -> spark:8000)..."
    "$SRC/scripts/spark_tunnel.sh" install
  fi
  i=0
  while ! healthy; do
    i=$((i+1)); [ $i -gt 60 ] && fail "model server not healthy after 3 minutes"
    sleep 3
  done
  ok "model server healthy"
}

# Set one key inside its top-level section, keeping comments and everything else.
set_key() {  # file section key value
  python3 - "$@" <<'PY'
import re, sys
path, section, key, value = sys.argv[1:5]
lines = open(path).read().split("\n")
start = next((i for i, l in enumerate(lines) if re.match(rf"^{section}:\s*(#.*)?$", l)), None)
if start is None:
    if lines and lines[-1] == "": lines.pop()
    lines += ["", f"{section}:", f"  {key}: {value}", ""]
else:
    end = next((i for i in range(start + 1, len(lines)) if lines[i] and not lines[i][0] in " #\t"), len(lines))
    pat = re.compile(rf"^(  {key}:\s*)(\S+)(.*)$")
    for i in range(start + 1, end):
        m = pat.match(lines[i])
        if m:
            lines[i] = f"{m.group(1)}{value}{m.group(3)}"; break
    else:
        lines.insert(start + 1, f"  {key}: {value}")
open(path, "w").write("\n".join(lines))
PY
}

case "${1:-deploy}" in
  deploy)
    # Reset the app's permission grants only if the installed app was signed with a different identity than it is about to get.
    RESET=""
    security find-identity -v -p codesigning | grep -q "$ID" || RESET=1
    if [ -d "$APP" ] && ! codesign -dvv "$APP" 2>&1 | grep -q "Authority=$ID"; then RESET=1; fi
    "$SRC/scripts/setup_signing.sh"
    ensure_model
    [ -f "$CFG" ] || fail "no $CFG"
    [ -f "$SRC/.env" ] || [ -f "$BASE/.env" ] || fail "no .env (release.sh needs one)"
    (cd "$SRC" && uv run pytest tests -q -x > /dev/null 2>&1) || fail "tests/ do not pass (run: uv run pytest tests -q)"
    ok "tests/ pass"
    [ -n "$(git -C "$SRC" status --porcelain --untracked-files=no)" ] && echo "warn: uncommitted changes will be released as they are"
    quit_app                                  # slow checks first, so the app is closed only right before the release
    if [ -n "$RESET" ]; then
      tccutil reset Accessibility com.siddharth.voicecontrol > /dev/null
      tccutil reset ListenEvent com.siddharth.voicecontrol > /dev/null
      ok "signing identity changed: cleared Accessibility and Input Monitoring entries (allow them again when asked)"
    else
      ok "keeping existing Accessibility / Input Monitoring grants"
    fi
    cp "$CFG" "$CFG.bak"
    set_key "$CFG" agent backend adk
    # config.yaml is the same on every Mac and already says what to use (chrome = your real Chrome via AppleScript, which
    # never shows the "Allow remote debugging?" dialog). Keep whatever it says; only fill in "chrome" when nothing is set.
    # Google shows Playwright's separate Chromium a robot check, so playwright is never the default.
    BROWSER=$(awk '/^browser:/{b=1;next} b&&/^[^ #]/{b=0} b&&/^  backend:/{print $2; exit}' "$CFG")
    case "$BROWSER" in auto|chrome|devtools|playwright) ;; *) BROWSER=chrome; set_key "$CFG" browser backend chrome ;; esac
    echo "config: agent.backend=adk, browser.backend=$BROWSER  (previous file: $CFG.bak)"
    rc=0; "$SRC/scripts/release.sh" "deploy.sh" || rc=$?
    if [ $rc -eq 3 ]; then                    # release.sh exits 3 when the app is running: it was reopened meanwhile
      echo "the app was reopened during the deploy; quitting it again and retrying once"
      quit_app
      "$SRC/scripts/release.sh" "deploy.sh"
    elif [ $rc -ne 0 ]; then
      exit $rc
    fi
    if [ "$BROWSER" = playwright ]; then
      # Only the playwright backend needs its own Chromium, matching the release's Playwright version.
      "$BASE/current/.venv/bin/python" -m playwright install chromium > /dev/null || fail "could not download Playwright's Chromium"
      ok "Playwright Chromium present"
    fi
    open "$APP"
    echo
    echo "Voice Control is open. Allow Accessibility / Input Monitoring if asked, then test: dictation, Ctrl+F10 (agent), approval Deny/Approve, Esc mid-turn."
    echo "Roll back with: scripts/deploy.sh rollback"
    ;;
  rollback)
    quit_app
    PREV=$(ls -1dt "$BASE"/releases/* | sed -n 2p)
    [ -n "$PREV" ] || fail "no previous release to roll back to"
    echo "rolling back to $PREV"
    "$SRC/scripts/build_app.sh" "$PREV"
    ln -sfn "$PREV" "$BASE/current"
    echo "$(date +%Y%m%d-%H%M%S)  rollback to $(basename "$PREV")" >> "$BASE/RELEASES.log"
    open "$APP"
    ;;
  *) echo "usage: scripts/deploy.sh [rollback]" >&2; exit 2 ;;
esac
