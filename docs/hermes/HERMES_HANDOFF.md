# Hand-off to Hermes (2026-12-20)

Read `docs/hermes/AGENTS.md`, `docs/hermes/HERMES_GUIDELINES.md`, `docs/hermes/HERMES_ENGINEERING_RULES.md` and
`docs/context/MAC_RUNTIME_CONTEXT.md` first. This file is the current state and the work that is yours.

## Who does what
- **Hermes (Spark, Linux, no display):** all code that is not Mac-specific: the agent, planner, playbook, tools, tests,
  evaluation set, docs for them. Since 2026-12-23 you can also test on the Mac mini over SSH: read
  `docs/context/MAC_OVER_SSH.md`. Say what is `written, untested`, `ran on the Spark`, or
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
### 1. The plan fails at step 1 on every request (FIXED in 784ebfe, verified on the Air)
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

### 1a. One failed browser step ends the whole turn (FIXED in 1a5da85, verified on the Air)
- **Symptom:** "get me a pizza" ran goto Google, type "pizza recipe" (approved), goto a recipe page, scroll, then
  `click: Jump to recipe section` failed and the turn stopped with `Error: No such element; call browser_read again.`
- **Log (daemon.log, 19:15:39 to 19:15:54):** `LookupError: No such element; call browser_read again.` raised from
  `self.browser.click(index)`, then `Root node prometheus_browser_agent failed` (`DynamicNodeFailError`), then
  `Error in stream_turn`.
- **Root cause:** Qwen clicked an element index from an old `browser_read` after navigating and scrolling. That is a
  normal mistake the model can recover from, and the error text even says how. But every browser tool in `_create_tools`
  (`src/voicectl/agents/google_adk_agent.py`: `browser_goto`, `browser_read`, `browser_click`, `browser_type`,
  `browser_scroll`, `browser_back`, `browser_forward`, `browser_screenshot`) marks the step failed and then re-raises
  (`except Exception: ...; raise`). Google ADK treats an exception raised inside a tool as fatal for the node, so the model
  never sees the error.
- **Needed:**
  1. The tools return the failure to the model as their result (for example `"Failed: <error>"`), still publishing the
     failed step to the card, so the model can re-read the page and retry.
  2. Guard against loops: the 50-event limit in `stream_turn` exists; consider also stopping after N failures in a row with
     a clear spoken message.
  3. Consider having `browser_click`/`browser_type` refuse an index from a read taken before the last navigation or
     scroll (or re-read automatically), since stale indices are the common cause.
  4. Tests: a tool whose backend raises returns a "Failed: ..." string and the turn continues; the step is marked failed.
- Related: when the turn does end on an error, the user hears nothing useful. Make the spoken/final text say what failed.

### 1b. Clicks fail on most real sites: element numbers vanish after the page re-renders (FIXED by Claude, see 1g)
- **Symptom:** "open google.com and give me the recipe for a pizza" (daemon.log 20:00:56 to 20:01:51). The turn no longer
  dies (1a works), but 4 of 5 clicks failed with `No such element; call browser_read again.`, including clicks made
  right after a fresh read. The agent wandered across Bing, Simply Recipes, Taste of Home and Allrecipes for 57 s.
- **Root cause (reproduced by Claude, headless Playwright):** `READ_JS` in `src/voicectl/agents/browser.py` stamps
  `data-vc="N"` on elements, and `click`/`type` look them up by that attribute. Bing (and other script-heavy pages)
  re-render after `domcontentloaded` and replace those nodes. On `bing.com/search?q=pizza+recipe` the Simply Recipes result was
  `[17]` in the read, and 2 s later `[data-vc="17"]` no longer existed, so the click failed. Re-reading does not help
  for long, because the page keeps changing.
