# Hand-off to Hermes (2026-12-20)

Read `docs/hermes/AGENTS.md`, `docs/hermes/HERMES_GUIDELINES.md`, `docs/hermes/HERMES_ENGINEERING_RULES.md` and
`docs/context/MAC_RUNTIME_CONTEXT.md` first. This file is the current state and the work that is yours.

## Who does what
- **Hermes (Spark, Linux, no display):** all code that is not Mac-specific: the agent, planner, playbook, tools, tests,
  evaluation set, docs for them. You cannot run the app. Say what is `written, untested`, `ran on the Spark`, or
  `passed on the Mac`.
- **Claude (Mac mini / MacBook Air):** Swift and the widget, build/deploy/signing scripts, the Mac voice loop and STT,
  real-Chrome behaviour, reading Mac logs, and writing you briefs like this one.
- Commit to `single-mode` only (no `hermes/<task>` branches); `git pull --rebase` first; never push `.env`,
  `.claude/settings.json`, `config.yaml`/`*.bak` from the Mac, or anything personal (the repo is public).

## State of the Mac app (verified 2026-12-20)
- The live app runs a release snapshot (the daemon is `<release>/.venv/bin/python -m voicectl.main`). The user's config on
  the mini has `agent.backend: adk` (Qwen on the Spark through the tunnel at `localhost:8000`) and
  `browser.backend: playwright`. Claude is still used for `conversation.model` and `assistant.router_model`.
- Voice input works end to end up to the planner: hotkey, recording, Whisper (OpenAI `whisper-1`), transcript accepted.
- The overlay builds again (Claude fixed `scripts/build_app.sh`; the old "overlay does not build" notes are outdated).

## Open work for you, in priority order
### 1. The plan fails at step 1 on every request (blocker)
- **Symptom:** "Order me a pizza on google.com" produces a 14-step plan and stops with
  `Expected 'Google search page with search bar' not found after goto`. Screenshot: `docs/images/plan-step-failure.png`.
- **Log (daemon.log, 18:09:51 to 18:09:58):** `step {'text': 'goto: https://www.google.com'}` then `StepFailure` raised in
  `StepExecutor.run`, then `Root node prometheus_browser_agent failed`.
- **Root cause:** `_generate_plan` (`src/voicectl/agents/google_adk_agent.py`, the prompt around "expected text on page")
  lets Qwen write `expect` as a description of the page. `StepExecutor._verify` (`src/voicectl/agents/playbook.py`) treats
  `expect` as a literal case-insensitive substring of the page text, so a description can never match. The fallback ladder
  re-reads the same page and fails the same way.
- **Needed:**
  1. The planner prompt must demand a one or two word literal that appears on the page (for a goto, the site name), or `""`.
  2. Decide what `_verify` does with an `expect` that is a sentence (skip and log, or fail early with a clear message).
  3. Consider planning in small windows: a 14-step plan written before seeing any page cannot know what is on it.
  4. Tests that assert on outcomes: a plan with a descriptive `expect` must not fail the run, and a literal `expect` that is
     really missing must still fail. Existing tests: `tests/` (run `scripts/dev.sh test`).
- **Do not** weaken the approval gate or the safety checks to make the step pass.

### 2. Everything after step 1 is untested against real pages
Typing into the search box, clicking results, scrolling and the approval prompts have never run on a live page with Qwen.
Once item 1 is fixed, give the user a short script of requests to try (search, open a result, a request that needs approval)
and the exact log lines to send back (`scripts/export_context.sh`).

### 3. Checklist shows steps the agent never meant to take
The 14-step card included "Checkout", "Add to Cart" and "Type user's delivery address" for a request that only said to go to
a site. Plans for ordering should stop at the approval step; check how `require_approval` and the plan tool interact
(`tests/` has strict-xfail specs for the plan tool).

## How to get evidence from the Mac
Ask the user to run `scripts/export_context.sh` (prints and copies release, config keys, health and the log tail) and to
send a screenshot (see `docs/context/SCREENSHOTS.md`). Do not ask them to paste whole logs.

## Already done by Claude today (do not redo)
- `scripts/build_app.sh` builds with `/usr/bin/swift`; the Swift build works with swiftly first on PATH.
- `HALLUCINATIONS` in `src/voicectl/stt/openai_api.py` no longer drops transcripts containing `.com` or `www.`.
- Docs regrouped (see `docs/README.md`); all in-repo paths were rewritten.
