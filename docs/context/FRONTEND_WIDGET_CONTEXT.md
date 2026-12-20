# The Prometheus widget (front end) and where the agent plugs in

For Hermes. You cannot run or see the widget, so this records how it works and exactly what your agent must send it.
Read it with `docs/context/MAC_RUNTIME_CONTEXT.md` (how the app runs) and `docs/DESIGN.md` (full design). Facts were read from
the Swift and Python source on 2026-12-19; items marked **(verified)** were also checked by running or grepping, and
**(untested)** means nothing has run it in the live widget. Keep personal data out of this file (the repo is public).

## 1. What the user sees (`docs/images/widget.png`)
A floating dark panel from the Swift app, top of the screen:
- A glowing line (the waveform and mood colour: red/orange listening, amber transcribing, purple agent, green done, red error).
- A **pill**: `PROMETHEUS` plus a state label (`IDLE`, `LISTENING`, `TRANSCRIBING`, `THINKING`, `TYPING`, `WORKING`, `APPROVE?`,
  `ERROR`, `DONE`, `PLAYING`) and four round buttons: voice on/off, type a message, thumbs feedback, new chat.
- The user's words in quotes, and a hint ("Just start talking (or press F10) to interrupt").
- A **CHECKLIST card** ("2 of 6"): done items (green tick), the running item (spinner), pending items, then an arrow line with the
  current step ("Opening linkedin.com/jobs/search"), then the spoken reply as a caption, revealed word by word as it is spoken.
- An approval prompt with Yes/No when the agent asks, and `NOT RESPONDING` if the daemon is silent for 8 seconds.

## 2. The Swift files (`overlay/Sources/VoiceOverlay/`)
| File | Job |
|---|---|
| `main.swift` | `AppDelegate`: window, menu/Dock, starts the daemon supervisor |
| `Daemon.swift` | `DaemonSupervisor`: launches and relaunches the Python daemon and Phoenix (see `MAC_RUNTIME_CONTEXT.md`) |
| `Socket.swift` | `DaemonSocket` and `Ingest`: reads daemon messages off the main thread, batches them 30 times a second, measures silence |
| `Protocol.swift` | `Command`: the only place the widget builds a message for the daemon |
| `Model.swift` | `OverlayModel`: all widget state; `handle(type:data:)` turns each event into UI state; `Phase` enum |
| `OverlayView.swift`, `InputViews.swift`, `Ribbons.swift`, `StatusGlyph.swift`, `Icon.swift` | the views |
| `HotkeyTap.swift` | global keys Ctrl+F9 (dictate), Ctrl+F10 (Prometheus), Esc: sent as `key` commands |
| `Paste.swift` | types or pastes text into other apps (includes the Citrix key pacing) |
| `ScreenControl.swift` | screenshots, mouse and keys, on a background queue, when the agent asks |
| `Snapshot.swift` | restores state when the daemon reconnects |

## 3. Where your agent comes in (the whole path for one voice request)
```
Ctrl+F10 (HotkeyTap)  --key command-->  daemon: voice channel opens the mic
second Ctrl+F10                         closes the mic -> STT (whisper) -> "transcript" event + text to the core
core -> modes/prometheus.py (the Prometheus mode) -> runner_for() in agents/shared.py picks the backend (agent.backend)
    -> runner.stream_turn(text, context, hints, complexity, publish_result=False)      <== YOUR AGENT STARTS HERE
         your agent publishes events (state, checklist, step, notice, approval, error, session, cost)
         your agent yields TextStart / TextDelta / TextEnd / Finished
    -> the mode feeds the yielded text to the Speaker (TTS) -> "speech_text" and "speaking" events
widget:  Model.handle() -> SwiftUI draws pill, checklist, step line, caption
Interrupt: a new recording, a typed message or Esc -> mode calls runner.interrupt() (wrapped in asyncio.shield)
Approval:  agent publishes "approval" -> widget shows APPROVE? -> user taps -> "approval" command {approved}
           -> Control -> runner.respond_approval(bool)   (a spoken yes/no is also parsed in the mode)
Screen:    agent -> RequestBroker -> "input_request" {id, op} event -> widget ScreenControl -> "input_result" command {id,...}
```

**The contract your agent must keep** (the Prometheus mode calls exactly these; `PrometheusBrowserAgent` and `AgentRunner` both
have them) **(verified by grep of `modes/prometheus.py`)**: `stream_turn(text, context, hints, complexity, publish_result)`,
`interrupt()`, `warm_up()`, `status()`, the **property** `pending_approval`, `respond_approval(bool)`, `end_session()`, `close()`,
and the settable attributes `timeline`, `checklist`, `plan_summary`, `complexity`, `played_media`, `last_step`.