- **Needed:**
  1. Keep the last read's element list (tag, label, href, type) in the backend. When `[data-vc=N]` is missing, re-run
     `READ_JS` and click the element with the same tag+label (+href for links). Raise only if nothing matches.
  2. Wait for the page to settle before reading (for example `wait_for_load_state("load")` with a short cap, or until the
     element count stops changing).
  3. Tests with a fake page that replaces its DOM after load (`scripts/serve_fake_site.py` can serve one).
  4. Same check for `ChromeBrowser` / `DevToolsBrowser` if they use the same numbering.

### 1c. The run ended with an empty answer (FIXED by Claude, fallback only; see below)
- **Symptom:** after 25 model calls the turn finished with `result {'text': ''}`. It did not hit the 50-event limit or the
  3-failures cap (neither log line appears). The user saw and heard no final answer to "give me the recipe".
- **Likely cause:** `stream_turn` takes `final` only from the LAST event's text parts. If Qwen's last message has no
  text (empty content, or only reasoning), `final` is empty. Not confirmed, because the final event is not logged.
- **Needed:** log the final event's parts (text length, function calls); fall back to the last non-empty text of the
  turn; if there is none, say what was done (for example the last page reached) instead of nothing.

### 1d. The plan tool sets the widget to idle while the agent is still working (FIXED by Claude)
- In the same run, the plan tool failed at "Click 'Google Search'" and published `state idle` (20:01:03), while the agent
  went on for another 48 s. The widget shows idle during real work. Only `stream_turn` should go idle at the end.

### 1e. The checklist freezes when the plan fails and the agent carries on without it (FIXED by Claude, except point 3)
- **Symptom (user report, daemon.log 20:14:30 to 20:15:07):** the checklist card shows the plan's steps ("Type 'best pizza
  recipe' into 'q'" skipped, "Click 'Google Search'", "Scroll down", "Click 'recipe link'" still pending) while the
  browser is on Bing, then Simply Recipes, then Taste of Home. The card never changes after 20:14:36.
- **Cause:** the checklist only comes from the `plan` tool (`_emit_checklist`, and `update_checklist_status` inside
  `plan`). The plan failed at step 2 (`Element 'q' not found`: the planner used the input's name attribute as its target,
  but the executor matches visible labels). The model then went on with `browser_goto`/`browser_click`/`browser_scroll`
  directly. Those tools publish `step` events but never touch `self.checklist`, so the card stays on the dead plan.
- **Needed:**
  1. When a plan stops early, mark its remaining items `skipped` (or replace the card) so it does not look like work in
     progress.
  2. While the model works with the direct tools, keep the card in sync: append each tool step as an item
     (`in_progress` then `done`/`failed`), or rebuild the plan from the page the model is on.
  3. Planner targets must be visible text (a label, placeholder or button text), not a name attribute like `q`. Or the
     executor should also match `name`/`placeholder`/`aria-label`.
  4. A test that the card never shows `pending` items from a plan that has stopped.
- Same run: the answer was empty again (`result {'text': ''}` at 20:15:07, see 1c). The Edge voice error is gone (v4 has edge-tts 7.4.2).

**Done by Claude for 1c, 1d and 1e (do not redo; review welcome).** All in `src/voicectl/agents/google_adk_agent.py`,
tests in `tests/test_checklist_sync.py` (all 5 fail on the old code):
- Every direct browser tool publishes its step through `_step(text, status)`. That keeps the card in sync live: the item
  shows `in_progress`, then `done` or `failed`, in place. Outside a plan only; `_in_plan` is set while the plan executor
  runs, because its own status callback drives the card then. `read page` and `screenshot` are not shown. The card is
  capped at 12 items, the summary is "Working on: <task>", and it is reset at the start of each turn.
