#!/bin/sh
# Deploy the working copy to the live Voice Control app with a chosen agent backend.
#
#   scripts/deploy.sh full [--no-quit] [--reset-permissions]
#                                           THE ONE COMMAND, end to end: signing cert (create/trust if needed) -> quit the app
#                                           gracefully -> clear stale Accessibility/Input Monitoring entries (automatically when
#                                           the signing identity was just fixed; --reset-permissions forces it for a stuck
#                                           "Allow Voice Control" warning) -> model server + tunnel if needed -> preflight ->
#                                           config + release (v1, v2, ...) -> open the app. --no-quit refuses to run if the app is open.
#   scripts/deploy.sh reset-permissions     just clear those entries (app must be closed)
#   scripts/deploy.sh check                 read-only preflight: changes nothing
#   scripts/deploy.sh adk    ["note"]       release with agent.backend=adk + browser.backend=playwright
#   scripts/deploy.sh claude ["note"]       release with agent.backend=claude (the way back; browser.backend untouched)
#   scripts/deploy.sh rollback              point the app at the previous release (no code change)
#
# 'full' starts the Spark model container (docker start, idempotent) and the SSH tunnel only when localhost:8000 is not
# already answering. It never starts a second model server, never touches Phoenix (the app starts its own), never kills
# a process, and never overwrites config.yaml. It edits exactly the keys named above, in place, and keeps config.yaml.bak.
# It refuses to run while Voice Control is open. Quit the app first.
set -e
SRC="$(cd "$(dirname "$0")/.." && pwd)"
CFG="${DEPLOY_CONFIG:-$SRC/config.yaml}"          # override only for testing
BASE="$HOME/Library/Application Support/VoiceControl"
CMD="${1:-check}"
NOTE="${2:-}"

fail() { echo "FAIL: $1" >&2; exit 1; }
ok()   { echo "ok:   $1"; }

app_running() { pgrep -f "Voice Control.app/Contents/MacOS/VoiceControl" > /dev/null; }

