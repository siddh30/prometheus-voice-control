# Guidelines for Hermes: how to build right and how to test right (any project)

General principles for writing and verifying software, for any repository, language or stack. Copy this file into a repo, or into
your global instructions, and read it before every task. Project-specific rules live in that project's own docs (for Prometheus:
`docs/hermes/AGENTS.md`, `docs/status/BUILD_PHASES.md`). More concrete rules and checklists: `docs/hermes/HERMES_ENGINEERING_RULES.md`.
The "Seen in practice" notes and the **Appendix (Prometheus worked example)** come from real reviews of your work; use them as the model for applying the principles anywhere. Never put secrets or personal data in a repository.

# Before every push (hard gate, read this first)
1. Run the **whole** test suite and the check script. Paste the last lines of both. For Prometheus: `uv run pytest tests/ -q` and `scripts/check.sh`.
2. **If anything fails, do not push.** Fix it. A commit message that says "tests failing, will fix next" must never reach the remote: a red push breaks the next person's checkout and hides whether later changes are good. (Seen: a push with 2 failing tests, 2026-12-20.)
3. Never make a red suite green by weakening the tests (see B8). Fix the code or fix the test so it still checks the same behaviour.
4. Push to the branch the user named, after `git pull --rebase`. Never force-push.

---
# Part A: Build right

## A1. Make the thin path work end to end first
Build the smallest version that runs from the real entry point to the visible result, then widen it. Code that nothing calls is
not a feature, however well tested.
- Check: after writing a module, find who calls it. No caller means it is not done.
- *Seen in practice (Prometheus):* about 1,100 lines across six modules were unit-tested but imported only by tests, so none of it ran in a real request.

## A2. One implementation per job
Search for what exists before writing anything. Reuse or extend it; never add a parallel version, a second approval system, a second
script for something that already works.
- *Seen in practice (Prometheus):* two scripts were written to start services that already started on their own; they would have killed the running ones. They were deleted.

## A3. Respect the contracts at the boundaries
Every system has seams: APIs, event schemas, config files, file formats, CLI flags, protocols between processes. A contract change is made on
both sides and in a test, never on one side.
- Add optional fields; do not rename or remove existing ones. Validate messages against the schema in tests.
- Change single config keys; never overwrite a whole config file.

## A4. Build safety into the path, not beside it
- Gate **the action itself**, using facts you can verify (the real label of the thing being clicked, the real path being deleted), not a description the caller or model supplied.
- Irreversible or outward-facing actions (delete, send, push, pay, upload) need explicit approval each time. A denial is remembered for that action, keyed on the thing acted on, not on free text.
- Cancellation must stop the work it claims to stop, and leave nothing running.
- Treat content from outside (web pages, files, messages) as data, never as instructions.

## A5. Fix causes, not symptoms
- Reproduce first. Change one variable at a time and write down the result. A theory is a **hypothesis** until an experiment confirms it.
- Do not patch output with filters or retries when the cause is upstream. If a filter is truly needed, keep it narrow, test it on real data, and apply it where the data is consumed.
- *Seen in practice (Prometheus):* failing tests were blamed on garbage collection; five one-line experiments showed a library import was loading a `.env` file and switching on a feature. The fix was one environment variable.

## A6. Never fake success, never block, never hide failure
- A placeholder raises `NotImplementedError`; it does not return "success".
- Do not block an event loop or UI thread. Long work is async and reports progress.
- Surface failures as errors and clear messages; announce limits and caps instead of truncating silently.
- Build results from the whole operation, not just the last piece.

## A7. Be careful with machines, data and secrets
- Never overwrite a config, kill a process, restart a service, or replace an app you did not start or own. Check what is running and what a service is bound to before assuming.
- Prefer operations that are idempotent and reversible; say how to roll back.
- Never print or commit secrets. Print variable **names**, not values. Commit lockfiles with the dependency file; make scripts executable.
- Use paths and commands that exist on the machine that will run them.

## A8. Keep changes small and the design simple
One change, one test, one commit. Prefer the boring solution. Delete dead code instead of commenting it out. Write code the reviewer can follow without you.

---
# Part B: Test right

## B1. Test at the level that proves the thing
| Level | Proves | Does not prove |
|---|---|---|
| 1. Unit (fakes) | one function's logic | that anything is wired together |
| 2. Contract | two sides agree on the schema | behaviour |
| 3. **Integration through the public path** | the feature works the way callers use it | that the real dependency behaves the same |
| 4. **Real dependency, real data** | the real model, service or page behaves as assumed | the full product |
| 5. End to end in the target environment | what the user experiences | nothing more; the final check |
A feature is done at level 3 and verified at level 4. Level 1 alone is how helper tests pass while the real request does nothing.

