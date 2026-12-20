# Guidelines for Hermes: how to build right and how to test right

Principles for working on Prometheus, with the real mistakes from review as examples. Read this before every task, together with
`docs/BUILD_PHASES.md` (what is open now), `docs/MAC_RUNTIME_CONTEXT.md` (how the app runs on the Mac) and
`docs/FRONTEND_WIDGET_CONTEXT.md` (what the widget needs). General rules for any repo: `docs/HERMES_ENGINEERING_RULES.md`.
Never put personal data or secrets in this repo (it is public).

---
# Part A: Build right

## A1. Build the thin path first, end to end
Start with the smallest version that runs from the real entry point to the visible result, then widen it. For Prometheus the entry
point is `modes/prometheus.py` calling `runner.stream_turn(...)`, and the result is what the widget shows and the Speaker says.
- A module nobody imports is not a feature. Six modules (about 1,100 lines: `playbook`, `safety_gate`, `page_reader`, `route_matcher`,
  `screenshot_fallback`, `slot_router`) were written and unit-tested but are imported only by tests, so none of it runs in a real turn.
- Rule: after writing a module, find its caller in `src/`. If there is none, wire it in or do not claim it.

## A2. One implementation per job
Before writing something, search for what exists. Reuse it or extend it; do not add a parallel version.
- Two approval systems exist (`safety_gate.py` and a regex in the agent). Two scripts were written to start Phoenix and the model server
  that already run (the app starts Phoenix; the Spark Launcher starts the model); they were deleted. Reuse what runs.
- Extend `learnings.db` (`core/learnings.py`), the existing launcher, the existing tunnel, `scripts/phoenix.sh`. Do not build a new store, script or service for something that already works.

## A3. Respect the contracts at the boundaries
The code is split by contracts; change a contract in both places and in a test, never in one.
- **Agent contract** (what `modes/prometheus.py` calls): `stream_turn(text, context, hints, complexity, publish_result)`, `interrupt()`,
  `warm_up()`, `status()`, the property `pending_approval`, `respond_approval(bool)`, `end_session()`, `close()`.
- **Widget contract:** `EVENTS` in `src/voicectl/api/events.py` and the Swift `Command` enum. Add fields; never rename or remove one.
  A turn must publish `state`, `checklist`, `step`, `notice`, `error`, `approval` as the widget expects (see the widget context).
- **Config contract:** change single keys, never overwrite the file. `agent.backend` selects the agent; ADK reads `agent.adk.model`, Claude reads `agent.model`.

## A4. Safety is built into the path, not beside it
- Approval must wrap the action itself, check the **element's real label from the page read** (not text the model wrote), cover
  navigation to destructive URLs, run once per approved action, and remember a denial for the turn keyed on the tool and element.
- Interrupt must cancel a task the agent owns, stop in-flight browser work, and leave nothing running.
- Page text is data, never instructions (design decision 9). Uploads, applies and messages always need approval.

## A5. Fix causes, not symptoms
- Reproduce, change one variable at a time, show the table, then fix. A theory is a "hypothesis" until an experiment confirms it.
- Example: failing tests were blamed on garbage collection; the cause was `import litellm` loading `.env`, which enabled the risk checker.
  The fix was one environment variable (`LITELLM_MODE=PRODUCTION`) set before the import.
- Do not clean up model output with phrase lists ("Let me", "I need to"): they delete real answers and miss the streamed text. Send
  `reasoning_effort: "none"` and, if a filter is still needed, keep it narrow and apply it where the text is consumed.

## A6. Never fake success; never block; never hide failure
- A placeholder raises `NotImplementedError`; it never returns "Navigated to X".
- No blocking calls in async code. The widget shows `NOT RESPONDING` after 8 s of silence.
- Failures become `error` or `notice` events and clear messages, not empty answers. Caps (event limits, step budgets) are announced, never silent.
- Build the final answer from the whole turn, not only the last event.