- When a plan stops early, `_close_plan` marks its pending/in-progress items `skipped`.
- The plan tool no longer publishes `state idle` (1d); only `stream_turn` goes idle at the end.
- 1c: if the last event has no text, `final` falls back to the last text the model said this turn. If there is none, it
  falls back to "I stopped on <page>". It logs the parts of the empty final event, so the real cause can be confirmed from
  daemon.log. **Root cause found and fixed (a3187cf):** `google_adk_agent.py` defined its own `TextStart`/`TextDelta`/
  `TextEnd`/`Finished`, and the Prometheus voice mode matches against `voicectl.agents.runner`'s classes, so every Qwen
  answer was dropped (nothing spoken, result `''`). It now imports the runner's classes; a test pins that.
- Card labels: "Go to simplyrecipes.com" (site, not full URL, also for plan items) and "Click JUMP TO RECIPE button"
  (a leading "Click on the" from the model is dropped). The widget has a new `failed` status (red cross).
- **Still yours from 1e:** ~~point 3, planner targets must be visible text, not a name attribute like `q`~~
  **FIXED in f0d63c2** (the `_generate_plan` prompt now demands visible-text targets and forbids name attributes,
  ids and CSS selectors; `tests/test_plan_scope.py`). Also 1b (clicks on re-rendering pages) — done by Claude in 710adda.

### 1f. Results: answers become a sticky note on screen (Claude builds the note; Hermes shapes what goes in it) — agent side FIXED in 4ada8bd
Evidence: "find relevant roles for me based on my LinkedIn profile" (Air, release v9, daemon.log 21:31:17 to 21:33:56).
It worked: Qwen opened the user's LinkedIn (their own Chrome, signed in), searched Jobs and answered with 13 roles. But:
- The answer took about 2 minutes after the last step, because a 13-item Markdown list was generated and then read aloud.
- It opened with "Perfect! I've found excellent job matches for you. Let me compile...", which breaks the prompt's
  "lead with the outcome" rule.
- No links: the user cannot open any of the 13 postings.
- The location filter was never set (the "All filters" click failed, item 1b), so results mixed Seattle and New York, and the
  answer did not say so.