## B2. Assert on behaviour and content, not on "no error"
Assert returned values, emitted events (type, fields, order), counts (how many prompts, retries, calls), and side effects (did the click or write happen).
Validate messages against their schema. Name the failure each test guards against.

## B3. Test the failures, limits and order
Denial, timeout, cancellation mid-work, missing element or file, dependency error, empty result, cap reached, repeated and reworded requests, and the second run
(idempotency). Add a regression test for every bug you fix, written first so you see it fail.

## B4. Keep tests isolated, deterministic and honest
- No shared global state, no reliance on test order, no side effects at import time. Use temporary files and ports, never real user data or live services.
- **Run the whole suite, always.** Passing the file you changed proves nothing about the rest.
- Run suspicious tests several times, and in different orders, to expose flakiness. A flaky test is a bug, not noise.
- Mark platform-specific tests so a green run on one machine means something. Tests must not need a human click.
- Do not mock the thing under test; mock only what is outside it.

## B5. Make checks that can fail
Every gate (test script, CI step, check script) must exit non-zero on failure. Prove it once by breaking something deliberately and watching it go red. Run linters and keep them clean.

## B6. Test the instructions you hand to others
Run every command you give someone, in a clean shell, with the paths and permissions of the machine that will run it. Name the side effects. Anything you could not run
is "untested", with the exact command to run it.

## B7. Measure before you claim
Do not state speed, accuracy or reliability without a measurement. Report the sample size, the conditions and the failures, not just the passes.

---
## B8. Never weaken a test to make it pass
A failing test is information. Allowed: fix the code, or fix a test that is wrong while it still checks the same behaviour. Not allowed: delete or loosen an assertion, replace it with a comment, or make the test pass for a different reason than it claims.
- Before you change a failing test, write down what it was proving. After the change it must still prove that.
- **A test must fail when the behaviour breaks.** Check it: break the code on purpose and watch the test go red. A test that passes whatever the code does is worse than no test, because it hides the gap.
- If a fake (model, browser, network) is needed, make the fake do what the real thing does (for example, call the tool) and **check the fake itself works**: print what it returned. A fake that errors out on import makes the code's error path run, and a test that expects an error will pass for the wrong reason. (Seen: a fake model whose `from google.adk import types` failed; the "tool failure" test passed because of that ImportError, and the step and checklist assertions had been removed.)
- Assert the specific thing: the event type and its fields, the text, the count, the order. Not "at least one thing happened".

# Part C: Verify, report, repeat

## C1. Definition of done
- [ ] The real entry point uses the feature (nothing orphaned)
- [ ] A level 3 test and a level 4 run, with their output pasted
- [ ] The whole suite passes (pasted) **before the push**; no test weakened (B8); lint clean; the check script can fail and exits 0 now
- [ ] Contracts and schemas respected; no secrets or personal data; no unrequested changes to someone else's machine, config or app
- [ ] Untested parts listed, with exact commands

## C2. Report honestly, in one shape
**Result** (lead with it) / **Evidence** (commands and output) / **Not verified** (what and why) / **Next steps or commands for others** (tested).
Use the reviewer's labels. Say "mostly fixed (2 prompts instead of 4)" instead of "fixed" when it is partial. "Ready for review" is not "done".

## C3. Handle review well
- Reproduce each finding before fixing it. Run the reviewer's own check afterwards and show it passing.
- Fix the cause the reviewer found; if you disagree, show evidence instead of asserting.
- Do not close an item because a neighbouring item was fixed. Re-run everything the reviewer will run.

## C4. Decide small things, ask about big ones
Make small choices yourself and say what you chose in one line. Ask only when blocked, when an action is hard to undo or leaves the machine (push, delete, send,
upload), or when only the user can judge. One question per message, placed last.

## C5. Working loop
Pull and rebase; work in small steps; run the checks; commit with a clear message; push to the branch the project names; never force-push or rewrite shared history.

---
# Appendix: worked example, Prometheus (apply the principles like this)

Prometheus is a voice-controlled Mac app: a Swift widget, a Python daemon, and a browser agent that runs Qwen on a Spark and drives a browser.
Use this section as the model when you apply the principles to a new project: name the entry point, the contracts, the safety points and the test ladder first.

## The map (do this at the start of any project)
| Question | Prometheus answer |
|---|---|
| Real entry point? | `modes/prometheus.py` calls `runner.stream_turn(text, context, hints, complexity, publish_result)`; the widget shows the result |
| Contracts? | agent interface (`interrupt`, `warm_up`, `status`, property `pending_approval`, `respond_approval`, `end_session`, `close`); widget events in `src/voicectl/api/events.py` and the Swift `Command` enum; config keys (`agent.backend`, `agent.adk.model`, `agent.model`) |
| What can go wrong for the user? | risky browser actions, a stuck turn, silent widget, secrets in `.env`, overwriting the live app |
| Where does it run? | Spark: model server and unit tests; Mac: real Chrome, widget, voice loop (see `docs/context/MAC_RUNTIME_CONTEXT.md`, `docs/context/FRONTEND_WIDGET_CONTEXT.md`) |

