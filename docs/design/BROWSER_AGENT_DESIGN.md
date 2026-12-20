# Prometheus browser agent: High-Level Design (HLD)

**Status:** design with open questions. Only the speed numbers in "What was measured" have been tested; everything else is a proposal and has not been run against Qwen.
**Context:** moving Prometheus off Claude onto local models served by vLLM on the DGX Spark. Related documents: `docs/design/LOCAL_MODEL_PLAN.md` and `docs/design/LLM_CONNECTION_ARCHITECTURE.md` (branch `hermes/local-model-swap`), `docs/DESIGN.md` (app principles), `docs/hermes/AGENTS.md` (short brief for working on this).
**How to read this:** decisions are stated plainly. Anything undecided is in **Open questions and options** at the end, each with options, a recommendation and how to decide it. Work through those with Hermes.

## Agent Framework Decision

**Decision (2026-12-19):** Use **Google ADK** (Agent Development Kit) for the browser agent.

**Why:**
- Native MCP browser support (Playwright integration)
- Multi-agent orchestration (planner + fast slot design)
- Built-in debugging (`adk web`) for visual inspection
- Phoenix telemetry integration (already set up in Prometheus)
- State management and artifact storage for screenshots and scraped data

**Architecture:**
```
Prometheus (macOS)
  ↓
Google ADK (agent loop)
  ↓
LiteLLM (routing)
  ↓
vLLM (http://localhost:8000/v1 via SSH tunnel)
  ↓
Qwen4-35B-A3B (DGX Spark)
  ↓
MCP Browser Integration (Playwright)
  ↓
Chrome (logged-in profile)
```

## The idea in one paragraph
The user is in agent mode and browser mode. Speech is transcribed and goes through Jev where it helps (an instant command skips the model, and a complexity score sets the step budget). Once it is clear the request needs the browser, **a playbook takes over and everything else happens inside it**: it works out which site the request is about, injects the domain knowledge for it, checks whether the answer is already collected, checks the starting state and any missing inputs, writes a plan, and runs the plan step by step. When a step fails there is a short fallback ladder ending in a screenshot. After a successful run, every place where the plan had to change is recorded in the learnings database, so the next plan starts better.

## Two replaceable model slots
The agent talks to **two model slots**, never to a model by name. Each slot is configuration, so either can be the same model as the other or a different one.

```yaml
models:
  planner:                 # plans, re-plans, handles vision and hard cases
    endpoint: http://localhost:8000/v1      # SSH tunnel to the Spark
    model: Qwen4-35B-A3B
    thinking: off
    vision: true
  fast:                    # small judgement calls and quick chat
    endpoint: http://localhost:8000/v1      # same server by default
    model: Qwen4-35B-A3B                    # or a different, smaller model
    thinking: off
    vision: false
```
Each slot declares what it can do (vision, context length, tool-call parser), so the agent never sends a screenshot to a slot that cannot read one.

| Job | Slot | Why |
|-----|------|-----|
| Read the intent, detect the site | fast | short classification |
| Already collected? Answer from records | fast | small prompt, quote required |
| Write or re-write the plan | planner | needs the most reasoning |
| Pick one element out of several that match | fast, then escalate | the classic small-model job |
| Screenshot and vision fallback | planner | needs vision |
| Quick chat reply | fast | cheap |

**Default: both slots point at the same Qwen4-35B-A3B.** That adds no memory and no new failure mode, and the code path for two models is already in place. A different `fast` model is switched in only if the measurements below show it pays off. If both slots are the same model, "escalate to the planner" simply means retrying with more context and the planner prompt.

**Decision (2026-12-19):** Start with same Qwen4-35B-A3B in both slots. Keep the two-slot design for future flexibility. Only switch to a smaller model if evaluation shows the fast slot's calls are a large share of time.

## What was measured (the big model only)
Qwen4-35B-A3B, standard mode (vLLM), thinking off, temperature 0, every page unique so nothing is cached, one request at a time, on the Spark, 2026-12-19:

| Prompt tokens | Output tokens | Latency |
|---------------|---------------|---------|
| 741 | 10 | 0.32 s |
| 737 | 60 | 0.77 s |
| 5,223 | 10 | 1.24 s |
| 5,110 | 60 | 1.69 s |
| 20,289 | 10 | 4.37 s |
| 20,365 | 60 | 4.83 s |
| 50,527 | 60 | 11.21 s |

Derived: **decode about 110 tokens per second** (9 ms per token) and **uncached prefill about 4,800 to 5,000 tokens per second**. A repeated prompt with a warm cache answered a 400-token prompt in 0.13 s, so prefix caching works for the fixed part of the prompt.

