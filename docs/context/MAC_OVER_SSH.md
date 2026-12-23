# Testing and deploying on the Mac mini from the Spark

Hermes can run commands on the Mac mini with `ssh mini '<command>'`. The alias lives in the Spark's own `~/.ssh/config`.
Everything below was run from the Spark on 2026-12-23 unless it says otherwise. Those runs were made by Claude, not by Hermes.
`ssh air` reaches the MacBook Air, but only while it is awake and on Tailscale. Do not change its sleep settings.
Since 2026-12-23 it has the same repo path and deploy wrapper as the mini, and its tests passed (485). No deploy has
been run over SSH on the Air. Everything below works the same way with `ssh air` in place of `ssh mini`, unless it
says otherwise. Ask which Mac the user wants, and `git pull --rebase` in that Mac's copy before testing or deploying.

Repo on the Mac: `~/Desktop/automation-handler/speech-to-text-control`. It is the user's working copy: run `git status`
first, and stop and ask if there are changes you did not make. Edit and commit in your own clone on the Spark, push to
`single-mode` as usual, then `git pull --rebase` on the Mac to test.

## Testing
| What | Command, in the repo on the Mac | Notes |
|---|---|---|
| Unit tests | `scripts/dev.sh test tests` | about 50 s; 461 passed. Without `tests` it also collects `scripts/` and shows 4 fixture errors |
| Agent from text | `PYTHONPATH=src .venv/bin/python scripts/prometheus_cli.py "your request"` | real agent, hidden browser, no mic or speakers |
| Real Chrome | `PYTHONPATH=src .venv/bin/python scripts/check_chrome.py` | opens and closes one tab in the browser in use: ask first |
| Swift overlay | `cd overlay && /usr/bin/swift build -c release` | there are no Swift tests: a build only proves it compiles |
| Overlay images | `~/Applications/"Voice Control.app"/Contents/MacOS/VoiceControl --snapshot /tmp/snap` | draws the installed app's states to PNG files |
| Live log | `~/Library/Application Support/VoiceControl/data/daemon.log` | personal: read what you need, never commit or quote it in this repo |

A non-interactive SSH shell has a minimal PATH. If `uv` is not found, use `zsh -lc '...'`.

## Restart and deploy: ask the user every time
- **Restart:** `osascript -e 'tell application "Voice Control" to quit'`, wait until the process is gone, then
  `open ~/Applications/"Voice Control.app"`. Port 8765 listens again after about 5 s.
- **Deploy:** `ssh mini '~/.local/lib/voicecontrol-remote/deploy'` (about 75 s, runs all tests first). This wrapper is
  installed on the Mac mini only and is not in this repo.
- **Never run `scripts/deploy.sh` directly over SSH.** The login keychain is locked for SSH sessions, so `codesign` fails
  (`errSecInternalComponent`), `build_app.sh` does not notice, and the app can lose its macOS permissions. The wrapper
  hands the signing step to the logged-in session, so the user must be logged in on the Mac.
- If you see `SIGNING FAILED` or `SIGNATURE BAD`, stop and tell the user.
- A deploy keeps the last 5 releases and deletes older ones.
- **Roll back:** `ssh mini '~/.local/lib/voicecontrol-remote/deploy rollback'`. Untested over SSH.

## What still needs the user
- Pressing real keys and taking screenshots: macOS blocks both over SSH. Ask the user to press the hotkey and speak, then
  read `daemon.log`. Ctrl+F9 dictation was confirmed this way after a deploy; Ctrl+F10 by voice was not tested.
- Judging how the widget looks and feels.
- The app's WebSocket (`127.0.0.1:8765`) can start a dictation with `{"type":"key","name":"f9","down":true}`. Always
  cancel with `"esc"`: a second `f9` types the transcript into whatever window the user is in.
