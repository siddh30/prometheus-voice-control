# How Prometheus runs on the Mac (grounded context for Hermes)

Hermes works on the Spark (Linux) and cannot run the app, so it has been guessing. This file records what is actually
true on the user's Mac. Everything here was read from the repo or observed on the Mac on 2026-12-19. Items marked
**(inferred)** were not confirmed. Read this before writing any Mac instructions or scripts, and update it when it
changes. Do not put personal data or secrets in it (the repo is public).

## 1. The pieces
| Piece | What it is | Where |
|---|---|---|
| **Voice Control.app** | Swift overlay and menu bar app. It captures the hotkeys, shows the widget, pastes text, and **owns the Python daemon and Phoenix** (one Dock icon starts and stops everything). | `~/Applications/Voice Control.app` (built by `scripts/build_app.sh`; source in `overlay/`) |
| **Python daemon** | The app launches it as `<release>/.venv/bin/python -m voicectl.main` with `PYTHONPATH=<release>/src`, `VOICECTL_HOTKEYS=app`. It does speech to text, the modes (Prometheus agent, dictate), TTS, and serves a WebSocket to the app. If it exits, the app relaunches it. | `src/voicectl/main.py`, supervisor in `overlay/Sources/VoiceOverlay/Daemon.swift` |
| **Phoenix** | Trace viewer. The app starts it if needed. It listens on `localhost:6006` (data in `~/Library/Application Support/VoiceControl/phoenix_data`). `scripts/phoenix.sh` starts one by hand. | port 6006 |
| **Model server** | Qwen on the Spark, in docker container `qwen4-35b-vllm`, listening only on the Spark's `127.0.0.1:8000`. The Mac reaches it through an SSH tunnel to `localhost:8000`. The Mac app "Spark Launcher" starts the container and opens Spark Hub. | Spark |

## 2. The two profiles: this is the part that is easiest to get wrong
`src/voicectl/core/config.py` picks a profile from `VOICECTL_PROFILE`, else from `profile.txt`, else `dev`.
| | **stable** (what the user uses) | **dev** (the working folder) |
|---|---|---|
| Code | a frozen snapshot: `~/Library/Application Support/VoiceControl/releases/<timestamp>/` (`current` points at the live one; last 5 kept) | this repo folder |
| Data (memory, `learnings.db`, logs) | `~/Library/Application Support/VoiceControl/data/` | `./data-dev/` |
| WebSocket port | **8765** | 8766 |
| Hotkeys, microphone, TTS | on (Ctrl+F9 dictate, Ctrl+F10 Prometheus) | **off** (`config.dev.yaml`) |
| Browser | `browser.backend` in `config.yaml` (not set, so `auto`: the user's real Chrome) | `playwright`, headless, hidden |
| Config | `config.yaml` as it was when the release was cut | `config.yaml` then `config.dev.yaml` on top |
| Secrets | `.env` kept in `~/Library/Application Support/VoiceControl/` and linked into the release | `./.env` (gitignored) |

**Consequences**
- **Changing code in the working folder does not change the app the user runs.** The user's app only gets new code when
  `scripts/release.sh "note"` freezes a new snapshot (it refuses while the app is open, unless forced) and rebuilds the app.
- **Verified on 2026-12-19:** the live release is `20261122-231839` (the Citrix typing change). Its `agents/` folder has
  `browser.py chrome.py devtools.py runner.py screen.py shared.py risk.py complexity.py` and **none** of the Phase 3 to 7
  work (no `google_adk_agent.py`, `playbook.py`, `safety_gate.py`). The voice loop has never run the ADK agent.
- **`uv run voicectl` (or `python -m voicectl.main`) from the working folder runs the dev profile.** Hotkeys, mic and TTS
  are off there, so "press Ctrl+F10 and speak" does not work in that mode. The dev profile is for tests and text-driven runs.
- The live app, the dev daemon and tests never share data, ports or the mic. Keep it that way: never touch
  `Voice Control.app`, the stable data folder or port 8765 while testing.

## 3. How to test without disturbing the user's app
| Goal | How |
|---|---|
| Run tests | `scripts/dev.sh test` (or `uv run pytest tests/ -q`). `tests/conftest.py` sets `LITELLM_MODE=PRODUCTION`. |
| Run the daemon headless | `scripts/dev.sh run` (own data, port 8766, no keys/mic/voice); stop with `scripts/dev.sh stop` (stops only the dev daemon). |
| Drive the ADK agent from text | Build `PrometheusBrowserAgent(config, EventBus(), Memory(tmp/"m.db"), browser=...)` with a **temporary** memory file and the Playwright backend, then call `stream_turn(...)`. This is what the Mac reviews did. |
| Try the ADK agent in the real voice app | Needs a release: set `agent.backend: adk` in `config.yaml`, quit the app, run `scripts/release.sh "ADK agent test"`, open the app, test, then roll back (`current` back to the older release, `scripts/build_app.sh "<release folder>"`) or release again with `agent.backend: claude`. **This changes the user's live app: only the user decides when.** |

## 4. Other facts that matter
- **Config layering:** `config.yaml` then `config.<profile>.yaml`; `load_config()` also loads `.env` from the repo root.
  `agent.backend` (`claude` or `adk`), `agent.model` (Claude name) and `agent.adk.model` (Qwen name) are separate keys.
  Nothing reads `litellm.api_base` or `telemetry.phoenix.*`; the agent hardcodes `http://localhost:8000/v1`.
- **Browsers:** `auto` or `devtools` drives the user's real Chrome and shows Chrome's "Allow remote debugging?" dialog on
  connection (needs a click, so unattended runs fail). `playwright` is a separate Chromium with its own saved profile
  (`<data dir>/browser_profile`) and never asks; the user signs in to sites once in a visible window.
- **Port 8765 on the Mac belongs to the user's running app.** Do not use it for test servers.
- **Port 6006 on the Mac:** a Phoenix is already there (**inferred**: the app's own). Never `pkill -f 'phoenix serve'`.
- **macOS permissions the app relies on:** Microphone, Accessibility (keys and pasting), Screen Recording (screenshots).
- **The Spark is not the Mac:** Linux aarch64, no display, no `osascript`, no Chrome, no Swift, `uv` not on the
  non-login PATH, vLLM bound to localhost, `~/projects/mini/prometheus-voice-control` exists only there.

## 5. Do and don't for anything that touches the Mac
- Do reuse what exists: the Spark Launcher, the SSH tunnel to `localhost:8000`, `scripts/phoenix.sh`, `scripts/dev.sh`.
- Do change single config keys. **Never overwrite `config.yaml`**, never `pkill` something you did not start, never start a
  second model server, never rebuild or release the app yourself.
- Do say which profile a command runs in, and what it will and will not change on the user's machine.
- Do list what you could not run (the whole voice loop, real Chrome, Phoenix UI), and give the user the exact command.
- Do verify claims about the Mac before stating them: `ps`, `lsof -iTCP -sTCP:LISTEN`, `ls` of the release folder.

## 6. Quick checks (run on the Mac)
```
readlink "$HOME/Library/Application Support/VoiceControl/current"      # which release is live
ls "$HOME/Library/Application Support/VoiceControl/current/src/voicectl/agents"   # does it contain your new code?
pgrep -fl "Voice Control.app/Contents/MacOS/VoiceControl"                 # is the app running
lsof -nP -iTCP:8765 -iTCP:6006 -sTCP:LISTEN                               # app websocket, Phoenix
curl -s -o /dev/null -w '%{http_code}\n' localhost:8000/health            # model server through the tunnel
```