What this says:
- **A browser step is dominated by reading the page,** not by the model's size. A 3,000-token observation is about 0.6 s of prefill, plus about 0.4 s to write a 40-token tool call, so **roughly 1 to 1.5 s per model call** (my estimate from these figures). That is in line with Hermes's earlier figure of 1.6 to 3.1 s per action, which was probably measured with larger prompts.
- **The biggest levers are fewer and smaller model calls:** the playbook (plan once, run steps in code), observations that return only what changed, and a stable prompt prefix for the cache. A smaller model helps only if it is faster per token than this one.
- **The caveats:** synthetic random text, one request at a time, and no real pages yet. Natural text may speed up decoding (the draft model guesses better). Nothing has been measured for any small model, because none is installed on the Spark.

**Why a small dense model may not be faster here (expectation, unmeasured):** Qwen4-35B-A3B activates about 3B parameters per token, stored at 4 bits. A dense 8B model has about 2.7 times as many active parameters. Prefill is limited by compute and decode by memory bandwidth, so on this machine an 8B dense model should be slower per token, not faster. A faster `fast` slot would need fewer active parameters (a dense model of about 3B or less, or a small mixture-of-experts model) or the same model with shorter prompts. This is why the default is the same model for both slots, and why the open questions below ask for measurements first.

## Dual-Model Architecture

**Problem:** Current flow is too slow for "lightning fast" browser interactions (1.6-3.1s per action).

**Solution:** Hierarchical approach with two models:
- **Big model (Qwen4-35B-A3B):** Handles complex planning, breaks down multi-step tasks, handles domain knowledge injection (RAG), handles escalation
- **Small model (Qwen3-8B):** Handles simple browser actions (0.1-0.2s per action), quick chat replies, intent classification

```mermaid
flowchart TB
    VOICE["Voice request"] --> STT["Whisper STT"]
    STT --> BIG["Qwen4-35B-A3B<br/>(planner)"]
    
    BIG -->|"Break down"| SUBTASKS["Subtasks"]
    SUBTASKS --> SMALL["Qwen3-8B<br/>(executor)"]
    
    SMALL -->|"Success?"| CHECK{"Result?"}
    CHECK -->|"Yes"| CONTINUE["Continue"]
    CHECK -->|"No"| ESCALATE["Escalate to big model"]
    
    ESCALATE --> BIG
    CONTINUE --> LEARN["Store in learnings.db"]
    
    style BIG fill:#e0e7ff,color:#0f172a
    style SMALL fill:#dcfce7,color:#0f172a
    style LEARN fill:#fef3c7,color:#0f172a
```

### The Learning Architecture

**Two types of learnings:**

1. **General learnings (browser-level):**
   - "Clicking button X in Chromium works"
   - "Scrolling with method Y is faster"
   - **Applies to all domains**

2. **Domain-specific learnings:**
   - "LinkedIn job search needs this filter sequence"
   - "Gmail compose button is at this location"
   - **Applies only to specific domains**

```mermaid
flowchart TB
    subgraph DB["learnings.db"]
        GENERAL["General Learnings<br/>- browser_actions<br/>- performance_patterns<br/>- reliability_patterns"]
        
        DOMAIN["Domain Learnings<br/>- linkedin<br/>- gmail<br/>- github"]
        
        ESCALATION["Escalation Patterns<br/>- when_small_model_fails<br/>- when_big_model_helps"]
    end
    
    REQUEST["New Request"] --> DETECT["Detect Domain"]
    DETECT --> INJECT["Inject Learnings"]
    
    INJECT --> GENERAL
    INJECT --> DOMAIN
    
    style DB fill:#f6f8fa,color:#0f172a
    style INJECT fill:#fef3c7,color:#0f172a
```

### The Continuous Learning Loop

```mermaid
flowchart TB
    SESSION1["Session 1"] --> TASK1["Task: Search LinkedIn"]
    TASK1 --> FAIL1["Small model fails"]
    FAIL1 --> ESCALATE1["Escalate to big model"]
    ESCALATE1 --> STORE1["Store: 'LinkedIn filters need JavaScript click'"]
    
    SESSION2["Session 2"] --> TASK2["Task: Search LinkedIn"]
    TASK2 --> SUCCESS2["Small model succeeds"]
    SUCCESS2 --> STORE2["Store: 'JavaScript click works'"]
    
    SESSION3["Session 3"] --> TASK3["Task: Search LinkedIn"]
    TASK3 --> IMMEDIATE["Small model succeeds immediately"]
    
    style SESSION1 fill:#e0e7ff,color:#0f172a
    style SESSION2 fill:#e0e7ff,color:#0f172a
    style SESSION3 fill:#dcfce7,color:#0f172a
```