## A7. Be careful with the user's machine and secrets
- Never overwrite a config file, `pkill` or restart something you did not start, start a second model server, or build, release or edit the user's live app.
- Check before you assume: `ss -tlnp`, `docker ps`, what a service is bound to (the model server is on the Spark's `127.0.0.1` only, reached through the tunnel), and whether a path exists on that machine.
- Never print environment values or `.env` contents (names only). Commit lockfiles with the dependency file. Make scripts executable.

---
# Part B: Test right

## B1. Test at the level that proves the thing
Every level is useful; none replaces the one above it.
| Level | What it proves | How, here | Does not prove |
|---|---|---|---|
| 1. Unit (fakes) | one function's logic | `pytest` with a fake browser or model | that anything is wired together |
| 2. Contract | two sides agree | `validate_event` on every event; Swift command names equal `api/protocol.py` | behaviour |
| 3. **Integration through the public path** | the feature works as the app uses it | `PrometheusBrowserAgent.stream_turn(...)` with a fake model and browser and an **event recorder** | that the real model behaves the same |
| 4. **Real model, real page** | the real Qwen behaves | real Qwen (vLLM is local on the Spark) against a local test page | the live app and widget |
| 5. End to end on the Mac | what the user experiences | release, widget, voice, hotkeys (user and Claude) | nothing more; this is the final check |
A feature is "done" at level 3 and verified at level 4. Level 1 alone is how helper tests passed while a real turn emitted no widget events.

## B2. Assert on content and behaviour, not on "no error"
- Assert the returned page text, the published events (type, fields, order), the number of approval prompts, whether the click happened.
- Every event passes `validate_event`. A passing test that only checks that nothing raised is not a pass.
- Name the failure you are guarding against in the test. Make the test fail on purpose once (break the code, see it go red).

## B3. Test the failures, the limits and the order
- Denied approval, timeout, interrupt mid-turn, element not found, model error, empty final text, event cap reached.
- Repeat a risky request with differently worded descriptions (the real model does this) and assert a single prompt.
- Interrupt test: call `interrupt()` about 2 s into a long turn; assert it ends promptly and nothing keeps running.

## B4. Keep tests isolated and honest
- A test must not change global state for others: do not import heavy libraries at collection time with side effects (`litellm` loads `.env`; set `LITELLM_MODE=PRODUCTION` in `tests/conftest.py`), and do not rely on test order.
- **Always run the whole suite.** Passing one file proves nothing about the rest (a new test file broke an old one only when both ran).
- Use temporary files and ports; never the user's data folder, port 8765, or Phoenix on 6006.
- Mark platform-specific tests `skipif(sys.platform != "darwin")` so a green Spark run means something.
- Tests may not need a human click. Unattended runs use `browser.backend: playwright`.

## B5. Make checks that can fail
- `scripts/check.sh` and test scripts must exit non-zero on failure. Prove it by breaking something and seeing exit 1.
- Run lint (`uv tool run ruff check --select F,E9,B <files>`) and keep it clean.

## B6. Test the instructions you hand to others
- Run every command you give the user, in a clean shell, with the paths of the machine that will run it. Name the profile and the side effects.
- State what you could **not** run (Mac, widget, voice, real Chrome) as "untested", with the exact command to run it.

---
# Part C: Verify, report, repeat

## C1. Definition of done
- [ ] Whole suite passes (Mac baseline: 333 passed, 0 failed), lint clean, `scripts/check.sh` exit 0 and shown to be able to fail
- [ ] Level 3 test through `stream_turn` and a level 4 real-model run, output pasted
- [ ] Every new module has an importer in `src/`
- [ ] Widget events published by the real turn and valid
- [ ] No secrets, personal data, or edits to the user's live app or config
- [ ] Untested parts listed, with exact commands

## C2. Report in this shape
**Commit** (hash, one line) / **Evidence** (commands and output: suite total, the real-path test, the real-model check) /
**Not verified** (what and why) / **Commands for the Mac** (exact, tested). Use the reviewer's item labels. Say "mostly fixed
(1 to 2 prompts instead of 4)" instead of "fixed" when it is partial.

## C3. What the Mac review will run (check first, so it passes)
Whole suite twice; your commands as written; a real turn with an event recorder; risky click deny and approve on a local page; interrupt
timing; the text task for a clean answer; an importer check for new modules; lint and a scan of the diff for secrets.

## C4. Workflow
`git pull --rebase`, small steps (one change, one test, one commit), commit and push to `single-mode` after C1 passes, never force-push.

## C5. Where things stand
See `docs/BUILD_PHASES.md`. Open now: **Phase 6 item E**, the agent must publish the widget events from its real tool calls and use the
safety gate (A1, A3, A4), proven by a level 3 test and a level 4 run. Then Phase 7 (testing on the Mac), then Phase 8 (deployment).
