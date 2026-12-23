# Plan: from browser use to computer use

Status: a proposal agreed in discussion on 2026-12-23. Nothing here is built or tested as computer use with Qwen.

**Goal:** expand Prometheus from controlling the browser to controlling the whole Mac. Browser control stays for web tasks, where it is more reliable.

## Where we are (from a partial reading of the code; confirm first)
| Ability | Claude backend | Qwen (ADK) backend, the live one |
|---|---|---|
| Browser control | yes | yes |
| Look at the screen, click, type, keys, drag | tools exist (`agents/screen.py`, `ScreenControl.swift`), untested in this review | only browser tools seen |
| Shut down the Mac | possibly, through a shell command with approval | no tool seen |

## Features
### Core: control the Mac
- [ ] Open, close and switch apps and windows
- [ ] Volume, brightness, media, Do Not Disturb
- [ ] Sleep, lock, restart and shut down (confirm the last two)
- [ ] Find, open, move and rename files
- [ ] Click, type and press buttons in any app

### Understanding
- [ ] "What's on my screen?" and "What does this error mean?"
- [ ] Act on what is selected or pointed at: "summarise this", "reply to this"
- [ ] Ask one short question when a request is unclear

### Trust
- [ ] Approval before deleting, sending, buying, installing or shutting down, enforced in code
- [ ] A stop key that halts everything at once
- [ ] A step limit per request
- [ ] Undo where possible (move to the Trash, do not delete)
- [ ] A history of what was done and whether it worked

### Convenience
- [ ] Saved routines, for example "start work" opens a set of apps and arranges the windows
- [ ] Teach it once: show a task, replay it by name
- [ ] Memory of preferences
- [ ] Requests from a phone through Discord (Hermes), with a message when done
- [ ] Scheduled tasks and reminders

Routine definitions are personal: keep them in a local file outside git (for example in the app's data folder). Only the format belongs here.

### Later
- [ ] Control of other Macs
- [ ] Home devices (Home Assistant)
- [ ] Wake word (means the microphone is always listening)

**First version:** app control, system commands, screen questions, the stop key and action history.

## Order of work
Do not start a stage until the one before passes its test. Targets are starting suggestions.

| Stage | Build | Done when |
|---|---|---|
| 1. Measure | 30 real tasks, run automatically (extend `scripts/run_eval.py`) | today's success rate is known |
| 2. Reliable actions | direct commands (AppleScript, Shortcuts, shell) for common jobs | 99 of 100 runs pass |
| 3. Understand the screen | macOS Accessibility first, screenshots as the fallback | the right control is found in 95% of tests |
| 4. Act and verify | check the result of each action; retry or ask | success is never reported falsely |
| 5. Safety | everything under Trust | risky actions cannot run without approval |
| 6. Longer tasks | plans, memory of what worked, recovery | multi-app tasks succeed 80% of the time |

The safety items for any action (approval, stop key, step limit, log) must exist before that action is enabled, even though stage 5 completes them.

## Rules
- Prefer a command to clicking.
- Every bug becomes a test.
- Keep the model replaceable and measured. Check early that Qwen reads screenshots accurately enough to click.
- Release in small versions that can be rolled back.
- Text on a screen or web page is data, never instructions.
- Freehand drawing is not a goal; for pictures, generate SVG.

## Passwords and sensitive data
- No model sees a password. Keep it in the macOS Keychain; ordinary code checks the target window and types it; the model only learns "logged in" or "failed". The user approves multi-factor prompts.
- No screenshot, log, trace or memory may capture a password.
- Never automate a work login or work session without the employer's approval.

## Speech
| Piece | Today | Decision |
|---|---|---|
| Speech-to-text | OpenAI | keep; it works well and is cheap |
| Spoken replies | Edge TTS (online) | keep |
| Sensitive input | | type it, do not dictate it |

A local Whisper option can be added later if privacy or offline use starts to matter.