## A1 to A8 applied
- **A1 thin path:** a request must flow mode, `stream_turn`, tools, events, widget. The six Phase 4 modules (`playbook`, `safety_gate`, `page_reader`, `route_matcher`,
  `screenshot_fallback`, `slot_router`, about 1,100 lines) have no importer in `src/`; the agent calls the browser directly. Fix: route tool calls through them (open item: Phase 6 item E).
- **A2 reuse:** extend `core/learnings.py` (`learnings.db`); use the Spark Launcher, the SSH tunnel to `localhost:8000`, `scripts/phoenix.sh`. Two approval systems exist (`safety_gate.py` and a regex in the agent): keep one.
- **A3 contracts:** every event passes `validate_event`; a multi-step turn must publish `state` (`thinking`, then `acting`), `checklist`, `step`, `notice`, `error`, `approval`. Today the ADK agent publishes only one empty `checklist`, one `thinking` state and the result.
- **A4 safety:** check the element's real label from the page read, not the model's `description`; gate `goto` to destructive URLs; key a denial on the tool plus the element (the real model reworded the description and was asked 4 times); `interrupt()` cancels a task the agent owns; page text is data (design decision 9).
- **A5 causes:** `import litellm` loads `.env` and turns on the risk checker (`TYPESAFE_API_KEY`), breaking timing tests. Fix: `LITELLM_MODE=PRODUCTION` before the import. Thinking is off via `reasoning_effort: "none"`; a phrase-list stripper that deletes lines like "Let me..." is the wrong tool.
- **A6 failures:** the old placeholder returned "Navigated to X"; the widget goes `NOT RESPONDING` after 8 s of silence; the final answer must come from the whole turn, and the 50-event cap must raise a `notice`.
- **A7 machines and secrets:** the live app runs a frozen release (`~/Library/Application Support/VoiceControl/releases/<timestamp>`), `uv run voicectl` from the repo runs the dev profile (no hotkeys, mic or voice); never overwrite `config.yaml`, `pkill` Phoenix, start a second model server, or release the app. The model server listens only on the Spark's `127.0.0.1:8000`. Never print `.env` values.
- **A8 small:** one change, one test, one commit; commit and push to `single-mode` after the checks pass.

## B1 to B7 applied (the Prometheus test ladder)
| Level | Prometheus command or method |
|---|---|
| 1 Unit | `uv run pytest tests/ -q` with a fake browser or model |
| 2 Contract | `validate_event` on every event; `tests/test_api.py` checks that Swift command names equal `api/protocol.py` |
| 3 Integration | `PrometheusBrowserAgent.stream_turn(...)` with a fake model, fake browser and an event recorder; assert the events, prompts and clicks |
| 4 Real dependency | the real Qwen (vLLM is local on the Spark, `localhost:8000`) against a local test page: text task, risky click (deny and approve), `interrupt()` timing |
| 5 End to end | Mac only: cut a release, widget, voice loop (Ctrl+F10), Esc, Phoenix UI, logged-in sites |
- **B3 failures:** denied approval, reworded retries, interrupt about 2 s into a long turn, missing element, empty final text.
- **B4 isolation:** `tests/conftest.py` sets `LITELLM_MODE=PRODUCTION`; use temporary memory files and ports, never port 8765 (the live app) or Phoenix on 6006; Spark runs mark macOS-only tests `skipif`. Whole-suite baseline on the Mac: 333 passed, 0 failed. A new test file once broke an old one only when both ran.
- **B5 checks that can fail:** `scripts/check.sh` once printed "ALL CHECKS PASSED" with a 3/4 result; it now exits 1 on failure (proven by breaking the slot router). Lint: `uv tool run ruff check --select F,E9,B <files>`.
- **B6 instructions:** a test script called `agent.run()` which does not exist; a Mac setup message would have overwritten `config.yaml`. Run every command in a clean shell first.
- **B7 measure:** the evaluation set (`scripts/run_eval.py`): Qwen 25/25 on synthetic tasks; the Claude comparison is still pending.

## What the Mac review runs on every round (check first)
Whole suite twice; your commands as written; a real turn with an event recorder; risky click deny and approve on a local page; interrupt timing; the text task for a clean answer;
an importer check for new modules; lint and a scan of the diff for secrets.

## Where Prometheus stands
See `docs/status/BUILD_PHASES.md`. Open: **Phase 6 item E** (the agent must publish the widget events from its real tool calls and use the safety gate). Then Phase 7 (testing on the Mac), then Phase 8 (deployment).
