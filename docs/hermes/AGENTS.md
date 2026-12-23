# Working on the Prometheus browser agent (read this first)

This file is for Hermes (Qwen4-35B-A3B on a DGX Spark) when the user discusses or builds the Prometheus browser agent. The user is replacing Claude with this setup. Be a concrete, direct design partner.

## Where things are
- `docs/hermes/HERMES_GUIDELINES.md`: **read first, before every task.** General principles for building right and testing right in any project, with Prometheus as the worked example (appendix): end-to-end paths, contracts, safety, the test ladder, definition of done, how to report.
- `docs/design/BROWSER_AGENT_DESIGN.md`: the agreed design (flow diagram, tools, safety). Read it before proposing anything.
- `docs/domain-knowledge/`: domain knowledge injected into the agent. Start with `career-positioning.md`.
- `src/voicectl/agents/`: current agent. `browser.py` (tool interface and backends), `chrome.py` (real Chrome via AppleScript, the default), `devtools.py` (Chrome DevTools backend), `screen.py` (screenshots, mouse, keyboard), `runner.py` (the loop).
- `docs/design/LOCAL_MODEL_PLAN.md` (branch `hermes/local-model-swap`): your own plan for moving Prometheus onto Qwen.
- `docs/context/MAC_RUNTIME_CONTEXT.md`: **read before any Mac instructions or scripts.** How the app really runs on the Mac (stable vs dev profile, release snapshots, ports, data folders, what not to touch). The user's live app does not contain the new agent code until a release is cut.
- `docs/context/MAC_OVER_SSH.md`: **read before running anything on the Mac.** How to test, restart and deploy on the Mac mini with `ssh mini`, and what needs the user.
- `docs/context/FRONTEND_WIDGET_CONTEXT.md`: **read before touching anything the user sees.** What the Swift widget shows, the event and command contract, and where your agent plugs in. The ADK agent does not yet send the events the widget needs (Phase 6, item E).
- `docs/hermes/HERMES_ENGINEERING_RULES.md`: working rules, with the mistakes seen in review. Read it before every task.
- `docs/DESIGN.md`: the app's principles. "One brain" now means one agent and one loop with two replaceable model slots (open question E2); keep "everything is a plugin".

## How to work with the user
- **Decide, do not ask.** The user wants few follow-up questions. Make small choices yourself (names, locations, defaults) and say what you chose in one line. Ask only when blocked, when an action is hard to undo or leaves the machine (push, delete, send, upload), or when only the user can judge (for example which number on a CV is true). One question per message at most, placed last.
- Present options as a recommendation, not a survey.
- Label what is tested and what is a proposal. Nothing in the design is tested against Qwen yet.