## 4. Events (daemon to widget) and what each does
The full schema is `EVENTS` in `src/voicectl/api/events.py`; use `validate_event(type, data)` in tests. The widget ignores
unknown fields, so adding a field is safe; renaming or removing one breaks it.
| Event | Widget effect | Old agent (`runner.py`) | ADK agent (`google_adk_agent.py`) **(verified by grep of `bus.publish`)** |
|---|---|---|---|
| `state` (`thinking`/`acting`/`awaiting_approval`/...) | pill label and colour | several | **once** (`thinking`); never `acting` |
| `checklist` (items with `pending/in_progress/done/skipped`, summary, level) | the CHECKLIST card | set and updated by tools `checklist_set` / `checklist_update` | published **empty** at turn start; **no checklist tools exist**, so the card never fills |
| `step` (`text`, `done`, `failed`) | the arrow line for the current action | one per tool call, done/failed on result | **not sent**: the user sees no live progress |
| `notice` | short heads-up, clears after 3 s | yes (e.g. "That was taking too long...") | not sent |
| `error` | red flash plus message | yes | not sent (errors only appear in the final text) |
| `approval` (`text`) | APPROVE? with buttons | yes | yes (verified working on the Mac, 2026-12-19) |
| `session` (label) | "SESSION . TURN n . MIN" | yes | not sent |
| `cost` | cost counter | yes | not sent |
| `input_request` | screen/mouse/keys request | via `Screen` and `RequestBroker` | **not wired**: no `screen_*` tools, so no screen control, vision or clicks outside the page |
| `result` | caption text | yes (mode passes `publish_result=False` and handles it) | yes |
| `speech_text`, `speaking`, `level`, `voice`, `transcript`, `music`, `route`, `job`, `feedback` | caption, mic, toggles | published by the Speaker, mic, modes and router, not by the agent | not the agent's job |

**So the ADK agent currently reaches the widget only as: THINKING, an empty checklist, an approval prompt, and a spoken
answer.** The playbook's plan and steps (your design) are the natural source for `checklist` and `step`: emit them from the
`StepExecutor` as each step starts, succeeds or fails. **(proposal, untested in the widget)**

## 5. Commands (widget to daemon)
`text`, `input_mode`, `voice`, `newchat`, `fresh`, `maintenance`, `key`, `approval`, `input_result`, `feedback`
(`Protocol.swift` and `src/voicectl/api/protocol.py`; a test fails if the two lists differ). `newchat` and `fresh` should end
the agent session (`end_session`). The widget sends `approval {approved: bool}`.

## 6. Rules for working on anything the widget shows
- **The agent must never block the event loop.** The widget flags `NOT RESPONDING` after 8 s of silence. Use `async` calls,
  publish a `step` or `notice` before long waits, and keep the 3-second heartbeat (the daemon sends it) alive.
- **One state per change.** The widget drops duplicate `state` events and holds each phase at least 0.22 s; do not flood it.
- **Short texts.** Checklist items and steps are one line each; the caption is spoken aloud, so no markdown, lists or URLs in
  `result` and `speech_text`.
- **Add fields, do not rename.** Change `EVENTS` and the Swift `handle()` together, and add a test.
- **New UI needs both sides.** For the planned features: `ask_user` (text or file answer) needs a new event (for example `ask`)
  and a new command (for example `answer`) plus a Swift view; sticky notes need a widget window. **(proposal)** Swift cannot be
  built or run on the Spark, so label that work "written, untested" and give the user the exact build and test steps.
- **Do not build the Swift app yourself or release it.** `scripts/build_app.sh` and `scripts/release.sh` replace the user's live app.

## 7. What you can test on the Spark, and what needs the Mac
| Can do on the Spark | Needs the Mac |
|---|---|
| Subscribe to an `EventBus`, run a scripted agent turn with fake browser and model, assert the exact events and call `validate_event` on each | Seeing the widget: colours, checklist card, caption timing, `NOT RESPONDING` |
| Test `stream_turn` against the Prometheus mode with a fake speaker | The real voice loop: mic, STT, TTS, hotkeys, Esc |
| Check the `Command` names match (`tests/test_api.py`) | Building or running the overlay (`swift build`; `docs/hermes/AGENTS.md` says the build had toolchain errors, **untested here**) |
| Use `scripts/fake_daemon.py` only to describe a scripted event sequence | Playing it into the real widget (`fake_daemon.py` drives the widget "without mic/STT" on the Mac) |

Write the event-parity test first: a turn that plans three steps must publish `checklist` (three items), `step` (start and done
for each), and `state` `acting`, and every event must pass `validate_event`.
