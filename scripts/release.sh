#!/bin/sh
# Freeze the current code as THE version you use (the "stable" profile). Run only when a change is ready for you:
#   scripts/release.sh "what changed"
#
# Why: your app runs from a snapshot, so in-progress edits and test runs here can never change it under you.
# Releases:  ~/Library/Application Support/VoiceControl/releases/v1, v2, v3 ...   (last 5 kept; "current" points at the live one)
# Your data: ~/Library/Application Support/VoiceControl/data/             (memory, voice cache, logs: survives every release)
# Roll back: point "current" at an older release and rebuild:  scripts/build_app.sh "<that release folder>"
set -e
SRC="$(cd "$(dirname "$0")/.." && pwd)"

# Never replace the app while it is open: you may be mid-conversation. (Override only with --force.)
if pgrep -f "Voice Control.app/Contents/MacOS/VoiceControl" > /dev/null && [ "$2" != "--force" ]; then
  echo "Voice Control is running. Quit it first (or pass --force as the 2nd argument), then run the release again." >&2
  exit 3
fi
[ "$VOICECTL_RELEASE_CHECK_ONLY" = "1" ] && { echo "guard ok"; exit 0; }
BASE="$HOME/Library/Application Support/VoiceControl"
TS="$(date +%Y%m%d-%H%M%S)"
# The version IS the git commit (short SHA). No per-machine counter: two machines
# on the same code get the same version, so "is it the latest" is unambiguous.
# Falls back to a timestamp-named version only when there is no git repo.
COMMIT="$(git -C "$SRC" rev-parse --short HEAD 2>/dev/null || true)"
if [ -n "$COMMIT" ]; then
  VER="$COMMIT"
else
  VER="ts-$TS"
fi
REL="$BASE/releases/$VER"
NOTE="${1:-no note}"
mkdir -p "$REL" "$BASE/data" "$BASE/phoenix_data"
# An interrupted or failed run must not leave a half-built version folder behind.
DONE=""
trap '[ -n "$DONE" ] || { rm -rf "$REL"; echo "release $VER did not finish; its folder was removed" >&2; }' EXIT

echo "1/6 snapshot of the code"
# graphify-out, CLAUDE.md and .claude/settings.json are developer tooling: the agent loads project settings from the release folder, so keep them out
rsync -a --exclude '.venv' --exclude 'data' --exclude 'data-*' --exclude 'phoenix_data' --exclude '.idea' --exclude '__pycache__' \
      --exclude '.pytest_cache' --exclude 'overlay/.build' --exclude 'releases' --exclude '.git' --exclude '*.iml' \
      --exclude 'graphify-out' --exclude 'CLAUDE.md' --exclude '.gitattributes' --exclude '.claude/settings.json' "$SRC/" "$REL/"
echo stable > "$REL/profile.txt"
# Stamp the build identity so the running app can report its own version + commit
# on its health endpoint (a release has no .git, so the commit must be recorded here).
# Three lines: version (the commit), commit (the short SHA), build number (total
# commits in history — a friendly, monotonic, consistent-across-machines number).
{
  echo "$VER"
  echo "$COMMIT"
  git -C "$SRC" rev-list --count HEAD 2>/dev/null || echo "?"
} > "$REL/BUILD_INFO"

echo "2/6 secrets live once, outside the releases"
[ -f "$BASE/.env" ] || { cp "$SRC/.env" "$BASE/.env"; chmod 600 "$BASE/.env"; }
rm -f "$REL/.env"; ln -s "$BASE/.env" "$REL/.env"

echo "3/6 its own Python environment"
(cd "$REL" && uv sync --python 3.14 --no-dev --quiet)

echo "4/6 your existing memory and voice cache (first release only; the old copy is left untouched)"
if [ ! -f "$BASE/data/voicectl.db" ] && [ -f "$SRC/data/voicectl.db" ]; then
  sqlite3 "$SRC/data/voicectl.db" ".backup '$BASE/data/voicectl.db'"        # safe even while the old app is running
  [ -d "$SRC/data/tts_cache" ] && cp -R "$SRC/data/tts_cache" "$BASE/data/tts_cache"
  [ -d "$SRC/phoenix_data" ] && cp -R "$SRC/phoenix_data/." "$BASE/phoenix_data/" 2>/dev/null || true
  echo "   copied"
else
  echo "   nothing to copy"
fi

echo "5/6 check the snapshot really works as 'stable'"
(cd "$REL" && PYTHONPATH=src .venv/bin/python - <<'PY'
import voicectl.main, voicectl.modes.prometheus
from voicectl.core.config import PROFILE, DATA_DIR, load_config
c = load_config()
assert PROFILE == "stable", PROFILE
assert str(DATA_DIR).endswith("VoiceControl/data"), DATA_DIR
assert c.get("ui.ws_port") == 8765 and c.get("hotkeys.prometheus") == "f10", "stable must use your port and keys"
print("   profile stable | data", DATA_DIR, "| port", c.get("ui.ws_port"), "| key", c.get("hotkeys.prometheus"))
PY
)

echo "6/6 the app, pointed at this release"
"$SRC/scripts/build_app.sh" "$REL"

ln -sfn "$REL" "$BASE/current"
DONE=1
echo "$TS  $VER  $NOTE" >> "$BASE/RELEASES.log"
ls -1dt "$BASE"/releases/* | tail -n +6 | xargs -I{} rm -rf "{}" 2>/dev/null || true
echo
echo "Released $VER ($TS): $NOTE"
echo "Quit the running Voice Control (if open) and open it again to use it."