### The Vector Database for Domain Files

```mermaid
flowchart TB
    REQUEST["User: 'Search for ML jobs on LinkedIn'"] --> VECTOR["Compute vector"]
    VECTOR --> SIMILARITY["Cosine similarity"]
    
    SIMILARITY --> TOP3["Top 3 relevant domain files"]
    TOP3 --> INJECT["Inject into prompt"]
    
    INJECT --> PROMPT["Prompt with:<br/>- Domain-specific learnings<br/>- General learnings<br/>- Task"]
    
    style REQUEST fill:#e1f5ff,color:#0f172a
    style PROMPT fill:#fef3c7,color:#0f172a
```

### Telemetry: Phoenix (Arize)

**Already set up in the codebase:**

```yaml
telemetry:
  enabled: true
  project: voicectl
  endpoint: http://localhost:6006/v1/traces   # Phoenix (scripts/phoenix.sh)
```

**What we'll add:**
- Trace the dual-model flow
- Track which model handles each subtask
- Track escalation patterns
- Track learning effectiveness

## Flow

```mermaid
flowchart TB
    VOICE["Voice request<br/>agent mode, browser mode"] --> STT["Speech to text<br/>Whisper"]
    STT --> FAST["Exact pattern?<br/>scroll down, go back"]
    FAST -->|"yes"| STEPONE["Run that one step"]
    FAST -->|"no"| JEV["Jev, one call<br/>instant command? how complex?"]
    JEV -->|"instant command"| INSTANT["Run directly, no LLM"]
    JEV -->|"plain question"| CHAT["Quick chat reply<br/>fast slot"]
    JEV -->|"needs the browser<br/>complexity sets the step budget"| P1

    subgraph PLAYBOOK["Playbook: everything below happens inside it"]
        P1["1. Read the intent<br/>which site? any user instructions?"]
        P2["2. Inject knowledge<br/>domain knowledge, similar past routes"]
        P2B["3. Already collected?<br/>same aggregate, fresh enough,<br/>detail present in the records"]
        P2C["Answer from the collected records<br/>quote the record, say how old it is"]
        P3["4. Check state and inputs<br/>logged in? anything missing?"]
        P3A["ask_user, once<br/>text or a file"]
        P4["5. Write the plan<br/>steps with expected results"]
        P6["Risky step or upload?<br/>ask the user to approve"]
        P5["6. Run the next step and check its result<br/>several matches: fast slot picks one"]
        P8["Expected result?"]
        F1["Fallback 1: re-read the page text<br/>fast slot re-finds the element by name"]
        F2["Fallback 2: planner slot re-picks<br/>with more of the page"]
        F3["Fallback 3: screenshot and vision<br/>planner slot adjusts the step, moves forward"]
        P9["7. Compare what ran with the plan<br/>record every change, save the details"]

        P1 --> P2 --> P2B
        P2B -->|"yes"| P2C
        P2B -->|"partly or no"| P3
        P3 -->|"something missing"| P3A --> P4
        P3 -->|"nothing missing"| P4
        P4 --> P6
        P6 -->|"approved or not needed"| P5
        P5 --> P8
        P8 -->|"yes, more steps"| P6
        P8 -->|"all steps done"| P9
        P8 -->|"no"| F1
        F1 -->|"fixed"| P5
        F1 -->|"still failing"| F2
        F2 -->|"fixed"| P5
        F2 -->|"still failing"| F3
        F3 -->|"fixed"| P5
    end

    P9 --> LEARN[("learnings.db<br/>read at step 2, written at step 7")]
    P9 --> ANSWER["Answer, spoken or shown"]
    P2C --> ANSWER
    STEPONE --> ANSWER
    INSTANT --> ANSWER
    CHAT --> ANSWER
    P6 -->|"declined"| STOP["Stop and tell the user"]
    F3 -->|"still failing or step cap hit"| STOP

    classDef cloud fill:#fde8e8,stroke:#c0392b,color:#222
    classDef planner fill:#e1f5ff,stroke:#2980b9,color:#222
    classDef fastslot fill:#efe5fd,stroke:#7e57c2,color:#222
    classDef safe fill:#fff4d6,stroke:#d68910,color:#222
    classDef done fill:#d4edda,stroke:#27ae60,color:#222
    class JEV cloud
    class P4,F2,F3 planner
    class P1,P2B,P2C,P5,F1,CHAT fastslot
    class P6,STOP safe
    class ANSWER,INSTANT,STEPONE,P9,LEARN done
```