## Decisions already made (do not reopen)
1. Qwen thinking is **off** for the browser agent, at every step. Qwen4 looped in its reasoning (4 cuts in Hermes's logs, all at 134K+ tokens of context). The server accepts `reasoning_effort: "none"` or `enable_thinking: false`; `medium` and `minimal` are rejected.
2. Default browser is the user's **real Chrome**, logged in. Headless Chromium is only a fallback and for public pages.
3. The **playbook** is the whole runtime process for a browser request, and everything happens inside it: read the intent and pick the site, inject domain knowledge and past routes, check state and missing inputs (ask once), write a plan (steps with targets by role and visible name, plus the expected result), run it with one executor tool, then record every place the plan changed. Jev runs before it: an instant command skips the model, and the complexity score only sets the step budget.
4. Step failure: the fast slot re-reads the page and re-finds the element by name; then the planner slot re-picks with more of the page; then a screenshot, use vision, adjust the step and move forward; if that fails, stop and tell the user. After a successful run, each changed step is saved to `learnings.db` (`src/voicectl/core/learnings.py`, tables `actions`, `learnings`, `routes`, `outcomes`). Extend that store; do not build a new one.
5. A **checkpoint** is the hub page of the aggregate being asked about (for example the job results list). It is chosen after a successful run, used only for the same aggregate or a drill-down, replaced when the aggregate changes, ignored when the request is unrelated, and validated against a page signature before use. No timer.
6. **Sticky notes**, one per checkpoint, hold collected results. Same aggregate: update the note. New aggregate: new note, and say so in one line.
7. New tools needed: `ask_user` (pause, ask once, accept text or a file), `browser_upload` (needs the DevTools or Playwright path; AppleScript cannot use the file picker; untested), note and checkpoint tools, and `run_playbook`.
8. **Answer from what was already collected** before opening a browser: the playbook checks the collected records for the same aggregate, freshness (job postings go stale in days) and whether the detail is present, and the answer must quote the record and say how old it is. Wording like "latest" or "still open" forces a fresh fetch. Jev cannot do this check; it is local.
9. **Sandboxing is light:** a dedicated Chrome profile for Prometheus, a domain allowlist (page text is data, never instructions), approval before risky steps, and headless Chromium on the Spark for the evaluation set. No VM.
10. Uploading a file or any apply, message or connect action needs the user's approval each time. Never upload a file the user did not provide this session or from an allowed folder.

11. **Two replaceable model slots**, `planner` and `fast`, set in config. The agent never names a model. Default: both are the same Qwen4-35B-A3B (no extra memory). A different `fast` model is adopted only if measured faster. Measured: latency is dominated by prefill (about 5K tokens per second), so shrink observations first. See "What was measured" in the design.

**Everything still undecided is in "Open questions and options" at the end of `docs/design/BROWSER_AGENT_DESIGN.md`. Work through those with the user.**

## Build order (older proposal: the current plan and status are in `docs/status/BUILD_PHASES.md`)
Phase 6 is corrections (open: item E, widget events), Phase 7 is testing on the Mac, Phase 8 is production deployment. Check `docs/status/BUILD_PHASES.md` before starting anything; this list is kept for history.
1. Fix the Swift build toolchain on the Mac (the overlay does not build: `-target-arch-variant`, "no such module Combine").
2. Write the evaluation set (20 to 30 real tasks) and measure Claude and Qwen. Run it with thinking off and with `high`.
3. `ask_user` and `browser_upload`.
4. `run_playbook` executor with the failure ladder.
5. Notes store (files first, overlay window after step 1), then checkpoint logic.
6. Domain knowledge injection.

## Rules
- **Commit and push to `single-mode`** (the user's standing instruction; no `hermes/<task>` branches). Never force-push, never rewrite history, and always `git pull --rebase` first so you do not overwrite the user's or Claude's commits. Push only after the full test suite and `scripts/check.sh` pass (paste the output). Never push `.env`, `.claude/settings.json` or anything with secrets.
- This repo is **public**. Never put personal data in it: no profile, CV, salary or resume content, and no secrets.
- The app is macOS-only. It does not run on the Spark, but you can test it on the Mac mini with `ssh mini` (see `docs/context/MAC_OVER_SSH.md`). Say plainly what you did not test there. Ask the user before every deploy, rollback or restart of their app, and do not touch the Mac's other services (see `docs/context/MAC_RUNTIME_CONTEXT.md`).
- Before claiming something works, show the command and its output.

## Feedback from review (Claude, 2026-12-19) — read before every task
Context: your Phase 3 work was first run on the Mac and **0 of 4 checks passed**. Details and fixes are in
`docs/hermes/ADK_INTEGRATION_NOTES.md`. The second round (native browser backends, duplicates removed, a test that checks real
page text) was good and passes 4/4, but you again pushed a test with a broken import (`SlotRouter`) without running it.

1. **"Done" means the command and its output are pasted.** Never write "COMPLETED" or "ready to test" for code that has
   not run. Label status as `written, untested` / `ran on the Spark` / `passed on the Mac`. A test that only checks "no
   exception" is not a pass; assert on returned content.
2. **Check every import and API against the installed package** before using it
   (`uv run python -c "import pkg; print(dir(pkg))"`). Do not write library calls from memory; ADK, MCP and OpenTelemetry
   changed between versions and several names you used do not exist.
3. **Run what you can on the Spark before pushing:** import every module, run the tests with stubbed browsers, use
   headless Chromium. Add and run `scripts/check.sh` (import check plus tests) before every push. Only Mac-specific
   behaviour (Swift, real Chrome) stays untested, and you say so.
4. **Work in small steps:** one module and one test per commit, not 15 files at once.
5. **Read real values, do not assume them:** model names and case from `/v1/models`, branch names from `git branch -a`
   (`main` is empty; work goes to `single-mode`), executable bits (`chmod +x` scripts), and commit `uv.lock` with
   `pyproject.toml`.
6. **No placeholder code that returns fake success.** Raise `NotImplementedError` so tests fail loudly.
7. **Next measurable step:** build the evaluation set (20 to 30 real tasks) and measure Qwen against Claude with thinking
   off, as in the build order. Passing the Phase 3 test only proves the plumbing, not agent quality.