**What Claude is building (do not build it too):** a sticky note window in the widget. The daemon publishes a `note`
event `{title, markdown}`; the widget renders headings, lists, bold and `[links](url)` (opening in the user's Chrome),
with Copy, Save (Markdown to `~/Documents/Prometheus/`) and Pin. Until your part lands, the voice mode turns any long or
list-shaped final answer into a note automatically and speaks only the opening sentences.

**Built by Claude (commit after 2b44f74):** `overlay/Sources/VoiceOverlay/Notes.swift` (note window, Markdown subset:
headings, `-`/`1.` lists with indentation, bold/italic/code, `[links](url)`, `|` tables, `---`), the `note` event in
`api/events.py` and DESIGN.md, and in `modes/prometheus.py`: `note_for()` (3+ list/heading lines or over 700 chars),
`spoken_summary()`, and `_Voice` stopping speech at the first list/heading line, then saying "I've put the details on a
note." Tests: `tests/test_note.py`. **Hook for your `finish` tool:** set `self.note_published = True` when it publishes a
`note` (reset it to False at the start of `stream_turn`); the voice mode then skips its automatic note so there is
never a second one.

**Yours, in `prompts/agent_prompt.txt` and `google_adk_agent.py`:**
1. A `finish(summary: str, title: str = "", details_markdown: str = "", not_done: str = "")` tool the model calls once at
   the end of a task with results. It publishes `bus.publish("note", title=..., markdown=details_markdown +
   (not_done as a final "## Not done" section))` and returns; `summary` (1 or 2 spoken sentences, outcome first)
   becomes the turn's final text. Plain chat answers do not use it.
2. The note format: one Markdown list item per result, with the link first and the facts after it, for example
   `- [AI Engineer - VP](https://www.linkedin.com/jobs/view/123) Morgan Stanley, New York, $180K-$240K. Fits: led
   agentic systems in wealth management.` Group under `##` headings only when there are more than 6 items. No "Perfect!",
   no preamble.
3. Collect each item's URL from the page (`href` is in the element list of `browser_read`). No result without a link
   when the page has one.
4. `not_done`: anything asked for and not achieved, in plain words ("Couldn't set the location to New York; some
   results are in Seattle."). This one would have caught the location filter.
5. Tests: `finish` publishes one `note` event with the expected Markdown; the final text is the summary; a task with a
   failed step it gave up on lists it under "Not done".
- **Done in 4ada8bd (Spark-side, `passed on the Mac` pending):** the `finish` tool, the `note_published` hook the voice mode
  already reads (`modes/prometheus.py`), the per-turn reset, and the summary-as-final-text/spoken logic are all in
  `google_adk_agent.py`; `prompts/qwen_agent_prompt.txt` tells the model when and how to call it. `tests/test_finish_tool.py`
  (7 tests) drives the real tool and the real `stream_turn`. The approval gate and RISKY_WORDS are untouched. The note
  widget and the `note` event were already built by Claude (93fe46d); this only wires the agent into them.
- **E2E verified on Spark** (Hermes, 2026-12-21): real Qwen via local vLLM + headless Chromium + local job board
  (`scripts/serve_fake_site.py`), driving `PrometheusBrowserAgent` directly. Results task -> one `note` event with
  link-first items, `summary` spoken verbatim, no preamble; simple read -> no note (correct); approval gate fired on
  `browser_type` and the model recovered via a direct URL. Two findings: (a) the note-title fallback cut through a word
  at 80 chars because the prompt never mentioned `title` — fixed in `f1b33ac` (word-boundary cut + the prompt now tells
  the model to pass a short title). (b) `browser_type` with `submit=True` always asks approval, even for a harmless
  search box — that is pre-existing gate design and was NOT changed; the owner should decide whether that friction is
  wanted. Also: the mini's live app is release **v14** (widget + daemon) and the repo is newer — the live app only gets
  this code after a deploy, which per `MAC_OVER_SSH.md` always needs the user's go-ahead.

### 1h. Browser agent: what broke complex requests, and what changed (Claude, 2026-12-21)

Recorded real runs (real Chrome + Qwen) and fixed the causes; all general, nothing site-specific in code:
- Page reads sent the top 3,500 chars wherever the page was scrolled, so scrolling showed nothing new. Reads now give
  the text on screen from the scroll position plus a POSITION line; scrolling moves inner panels too (LinkedIn job list).
- Qwen narrated before every tool call, copied that sentence on every step (8x) and then degraded into tool-call markup
  as text. Working replies now carry no words (qwen_toolcalls.py); malformed text calls are recovered; markup is stripped.
- The voice mode's <TaskComplexity> hint (written for Claude: checklist_set, narrate) is replaced for Qwen by the
  checklist's own goals, so the agent follows the plan the user sees. An action answered with no tool call is nudged once.
- New browser_find (Cmd+F; scrolls on for lazily built sections). Repeating an action is flagged, a third time fails.
- Step budget per request: 15 browser steps (40 for explicitly big requests), warned at 3 left, then asked for the answer.
- Chrome: tab lookup by id (no "Invalid index" when tabs change); page-load wait capped at 12 s.
- Site skills: prompts/sites/<site>.md, added when the request names the site or the agent lands on it
  (src/voicectl/agents/site_skills.py). docs/domain-knowledge/ is untouched; worth folding into this.

### 1g. Done by Claude on 2026-12-20 (do not redo; review welcome). Works on any site, nothing site-specific in code
- **1b fixed (`agents/browser.py`, `agents/chrome.py`):** `READ_JS` keeps a description of each numbered element in
  `window.__vcReg`; `FIND_JS` (used by `click_js`, `type_js` and Playwright's `_find`) finds the same element again by
  tag + link target or label/name/aria-label when the page redrew itself and dropped `data-vc`. Both backends wait until
  the page stops changing (`SETTLE_JS`, at most ~2 s) before reading. Missing elements now say so in words the model
  can act on (`MISSING_HELP`).
- **The Qwen agent finally gets real instructions:** `_create_agent` used a fixed 4-line string ("ALWAYS use the plan
  tool") and never read `prompts/`. It now uses `prompts/qwen_agent_prompt.txt` via `_qwen_instruction()` (a callable,
  so ADK does not treat braces as state placeholders), plus the user's remembered facts. It covers: act only by
  numbers from the latest result, open links via browser_goto, prefer direct URLs, never repeat a failed action, stop at
  sign-in/robot checks, stay on the named site, and the answer format (outcome first, one linked item per result, "## Not done").
- **The plan tool is no longer offered** (config `agent.adk.plan_tool: true` brings it back). Its rigid up-front steps
  ("Type into 'q'") caused most plan failures and the mechanical checklist.
- **Checklist = goals, not clicks (`agents/milestones.py`):** a small background call plans 2-5 goals; after each action
  another background call (one in flight, coalesced) ticks them off; at the end a last check sees the answer and the rest
  is marked skipped. Never blocks the agent (tested). The "now doing" line shows real actions in plain words; reads and
  scrolls are hidden unless they fail.
- `modes/prometheus.py`: `tidy_answer()` splits headings/lists glued to a sentence; `spoken_summary()` drops "Let me...".
- Verified live in the user's Chrome with Qwen: LinkedIn jobs (49 s, links, no click failures), a pizza recipe across 3
  sites (74 s, "Jump to recipe" clicks that always failed now work), GitHub repos (10 s). Checklist ticked live in all.
- **Still yours:** ~~1f's `finish` tool (structured note)~~ — done in 4ada8bd (see 1f above). Answer quality (the GitHub
  run missed Django/FastAPI because of the search it chose) is still open; it needs evaluation runs, not a code fix.

### 2. Everything after step 1 is untested against real pages
Typing into the search box, clicking results, scrolling and the approval prompts have never run on a live page with Qwen.
Once item 1 is fixed, give the user a short script of requests to try (search, open a result, a request that needs approval)
and the exact log lines to send back (`scripts/export_context.sh`).

### 3. Checklist shows steps the agent never meant to take (FIXED in f0d63c2, Spark-side)
The 14-step card included "Checkout", "Add to Cart" and "Type user's delivery address" for a request that only said to go to
a site. Plans for ordering should stop at the approval step; check how `require_approval` and the plan tool interact
(`tests/` has strict-xfail specs for the plan tool).
- **Done in f0d63c2:** the `_generate_plan` prompt now plans only what the user asked, stops ordering plans at the approval
  step, and caps plans at 8 steps (truncation is announced via a `notice` event, never silent). The approval gate and
  `_verify` semantics are untouched. No xfail markers were found in `tests/` — the strict-xfail specs this item mentioned
  do not exist in the repo; `tests/test_plan_scope.py` is the contract now. The plan tool itself is opt-in since 710adda
  (`agent.adk.plan_tool: true`), so the default path no longer builds rigid step cards at all.

## How to get evidence from the Mac
Ask the user to run `scripts/export_context.sh` (prints and copies release, config keys, health and the log tail) and to
send a screenshot (see `docs/context/SCREENSHOTS.md`). Do not ask them to paste whole logs.

## Already done by Claude today (do not redo)
- `edge-tts` 7.2.8 -> 7.4.2 in `uv.lock`: Microsoft's service rejected the old one with 403, so every reply fell back to
  the system voice. `av` 19.0.1 (yanked: memory corruption decoding audio) -> 19.1.0.
- `scripts/build_app.sh` builds with `/usr/bin/swift`; the Swift build works with swiftly first on PATH.
- `HALLUCINATIONS` in `src/voicectl/stt/openai_api.py` no longer drops transcripts containing `.com` or `www.`.
- Docs regrouped (see `docs/README.md`); all in-repo paths were rewritten.