Rendered copies for viewers that do not draw Mermaid: [SVG](../images/browser-agent-flow.svg), [PNG](../images/browser-agent-flow.png).

Colour key: red = cloud service (Jev), blue = planner slot, purple = fast slot, amber = safety checks, green = finish and learning. When both slots are the same model, the colours only show which prompt is used.

There is one agent and one thinking setting: thinking is off for every call. Jev's complexity score only decides how many steps the playbook may take.

## Vocabulary
| Term | Meaning | Lifetime |
|------|---------|----------|
| **Playbook** | The whole runtime process for one browser request: read the intent, pick the site, inject knowledge, check what is already collected, check state and inputs, plan, run, fall back, and record what changed. Created fresh for each request. | One run |
| **Plan** | The ordered steps inside the playbook, written by the planner slot. Each step has an action, a target by role and visible name, and the result to expect. | One run |
| **Domain knowledge** | Written know-how for a site or a kind of task, such as `docs/domain-knowledge/career-positioning.md`. Hand-written, injected when relevant. | Long |
| **Learnings** | What past runs taught: actions and whether they worked, distilled lessons, and routes (a task whose plan changed and then succeeded). Kept in `learnings.db`, injected alongside domain knowledge. | Long |
| **Collected records** | The details gathered during a run (for each job: title, company, location, pay if shown, requirements, link, when it was read). Kept so later questions can be answered without the browser. The sticky note is their short summary. | Until the user deletes them |
| **Checkpoint** | The hub page of the aggregate being asked about (for example the job results list). | One task thread |
| **Sticky note** | Results collected from an aggregate (job, why it fits, status). Visible to the user and editable. | Until the user deletes it |

## What happens in a playbook
1. **Read the intent.** Which site does the request concern? Did the user give any instructions about it? A short structured answer, thinking off.
2. **Inject knowledge.** The domain knowledge for that site or task, plus routes from similar past runs in `learnings.db`.
3. **Already collected?** Check the collected records before opening a browser. If the question is about information from an earlier run, is the same aggregate, is fresh enough and the detail is in the records, answer from them (see below). If only part is there, plan only what is missing. If nothing is there, plan from scratch.
4. **Check state and inputs.** Is the browser on the right site, and is the user logged in? Is anything missing, such as the latest resume? Missing items are asked for **once** through `ask_user` and saved so they are never asked for again. If nothing is missing, go straight on. Steps already done are skipped.
5. **Write the plan.** One planner call writes the steps. Targets use role and visible name, never element numbers, which change on every page read.
6. **Run it.** Plain code runs each step and checks its expected result, with no model call between steps. If several elements match the target, the fast slot picks one. Risky steps and uploads stop for approval first.
7. **Fallback on failure.** In order: (1) re-read the page text and let the fast slot re-find the element by name; (2) escalate: the planner slot re-picks with more of the page; (3) take a screenshot, let the planner slot use vision to see what is on screen, adjust the step and move forward. If that fails too, or the step cap is hit, stop and tell the user. When both slots are the same model, step 2 is a retry with a longer prompt.
8. **Learn.** After a successful run, compare what ran with the original plan, record each place it changed, and save the collected details.

## Answering from what was already collected
When the user asks a follow-up about information gathered earlier ("what was the pay on the second one?", "which of those are remote?"), the agent should look at its records, not the web.
- **Where the details live.** The sticky note is the short summary the user sees. Underneath it, each item has a record with its fields, the source link and the time it was read. Stored locally as files or a small table, readable and deletable. No credentials, ever.
- **Same aggregate?** Match the question to a note by its aggregate (for example "ML jobs in New York on LinkedIn") with the same relevance rule as checkpoints.
- **Is the detail there?** Retrieve the matching records. The fast slot answers from them and must quote the record it used. If it cannot quote one, the answer is "not collected" and the playbook fetches it.
- **Fresh enough?** Every record carries the time it was read and a freshness class: job postings go stale in days, a profile changes over weeks, a headquarters hardly changes. Inside its window, answer "as of <date>". Past it, or if the user's words ask for current state ("latest", "new", "still open", "right now"), fetch again.
- **Partly there.** If some details are collected and others are not, the plan covers only the missing items.
- **Not Jev.** Jev is a stateless cloud classifier and cannot see these records. The decision is local: a filter first, then one fast-slot call.
- **Risk.** A small model can answer confidently from the wrong record. The quote requirement and the "as of" date are the guards. Measure this in the evaluation set.

