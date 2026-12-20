# Screenshots: what they show and how to use them

Hermes works on a Linux box with no display and cannot see the app. These are the screenshots in the repo
(`docs/images/`) and what each one proves. When you need to see a state that is not here, ask the user for a screenshot
plus the matching log lines (`scripts/export_context.sh` prints them).

| File | What it shows |
|---|---|
| `widget.png` | **Prometheus mode, working.** Purple waveform, pill "PROMETHEUS • WORKING", the spoken request, a **checklist card** ("2 of 6": two green checks, one spinner, three empty circles), a purple "→ Opening …" line (current step) and the agent's one-line status below. |
| `dictate.png` | **Dictate mode, listening.** Red waveform, pill "DICTATE • LISTENING 0:57" with a recording timer. No checklist. |
| `transcribing.png` | **Dictate mode, transcribing** the recording. |
| `swarm-results.png` | **Swarm** (the other branch): one request sent to two computers, a node graph (this Mac and the MacBook), and one result card per computer. |
| `plan-step-failure.png` | **A failed plan (2026-12-20).** State IDLE, the request "Order me a pizza on google.com", an orange error line `Expected 'Google search page with search bar' not found after goto`, and a 14-step checklist where step 1 (Go to https://www.google.com) is struck through and the other 13 are still pending. Shows that the plan is written blind for the whole task and that the failed step is only reported, not retried. |
| `browser-agent-flow.png` / `.svg` | The browser-agent flow diagram (same as the Mermaid chart in `docs/design/BROWSER_AGENT_DESIGN.md`). |

## How the widget reflects the agent
- The pill shows the mode and state (LISTENING, TRANSCRIBING, WORKING, IDLE). It follows the daemon's `state` events.
- The checklist card follows `checklist` events and per-step status (`pending`, `in_progress`, `done`, `skipped`).
  The contract is in `docs/context/FRONTEND_WIDGET_CONTEXT.md`. A step that is struck through was skipped or failed.
- The orange line under the request is the `error` event text. If you want the user to see a message, send that event.

## The agent's own screenshots (different thing)
`src/voicectl/agents/screen.py` asks the Voice Control app, over the UI WebSocket, to capture Chrome's window (or the
screen), downscales it, and the model answers with coordinates in the downscaled image; the code maps them back to real
screen points. The app owns the Screen Recording and Accessibility permissions. A Linux box cannot run this path.

## Asking the user for evidence
Ask for all three, in one message: the screenshot, the `daemon.log` lines around the failure, and the release in use.
`scripts/export_context.sh` collects the log lines and the release on the Mac and puts them on the clipboard.
Do not put screenshots that show private pages (inbox, CV, LinkedIn) into this public repo.