preflight() {  # backend [--skip-app-check]   (full quits the app itself, right before the release)
  if [ "$2" != "--skip-app-check" ]; then
    app_running && fail "Voice Control is running. Quit it first."
    ok "app is not running"
  fi
  security find-identity -v -p codesigning | grep -q "Voice Control Local Signing" || fail "no 'Voice Control Local Signing' certificate: every deploy would reset the app's Accessibility / Input Monitoring grants. Run once: scripts/setup_signing.sh"
  ok "signing certificate present"
  [ -f "$CFG" ] || fail "no $CFG"
  [ -f "$SRC/.env" ] || [ -f "$BASE/.env" ] || fail "no .env (release.sh needs one)"
  if [ "$1" = adk ]; then
    code=$(curl -s -m 5 -o /dev/null -w '%{http_code}' http://localhost:8000/health || true)
    [ "$code" = 200 ] || fail "model server not answering at localhost:8000 (got '$code'). Start the Spark Launcher / 'ssh spark docker start qwen4-35b-vllm' and the tunnel 'ssh -N -L 8000:127.0.0.1:8000 spark'."
    ok "model server answers at localhost:8000"
  fi
  (cd "$SRC" && uv run pytest tests -q -x > /dev/null 2>&1) || fail "tests/ do not pass (run: uv run pytest tests -q)"
  ok "tests/ pass"
  [ -n "$(git -C "$SRC" status --porcelain --untracked-files=no)" ] && echo "warn: uncommitted changes will be released as they are"
  return 0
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

healthy() { [ "$(curl -s -m 5 -o /dev/null -w '%{http_code}' http://localhost:8000/health || true)" = 200 ]; }

ensure_model() {
  if healthy; then ok "model server already answers at localhost:8000"; return 0; fi
  if lsof -iTCP:8000 -sTCP:LISTEN > /dev/null 2>&1; then
    echo "something listens on localhost:8000 but /health is not 200 (tunnel up, container down?). Starting the container..."
  fi
  echo "starting model container on the Spark..."
  ssh -o BatchMode=yes -o ConnectTimeout=10 spark docker start qwen4-35b-vllm > /dev/null || fail "could not reach the Spark / start qwen4-35b-vllm"
  if ! lsof -iTCP:8000 -sTCP:LISTEN > /dev/null 2>&1; then
    echo "opening tunnel localhost:8000 -> spark:8000..."
    nohup ssh -N -o ExitOnForwardFailure=yes -L 8000:127.0.0.1:8000 spark > "${TMPDIR:-/tmp}/deploy-tunnel.log" 2>&1 &
  fi
  i=0
  while ! healthy; do
    i=$((i+1)); [ $i -gt 60 ] && fail "model server not healthy after 3 minutes"
    sleep 3
  done
  ok "model server healthy"
}

reset_permissions() {
  tccutil reset Accessibility com.siddharth.voicecontrol > /dev/null
  tccutil reset ListenEvent com.siddharth.voicecontrol > /dev/null
  ok "cleared Accessibility and Input Monitoring entries; allow them again when the app asks"
}

quit_app() {
  app_running || return 0
  [ "$1" = "--quit-app" ] || fail "Voice Control is running. Quit it first, or pass --quit-app to quit it gracefully."
  echo "quitting Voice Control..."
  osascript -e 'tell application "Voice Control" to quit' > /dev/null 2>&1 || true
  i=0; while app_running; do i=$((i+1)); [ $i -gt 20 ] && fail "Voice Control did not quit"; sleep 1; done
  ok "app quit"
}

APP="$HOME/Applications/Voice Control.app"

# Does the installed app carry a different signing identity than the one we build with now? Then its old grants are useless.
needs_permission_reset() {
  [ -d "$APP" ] || return 1
  codesign -dvv "$APP" 2>&1 | grep -q "Authority=Voice Control Local Signing" && return 1
  return 0
}

# config + release. Retries once if the app got reopened in the meantime (release.sh exits 3 when it is running).
do_release() {  # backend note quit-flag
  cp "$CFG" "$CFG.bak"
  set_key "$CFG" agent backend "$1"
  [ "$1" = adk ] && set_key "$CFG" browser backend playwright
  echo "config: agent.backend=$1$([ "$1" = adk ] && echo ', browser.backend=playwright')  (previous file: $CFG.bak)"
  rc=0; "$SRC/scripts/release.sh" "$2" || rc=$?
  if [ $rc -eq 3 ] && [ "$3" = --quit-app ]; then
    echo "the app was reopened during the deploy; quitting it again and retrying once"
    quit_app --quit-app
    "$SRC/scripts/release.sh" "$2"
  elif [ $rc -ne 0 ]; then
    exit $rc
  fi
}

case "$CMD" in
  full)
    shift; QUIT=--quit-app; FORCE_RESET=""
    for a in "$@"; do case "$a" in --no-quit) QUIT="" ;; --reset-permissions) FORCE_RESET=1 ;; esac; done
    # Reset or not is decided here, no flag needed: reset only when the installed app was signed with a different
    # identity than the one it is about to get (first time, or after the certificate was fixed). Otherwise grants are kept.
    RESET="$FORCE_RESET"
    security find-identity -v -p codesigning | grep -q "Voice Control Local Signing" || RESET=1
    needs_permission_reset && RESET=1
    "$SRC/scripts/setup_signing.sh"
    ensure_model
    preflight adk --skip-app-check          # slow checks (tests) first, so the app is closed only right before the release
    quit_app "$QUIT"
    if [ -n "$RESET" ]; then reset_permissions; else ok "keeping existing Accessibility / Input Monitoring grants"; fi
    do_release adk "deploy.sh full" "$QUIT"
    open "$APP"
    echo
    echo "Voice Control is open. Allow Accessibility / Input Monitoring if asked, then test: dictation, Ctrl+F10 (agent), approval Deny/Approve, Esc mid-turn."
    ;;
  reset-permissions)
    app_running && fail "Voice Control is running. Quit it first."
    reset_permissions
    ;;
  check)
    preflight adk
    echo "preflight passed for 'adk'"
    ;;
  adk|claude)
    preflight "$CMD"
    do_release "$CMD" "${NOTE:-deploy.sh $CMD}" ""
    echo
    echo "Next: open Voice Control, press Ctrl+F10. Roll back with: scripts/deploy.sh claude   (or: scripts/deploy.sh rollback)"
    ;;
  rollback)
    app_running && fail "Voice Control is running. Quit it first."
    PREV=$(ls -1dt "$BASE"/releases/* | sed -n 2p)
    [ -n "$PREV" ] || fail "no previous release to roll back to"
    echo "rolling back to $PREV"
    "$SRC/scripts/build_app.sh" "$PREV"
    ln -sfn "$PREV" "$BASE/current"
    echo "$(date +%Y%m%d-%H%M%S)  rollback to $(basename "$PREV")" >> "$BASE/RELEASES.log"
    echo "Open Voice Control again."
    ;;
  *) echo "usage: scripts/deploy.sh full [--no-quit] [--reset-permissions] | reset-permissions | check | adk [note] | claude [note] | rollback" >&2; exit 2 ;;
esac