## Learning
`src/voicectl/core/learnings.py` already keeps `learnings.db` (SQLite), apart from conversation memory, with four tables:
- `actions`: every browser or mouse action and whether it worked.
- `learnings`: distilled lessons. A pattern that keeps failing or keeps working is promoted to one.
- `routes`: a whole task (host, goal, what failed, what worked instead). This is the "plan changed" record.
- `outcomes`: the user's thumbs up or down.

The playbook writes one `routes` row per changed step and its actions to `actions`.

**Two kinds of learning.** General learnings apply to every site (a scrolling method that works, a click that needs JavaScript). Domain learnings apply to one site (LinkedIn's filter order). The tables already carry a `host`, so general versus domain is a matter of leaving `host` empty or filling it in. An escalation record ("the fast slot failed here, the planner fixed it") needs one new table or a new `kind`; see the open questions. Learn what to do and what to look for, never screen coordinates, which break when a page changes.

**Finding past learnings is a local lookup, not Jev.** `relevant_routes(text, host)` and `relevant_outcomes(text)` match by site and shared words, and run at playbook step 2 after step 1 has identified the site. Limits: matching is word overlap, not meaning, so differently phrased requests may miss each other (untested); and a route exists only for a task that failed and then succeeded another way. Later: start a plan from a matching route's steps that worked, and match on meaning with embeddings (see the open questions).

**Telemetry.** Phoenix tracing is already configured (`telemetry:` in `config.yaml`, `scripts/phoenix.sh`). Add spans for each playbook, step, fallback rung and model call, tagged with the slot and model, so the open questions about speed and escalation can be answered from data.

## Checkpoints and sticky notes
- **Checkpoint:** set only after success, for the aggregate that was productive. For each request the agent decides: same aggregate (use it, after validating), drill-down (use it), different aggregate (replace it, keep the old one in a short history), or unrelated (ignore it completely). Validate against a saved page signature (title, a landmark element, rough item count) before use. No timer. Prefer reloadable URLs that carry the search query.
- **Note:** one per checkpoint. Same aggregate: update it. New aggregate: start a new note and say so in one line. Stored as plain files on the user's Mac. The relevant note, trimmed, goes into the next plan's prompt.
- **On-screen notepad:** a small window in the Prometheus overlay (SwiftUI). **Blocked:** the overlay does not build on the Mac right now (`-target-arch-variant`, "no such module Combine"). Notes work as files first.

## New and changed tools
| Tool | Purpose | Note |
|------|---------|------|
| `run_playbook` | Run a plan's steps, verify each, report the first failure | Replaces one-tool-call-per-turn for planned work |
| `ask_user` | Pause, ask once by voice or on screen, accept text or a file | Extends the existing approval prompts |
| `browser_upload` | Attach a user-provided file to a page's file input | Needs the DevTools or Playwright backend; the AppleScript backend cannot operate the native file picker. Untested with the logged-in Chrome |
| `note_add`, `note_update`, `checkpoint_set` | Notes and checkpoints | New |
| `records_save`, `records_search` | Store the details gathered during a run; find them again for a follow-up | New |
| existing `browser_*`, `screen_*`, `remember`, `learn` | Unchanged | |

**Page reader changes needed.** Today `READ_JS` in `browser.py` returns, for up to 80 visible elements, only the tag, type, an 80-character label and the link, plus 3,500 characters of page text. It does not return the ARIA role, the surrounding container, or which of several identical labels this is. Targeting by role and visible name needs those added, plus a way to say "the second Apply button".

## How Jev is used
Jev (TypeSafe) is a fast cloud classifier, about 140 ms. In agent mode the code runs, in order: an exact-pattern check with no Jev ("scroll down", "go back"), then **one** Jev call that answers two questions, then the playbook.
1. **Is it a clearly instant command?** A one-step action such as "open Safari" or "volume 30", not an answer to a question. If Jev is confident and the arguments are exact, run it directly with no model. Anything doubtful goes on to the playbook.
2. **How big is the request?** Complexity "none" means a plain question that needs no browser, and the code gives it a quick chat reply. Otherwise the score sets the playbook's **step budget**.
3. **Risk second opinion inside the playbook.** At a click or keypress that the word list did not flag, Jev can say whether it is risky. It can run in parallel with the executor, so it adds no wait.

What Jev does **not** do: pick the site, write the plan, choose an element, or see past runs. Because the user already selects agent and browser mode, its chat-versus-agent routing is mostly unneeded here. Only these uses are confirmed from the repo. **Privacy:** Jev is a cloud API, so transcripts and page descriptions it sees leave the local network. Without `TYPESAFE_API_KEY` the code falls back to a small model.

## Design principles
1. **Text first.** The agent reads the page as text. Screenshots are the fallback, used when text fails (canvas, captchas, a page that changed). Screenshots cost many tokens.
2. **Small observations.** Prefill is where the time goes (see the measurements), so cap the element list to what is visible and interactive, trim long page text, and return only what changed after the first read.
3. **Step cap and loop guard.** If the same step fails twice, move down the fallback. Never retry forever.
4. **Thinking off, for every call.** See the next section.
5. **Stable prompt prefix.** System prompt and tool list first and unchanged, so vLLM's prefix cache makes each call cheaper.
6. **Drop old page reads.** Keep the current page and a short action log.
7. **Keep the safety layer.** The word-list risk check and Jev's second opinion stay, with user approval for risky actions.
8. **Few questions.** Gather everything needed once. Decide small things and report them in one line.
9. **Models are replaceable.** The agent depends on slots (`planner`, `fast`), not on model names.

## Why thinking stays off
**Evidence (measured):**
- **Loops happen in the thinking phase.** Hermes's logs show 4 "runaway repetition loop" cuts on Dec 18 and 19, all in the model's reasoning, all in one long session (134K to 178K tokens of context). The model's own README reports loops too (2 of 40 test runs in fast mode).
- **The server supports turning it off.** `chat_template_kwargs: {"enable_thinking": false}` and `reasoning_effort: "none"` are accepted. `medium` and `minimal` are rejected. A test reply with thinking off took 11 tokens and did not loop.
- **It works in practice.** With Hermes set to `none`, sessions have been running well.

**Reasoning (not yet measured on this agent):**
- Each browser step is a short decision. Reasoning tokens add seconds per step and rarely change the choice.
- A loop costs more in an agent than in chat. A cut mid-task can leave a page half-changed, and the task stalls.
- The playbook plus verification at every step already does the planning and the checking, with real feedback from the page.

**Revisit if** the evaluation shows thinking-off loses accuracy on some kind of task. Then turn thinking on for that task class only, keeping the step cap and repetition guard. A different model in either slot may need its own thinking setting.

## Safety
- **Uploads, applying, messaging and connecting** need the user's approval every time, showing the file name or action and the site.
- Only files the user provided in this session, or from a folder they allowed, may be uploaded. Never read or upload other files on the model's own initiative. Log every upload.
- Never store credentials in notes, plans, domain knowledge or learnings. Logins stay with the user's real Chrome session; a login step is handed back to the user.
- Job sites restrict automated activity. Keep actions human-paced and mostly read-only, and keep samples small.
- This repo is public. Personal data (profile, resume, notes) lives only on the user's machine.
- **Risky-step check.** Today: a word list (apply, submit, send, buy, purchase, pay, order, delete, publish, checkout, transfer, place bet, donate, withdraw) plus Jev's probability at 0.4 or above. To add: `upload`, `connect`, `post`, `book`, `confirm`, `accept`. The check must run before every step of a playbook, not only once.

## Sandboxing (light layers, no VM)
**For real use (logged-in accounts):**
- **Dedicated Chrome profile for Prometheus**, logged in only to the sites the agent needs, so a mistake cannot reach other accounts. It also solves a technical limit: `chrome.py` notes that Chrome 136 and later refuse remote debugging on the default profile, so a separate profile is what the DevTools backend and `browser_upload` need. Cost: log in once.
- **Domain allowlist.** The executor navigates only to the site named in the intent plus sites the user allows, and stops if a page redirects elsewhere. Page text is data, never instructions: a page can carry text aimed at the model (prompt injection), and a small model is easier to fool.
- **Approval gate before every step.**
- **Preview before committing.** For a risky step, run up to the final click, show a screenshot of what is about to be submitted, and wait for approval.

**For development and the evaluation set:** run a headless Chromium on the Spark with a fresh profile and no logins, against public pages or a small local fake site with job-listing-style pages. Nothing real can be sent. Untested.

**Not planned:** a VM, container or separate macOS user. They conflict with using the user's real logged-in Chrome, for little gain on these tasks.

**Limit:** a sandbox does not stop a wrong click on an account the agent is logged into. The approval gate remains the main control.

## Evaluation gate (before replacing Claude)
Build 20 to 30 real tasks (Gmail, YouTube, forms, search, a job search, follow-up questions on collected data). Record success rate, steps per task, model calls per task, time per task and which slot handled what. Run the set on Claude and on Qwen, with thinking off and with `high`. Run it with both slots as the same model, then with a smaller model in the fast slot. The existing check (`tools/check.py tool_call`, a calculator tool) is too weak as the only gate for browser control, so the set must use real browser tool calls. This decides whether the rewrite of the agent loop (which cannot use `claude-agent-sdk` with Qwen) goes ahead.

## Settled
- Thinking is off for every call (evidence above).
- The Mac reaches the Spark through an SSH tunnel to `127.0.0.1:8000`, never an open port. The server's own setting is `HOST=127.0.0.1`.
- Qwen4 accepts `reasoning_effort` of `none`, `low`, `high` or `xhigh`; `medium` and `minimal` are rejected.
- The real, logged-in Chrome is the default browser; headless Chromium is a fallback and for public pages and testing.
- Everything for a browser request runs inside one playbook.
- Uploads and outward actions need approval every time.

## Open questions and options
Work through these with Hermes. Each has options, my recommendation, and how to decide. Nothing below is decided.

### A. Models
**A1. Is a different model in the `fast` slot worth it?**
- Options: (a) same Qwen4-35B-A3B in both slots; (b) a small dense model of about 3B or less; (c) a small mixture-of-experts model; (d) Qwen3-8B.
- Recommendation: start with (a). Try (b) or (c) only if measurement shows the fast slot's calls are a large share of the time.
- Decide by: measure tokens per second and tool-call accuracy of each candidate on the evaluation set.

**A2. Memory.** The big model holds about 60% of the 128 GB pool, and `start.sh` refuses a combined setting above 0.68 because of the risk of a host freeze. About 41 GiB shows as available. A second model server has to fit in the rest, and an 8B model at 8 bits needs about 8.5 GB for weights alone before cache.
- Options: lower the big model's share; use a smaller second model; use the same model for both slots (no extra memory).
- Decide by: the real memory use after loading a candidate, with the freeze guard respected.

**Decision (2026-12-19):** Parked. Both slots use the same model (A1), so no extra memory is needed. Revisit only if we later decide to run a different model in the fast slot.

**A3. Does Qwen3-8B (or any other family) behave in a Qwen4 setup?** It uses a different chat template and tool-call parser from Qwen4. Need to check tool calls and thinking control.
- Decide by: running the browser tool-call tests on it.

**Decision (2026-12-19):** Parked. Not using Qwen3-8B, so no testing needed. Revisit only if we later decide to use a different model family in the fast slot.

**A4. Vision for the screenshot fallback.** Qwen4 has vision. Qwen3-8B is, as far as I know, text only. Which slot does the screenshot step use?
- Recommendation: the planner slot. Check that vision actually works on real pages, and what a screenshot costs in tokens.

**Decision (2026-12-19):** Screenshots always go to the planner slot. The fast slot should never receive screenshots. The planner slot uses screenshots to:
1. Understand what's on the page when text-based reading fails
2. Alter the plan based on what it sees
3. Provide the new steps for execution

**A5. Fallback to Claude.** Keep Claude as an automatic fallback when the local model is down or weak, or go fully local?
- Options: fully local; manual switch by config; automatic fallback after N failures or a timeout.
- Trade-off: any cloud fallback sends page content off the machine. Decide by how often local failures occur in the evaluation.

**Decision (2026-12-19):** No fallback to Claude. Fully local. The whole point of Spark + Hermes + Qwen is to migrate away from Claude. Claude is expensive and defeats the purpose. Better to have proper error propagation and handle failures gracefully.

**A6. Load more than one model and switch by task?** (Hermes asked this too.) The slot design allows it. It depends on A1 and A2.

**Decision (2026-12-19):** Keep the two-slot design, but both slots use the same model (Qwen4-35B-A3B). This is designing for the future — we have flexibility to swap in different models later without changing the architecture.

### B. The agent loop and page reading
**B1. Page reader.** Add the ARIA role, the container or nearby heading, and an index among identical labels to `READ_JS`. Options: extend `READ_JS`; use the accessibility tree from the DevTools backend. Raise the 80-element and 3,500-character limits or not? Decide by: how often the target is ambiguous or off-screen on real pages.

**Decision (2026-12-19):** Extend `READ_JS` to include ARIA role, container/heading, and index. Anything that gives more clean context should be there. Keep the current limits (80 elements, 3,500 characters) for now. Revisit limits if evaluation shows we're missing targets.

**B2. Observation size and deltas.** Prefill dominates step time, so how much of the page to send matters most. Options: send the full read each step; send only what changed after the first read; send only the elements near the target. Decide by: success rate against tokens per step in the evaluation set.

**B3. Step budgets.** What numbers does Jev's complexity score map to (steps allowed for simple, normal, complex)? Decide by: the distribution of steps in the evaluation set.

**B4. Where the playbook executor lives.** The current runner uses Anthropic's `claude-agent-sdk` loop and its per-tool permission callback. The executor needs its own loop that calls `needs_approval` before every step, keeps the stop and interrupt behaviour, and keeps the telemetry. Options: a new module beside the runner; replace the runner. Recommendation: new module, switched by config, so Claude keeps working while this is built.

**B5. The upload route.** Does `browser_upload` work with the user's logged-in Chrome through the DevTools or Playwright path, given Chrome 136's remote-debugging limit on the default profile? Test with a dedicated profile.

**B6. Auto-detect the SSH tunnel?** (Hermes asked.) If `localhost:8000` is unreachable, say so and suggest the tunnel, or start it from the app. A macOS login agent that keeps the tunnel up already exists for the WebUI and could carry this one too.

### C. Learning and memory
**C1. Matching past routes and records.** Today: word overlap by site. Options: keep it; add embeddings from a small local model; use a vector database. Recommendation: keep site-and-word matching first and measure the misses. Hermes proposed a vector database with cosine similarity over domain files; with only a handful of domain files it is overkill, and injecting irrelevant files hurts small models. Decide by: the miss rate on rephrased requests.

**C2. Escalation records.** A record of "fast slot failed, planner fixed it" is new. Options: a new table; a `kind` on `routes`. Recommendation: a `kind` on `routes`, no new table.

**C3. General versus domain learnings.** Use an empty `host` for general. Does that mix badly with the existing lesson promotion rules?

**C4. Freshness windows.** Days for postings, weeks for profiles: what are the right numbers per record type? Decide from use.

**C5. Checkpoint matching.** Qwen decides whether a request is the same aggregate. How reliable is it, and what is the fallback when it is unsure? Decide by: the evaluation set.

**C6. Memory limits.** Hermes's own memory is capped at 2,200 characters. Which facts belong there, and which in files or the learnings database?

### D. Safety and privacy
**D1. Jev and privacy.** Jev sees transcripts and page descriptions, as a cloud service. Options: keep it; replace it with a local model in the fast slot (this also removes the 140 ms network call); keep it only for the risk opinion. Decide by: whether the speed and accuracy are worth the exposure.

**D2. Domain allowlist and profile.** How is the allowlist configured, and who maintains it? Is a dedicated Chrome profile acceptable to log into once?

**D3. Upload folders.** `agent.context_paths` currently allows Documents, Desktop and Downloads, which is very broad. Use a single resume folder for uploads?

**D4. Risk words.** Add `upload`, `connect`, `post`, `book`, `confirm`, `accept`. Anything else for the sites you use?

### E. Platform and process
**E1. The overlay build.** The Swift overlay fails to build on this Mac (`-target-arch-variant`, "no such module Combine"). This blocks the on-screen notepad and every Swift change. Fix the toolchain first.

**E2. "One brain."** `docs/DESIGN.md` says to keep a single agent rather than a chat model plus a separate doer. Two slots with escalation is a deliberate change of that principle, so update `docs/DESIGN.md` to say what the principle now means (one agent and one loop, two replaceable model slots).

**E3. First build step.** Recommendation: the evaluation set plus Phoenix tracing, then the page reader (B1), then `run_playbook` (B4). Decide the first slice of work with Hermes.

**E4. Phase 1 scope for the model swap** (from `docs/design/LOCAL_MODEL_PLAN.md`): all secondary calls at once, or start with the lowest-risk (memory digests) and widen.

---

## E5. Screen tools decision (2026-12-20)

**Decision:** The ADK agent does not need the old `screen_*` / `computer_action` tools (screenshots, mouse, keys outside the page).

**What is lost:**
- Cannot click outside the browser window (e.g., native dialogs, other applications)
- Cannot interact with OS-level UI elements (menus, system dialogs, notifications)
- Cannot use keyboard shortcuts that are outside the browser context
- Cannot take screenshots of the desktop outside the browser viewport

**Why this is acceptable:**
- The design specifies real Chrome plus the browser backends
- The ADK agent uses the `browser_*` tools via ADK's `FunctionTool` mechanism
- The screenshot fallback mechanism (when a step fails) can use `browser_screenshot` to capture the current page state for debugging or vision-based analysis, without needing separate screen control tools
- Most automation tasks are confined to the browser context

**Trade-off:** We lose the ability to automate desktop applications and OS-level interactions, but gain a simpler, more focused architecture that is better suited for browser automation tasks.
