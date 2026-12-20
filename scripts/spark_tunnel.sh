#!/bin/sh
# Keep localhost:8000 on this Mac forwarded to the model server (vLLM) on the Spark, over the fastest route available.
#
#   scripts/spark_tunnel.sh install     run it in the background now and at every login (a LaunchAgent);
#                                       re-run after changing this script (it installs a copy)
#   scripts/spark_tunnel.sh uninstall   stop it and remove the LaunchAgent
#   scripts/spark_tunnel.sh status      which route the tunnel uses and whether the model answers
#   scripts/spark_tunnel.sh run         run in the foreground (what the LaunchAgent runs)
#
# The app always calls http://localhost:8000/v1. Which network carries it is decided by the "spark" entry in
# ~/.ssh/config: its Match rules give the LAN name when the Spark answers on the home Wi-Fi, and the Tailscale name
# otherwise (see the spark-launcher repo's ssh-config). This script asks ssh which name it would use right now
# (`ssh -G spark`), so no host names or addresses live in this public repo.
#
# Why a tunnel and not a direct URL: vLLM on the Spark listens on 127.0.0.1:8000 only.
# Why a watcher: a tunnel opened on one network dies when the Mac changes networks, and one opened over Tailscale
# would stay on Tailscale after you get home. Every CHECK_S seconds the watcher re-asks ssh for the route and, if it
# changed (or the tunnel died), reconnects on the new one. Dead links are noticed by ssh keepalives within ~15 s.
set -u
LABEL="com.voicectl.spark-tunnel"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/spark-tunnel.log"
PORT="${SPARK_TUNNEL_PORT:-8000}"
CHECK_S="${SPARK_TUNNEL_CHECK_S:-20}"
# launchd may not read files under ~/Desktop or ~/Documents (macOS privacy), so install runs a copy kept here.
INSTALLED="$HOME/Library/Application Support/VoiceControl/spark_tunnel.sh"

route() { /usr/bin/ssh -G spark 2>/dev/null | awk '$1 == "hostname" { print $2; exit }'; }
healthy() { [ "$(curl -s -m 4 -o /dev/null -w '%{http_code}' "http://localhost:$PORT/health" || true)" = 200 ]; }
say() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*"; }

run() {
  pid=""; current=""
  trap '[ -n "$pid" ] && kill "$pid" 2>/dev/null; exit 0' INT TERM
  while :; do
    want="$(route)"
    if [ -n "$pid" ] && ! kill -0 "$pid" 2>/dev/null; then
      say "tunnel via $current dropped"; pid=""
    fi
    if [ -n "$pid" ] && [ "$want" != "$current" ]; then
      say "route changed: $current -> $want; reconnecting"
      kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null; pid=""
    fi
    if [ -z "$pid" ]; then
      if /usr/sbin/lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
        say "port $PORT is already taken by another process (an old manual tunnel?); waiting"
      else
        current="$want"
        /usr/bin/ssh -N -o BatchMode=yes -o ExitOnForwardFailure=yes -o ConnectTimeout=8 \
          -o ServerAliveInterval=5 -o ServerAliveCountMax=3 \
          -L "127.0.0.1:$PORT:127.0.0.1:8000" spark &
        pid=$!
        say "tunnel up via $current (pid $pid)"
      fi
    fi
    sleep "$CHECK_S" & wait $!
  done
}

install() {
  mkdir -p "$(dirname "$PLIST")" "$(dirname "$LOG")" "$(dirname "$INSTALLED")"
  cp "$0" "$INSTALLED" && chmod +x "$INSTALLED"
  cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>/bin/sh</string><string>$INSTALLED</string><string>run</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict></plist>
PL
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$PLIST"
  echo "installed: $LABEL (log: $LOG)"
  i=0; while ! healthy; do i=$((i+1)); [ $i -gt 10 ] && { echo "not answering yet; check: $0 status"; return 0; }; sleep 1; done
  echo "ok: model answers at localhost:$PORT via $(route)"
}

uninstall() {
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  rm -f "$PLIST" "$INSTALLED"
  echo "removed $LABEL"
}

status() {
  if launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1; then echo "agent:  running ($LABEL)"; else echo "agent:  not installed"; fi
  echo "route:  $(route)"
  if healthy; then echo "model:  answers at localhost:$PORT"; else echo "model:  NOT answering at localhost:$PORT"; fi
  [ -f "$LOG" ] && { echo "log:    $LOG"; tail -n 3 "$LOG" | sed 's/^/        /'; }
}

case "${1:-status}" in
  run) run ;;
  install) install ;;
  uninstall) uninstall ;;
  status) status ;;
  *) echo "usage: $0 install|uninstall|status|run" >&2; exit 2 ;;
esac
