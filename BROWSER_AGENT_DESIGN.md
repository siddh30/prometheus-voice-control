# Prometheus browser agent on Qwen: design proposal

**Status:** proposal, untested. Nothing here has been run against Qwen yet.
**Context:** moving Prometheus off Claude onto the local Qwen4-35B-A3B served by vLLM on the DGX Spark. See Hermes's `LOCAL_MODEL_PLAN.md` (branch `hermes/local-model-swap`) for the phased model swap. This note covers the design of the browser agent. `AGENTS.md` is the short brief for working on it.

## The idea in one paragraph
The user is in agent mode and browser mode. Speech is transcribed and goes through Jev where it helps (an instant command skips the model, and a complexity score sets the step budget). Once it is clear the request needs the browser, **a playbook takes over and everything else happens inside it**: it works out which site the request is about, injects the domain knowledge for it, checks the starting state and any missing inputs, writes a plan, and runs the plan step by step. When a step fails the fallback is a screenshot, then it moves forward. After a successful run, every place where the plan had to change is recorded in the learnings database, so the next plan starts better.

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
    JEV -->|"plain question"| CHAT["Quick chat reply"]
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
        P5["6. Run the next step<br/>and check its result"]
        P8["Expected result?"]
        F1["Fallback 1: re-read the page text<br/>re-find the element by name"]
        F2["Fallback 2: screenshot and vision<br/>adjust the step and move forward"]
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
    end

    P9 --> LEARN[("learnings.db<br/>read at step 2, written at step 7")]
    P9 --> ANSWER["Answer, spoken or shown"]
    P2C --> ANSWER
    STEPONE --> ANSWER
    INSTANT --> ANSWER
    CHAT --> ANSWER
    P6 -->|"declined"| STOP["Stop and tell the user"]
    F2 -->|"still failing or step cap hit"| STOP

    classDef cloud fill:#fde8e8,stroke:#c0392b,color:#222
    classDef local fill:#e1f5ff,stroke:#2980b9,color:#222
    classDef safe fill:#fff4d6,stroke:#d68910,color:#222
    classDef done fill:#d4edda,stroke:#27ae60,color:#222
    class JEV cloud
    class P1,P2B,P2C,P4,F2,CHAT local
    class P6,STOP safe
    class ANSWER,INSTANT,STEPONE,P9,LEARN done
```

Rendered copies for viewers that do not draw Mermaid: [SVG](docs/browser-agent-flow.svg), [PNG](docs/browser-agent-flow.png).

Colour key: red = cloud service (Jev), blue = a call to the local Qwen on the DGX Spark (over an SSH tunnel), amber = safety checks, green = finish and learning.

There is one model path. Thinking is off for every request, so there is no thinking branch. Jev's complexity score only decides how many steps the playbook may take.

## Vocabulary
| Term | Meaning | Lifetime |
|------|---------|----------|
| **Playbook** | The whole runtime process for one browser request: read the intent, pick the site, inject knowledge, check state and inputs, plan, run, fall back, and record what changed. Created fresh for each request. | One run |
| **Plan** | The ordered steps inside the playbook, written by Qwen. Each step has an action, a target by role and visible name, and the result to expect. | One run |
| **Domain knowledge** | Written know-how for a site or a kind of task, such as `docs/domain-knowledge/career-positioning.md`. Hand-written, injected when relevant. | Long |
| **Learnings** | What past runs taught: actions and whether they worked, distilled lessons, and routes (a task whose plan changed and then succeeded). Kept in the database, injected alongside domain knowledge. | Long |
| **Collected records** | The details gathered during a run (for each job: title, company, location, pay if shown, requirements, link, when it was read). Kept so later questions can be answered without the browser. The sticky note is the short summary of them. | Until the user deletes them |
| **Checkpoint** | The hub page of the aggregate being asked about (for example the job results list). | One task thread |
| **Sticky note** | Results collected from an aggregate (job, why it fits, status). Visible to the user and editable. | Until the user deletes it |

## What happens in a playbook
1. **Read the intent.** Which site does the request concern? Did the user give any instructions about it? A short structured answer from Qwen, thinking off.
2. **Inject knowledge.** The domain knowledge for that site or task, plus routes from similar past runs in `learnings.db`.
3. **Already collected?** Check the collected records before opening a browser. If the question is about information from an earlier run, is the same aggregate, is fresh enough and the detail is in the records, answer from them (see the next section). If only part is there, plan only what is missing. If nothing is there, plan from scratch.
4. **Check state and inputs.** Is the browser on the right site, and is the user logged in? Is anything missing, such as the latest resume? Missing items are asked for **once** through `ask_user` and saved so they are never asked for again. If nothing is missing, go straight on. Steps already done are skipped.
5. **Write the plan.** One Qwen call writes the steps. Targets use role and visible name, never element numbers, which change on every page read.
6. **Run it.** Plain code runs each step and checks its expected result, with no model call between steps. Risky steps and uploads stop for approval first.
7. **Fallback on failure.** Re-read the page text and re-find the element by name. If that fails, take a screenshot, let vision work out what is on screen, adjust the step and move forward. If that fails too, or the step cap is hit, stop and tell the user.
8. **Learn.** After a successful run, compare what ran with the original plan, record each place it changed, and save the collected details.

## Answering from what was already collected
When the user asks a follow-up about information gathered earlier ("what was the pay on the second one?", "which of those are remote?"), the agent should look at its records, not the web.
- **Where the details live.** The sticky note is the short summary the user sees. Underneath it, each item has a record with its fields, the source link and the time it was read. Stored as local files or a small local table, readable and deletable. No credentials, ever.
- **Is it the same aggregate?** Match the question to a note by its aggregate (for example "ML jobs in New York on LinkedIn") with the same relevance rule as checkpoints: same aggregate or a drill-down uses it, a different one does not.
- **Is the detail there?** Retrieve the matching records (search by words first). Qwen answers from them with thinking off and must quote the record it used. If it cannot quote one, the answer is "not collected", and the playbook fetches it.
- **Is it fresh enough?** Every record carries the time it was read and a freshness class: job postings go stale in days (open or closed, new listings), a profile changes over weeks, a company's headquarters hardly changes. Inside its window, answer from the record and say "as of <date>". Past it, or if the user's words ask for current state ("latest", "new", "still open", "right now"), fetch again.
- **Partly there.** If some details are collected and others are not (the pay is saved but the requirements were never opened), the plan covers only the missing items, such as opening those job pages.
- **Why not Jev.** Jev is a stateless cloud classifier and cannot see these records. This decision is local: a filter first, then one Qwen call.
- **Risk.** A small model can answer confidently from the wrong record. The quote requirement and the "as of" date are the guards. Measure this in the evaluation set.

## Learning: extend the database that exists
`src/voicectl/core/learnings.py` already keeps `learnings.db` (SQLite), apart from conversation memory, with four tables:
- `actions`: every browser or mouse action and whether it worked.
- `learnings`: distilled lessons. A pattern that keeps failing or keeps working is promoted to one.
- `routes`: a whole task (host, goal, what failed, what worked instead). This is the "plan changed" record.
- `outcomes`: the user's thumbs up or down.

The playbook writes one `routes` row per changed step and its actions to `actions`. Nothing new is needed for the first version. Lessons are distilled from repeats, as they are today.

**Finding past learnings is a local lookup, not Jev.** Jev is a stateless cloud classifier and knows nothing about past runs. `relevant_routes(text, host)` and `relevant_outcomes(text)` match by site and shared words, and run at playbook step 2, after step 1 has identified the site. Limits: matching is word overlap, not meaning, so differently phrased requests may miss each other (untested); and a route only exists for a task that failed and then succeeded another way. Later improvements, in order: (1) when a route matches strongly, start the plan from its steps that worked instead of planning from nothing; (2) match on meaning with embeddings from a small local model, once measurement shows how often the current matching misses.

## Checkpoints and sticky notes
- **Checkpoint:** set only after success, for the aggregate that was productive. For each request the agent decides: same aggregate (use it, after validating), drill-down (use it), different aggregate (replace it, keep the old one in a short history), or unrelated (ignore it completely). Validate against a saved page signature (title, a landmark element, rough item count) before use. No timer. Prefer reloadable URLs that carry the search query.
- **Note:** one per checkpoint. Same aggregate: update it. New aggregate: start a new note and say so in one line. Stored as plain files on the user's Mac. The relevant note is trimmed into the next plan's prompt.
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

## How Jev is used
Jev (TypeSafe) is a fast cloud classifier, about 140 ms. In agent mode the code runs, in this order: an exact-pattern check with no Jev ("scroll down", "go back"), then **one** Jev call that answers two questions, then the playbook.
1. **Is it a clearly instant command?** A one-step action such as "open Safari" or "volume 30", not an answer to a question. If Jev is confident and the arguments are exact, run it directly with no model. Anything doubtful goes on to the playbook.
2. **How big is the request?** Complexity "none" means a plain question that needs no browser, and the code gives it a quick chat reply. Otherwise the score sets the playbook's **step budget**, not a different model path.
3. **Risk second opinion inside the playbook.** At a click or keypress that the word list did not flag, Jev can say whether it is risky. It can run in parallel with the executor, so it adds no wait.

What Jev does **not** do: pick the site, write the plan, or choose which element to click. Because the user already selects agent and browser mode, Jev's chat-versus-agent routing is mostly unneeded here. Only the three uses above are confirmed from the repo.

**Privacy:** Jev is a cloud API. Transcripts and page descriptions it sees leave the local network. Without `TYPESAFE_API_KEY` the code falls back to a small model, which is slower or less exact. Decide whether the speed is worth the exposure.

## Design principles
1. **Text first.** The agent reads the page as text. Screenshots are the fallback, used when text fails (canvas, captchas, a page that changed). Qwen4 has vision, but screenshots cost many tokens.
2. **Small observations.** Cap the element list to what is visible and interactive, trim long page text, and return only what changed after the first read.
3. **Step cap and loop guard.** If the same step fails twice, move down the fallback. Never retry forever.
4. **Thinking off, for every step.** See the next section.
5. **Stable prompt prefix.** System prompt and tool list first and unchanged, so vLLM's prefix cache makes each call cheaper.
6. **Drop old page reads.** Keep the current page and a short action log.
7. **Keep the safety layer.** The word-list risk check and Jev's second opinion stay, with user approval for risky actions.
8. **Few questions.** Gather everything needed once. Decide small things and report them in one line.

## Why thinking stays off
**Evidence (measured):**
- **Loops happen in the thinking phase.** Hermes's logs show 4 "runaway repetition loop" cuts on Dec 18 and 19, all in the model's reasoning, all in one long session (134K to 178K tokens of context). The model's own README reports loops too (2 of 40 test runs in fast mode).
- **The server supports turning it off.** `chat_template_kwargs: {"enable_thinking": false}` and `reasoning_effort: "none"` are accepted. `medium` and `minimal` are rejected. A test reply with thinking off took 11 tokens and did not loop.
- **It works in practice.** With Hermes set to `none`, sessions have been running well.

**Reasoning (my argument, not yet measured on this agent):**
- Each browser step is a short decision. Reasoning tokens add seconds per step and rarely change the choice.
- A loop costs more in an agent than in chat. A cut mid-task can leave a page half-changed (a form partly filled, a click already made), and the task stalls.
- The playbook plus verification at every step already does the planning and the checking, with real feedback from the page.

**Revisit if** the evaluation shows thinking-off loses accuracy on some kind of task. Then turn thinking on for that task class only, keeping the step cap and repetition guard. Until then there is no thinking path to maintain.

## Safety
- **Uploads, applying, messaging and connecting** need the user's approval every time, showing the file name or action and the site.
- Only files the user provided in this session, or from a folder they allowed, may be uploaded. Never read or upload other files on the model's own initiative. Log every upload.
- Never store credentials in notes, plans, domain knowledge or learnings. Logins stay with the user's real Chrome session; a login step is handed back to the user.
- Job sites restrict automated activity. Keep actions human-paced and mostly read-only, and keep samples small.
- This repo is public. Personal data (profile, resume, notes) lives only on the user's machine.

## Sandboxing (light layers, no VM)
**For real use (logged-in accounts):**
- **Dedicated Chrome profile for Prometheus**, logged in only to the sites the agent needs, so a mistake cannot reach other accounts. It also solves a technical limit: `chrome.py` notes that Chrome 136 and later refuse remote debugging on the default profile, so a separate profile is what the DevTools backend and `browser_upload` need. Cost: log in once.
- **Domain allowlist.** The executor navigates only to the site named in the intent plus sites the user allows, and stops if a page redirects elsewhere. Page text is data, never instructions: a page can carry text aimed at the model (prompt injection), and a small model is easier to fool.
- **Approval gate before every step** (the existing word list and Jev check, plus `upload`, `connect`, `post`, `book`, `confirm` and `accept` to be added to the word list).
- **Preview before committing.** For a risky step, run up to the final click, show a screenshot of what is about to be submitted, and wait for approval.

**For development and the evaluation set:**
- Run a headless Chromium on the Spark with a fresh profile and no logins, against public pages or a small local fake site with job-listing-style pages. Nothing real can be sent, and failures cost nothing. Untested.

**Not planned:** a VM, container or separate macOS user. They give stronger isolation but conflict with using the user's real logged-in Chrome, for little gain on these tasks.

**Limit:** a sandbox does not stop a wrong click on an account the agent is logged into. The approval gate remains the main control.

## Evaluation gate (before replacing Claude)
Build 20 to 30 real tasks (Gmail, YouTube, forms, search, a job search). Record success rate, steps per task, model calls per task and time per task. Run the set on Claude and on Qwen, with thinking off and with `high`. This decides whether the rewrite of the agent loop (which cannot use `claude-agent-sdk` with Qwen) goes ahead.

## Still open
1. Is sending text to Jev acceptable under the local-first goal, or should routing use a local model only?
2. Keep Claude as a fallback when Qwen fails, or go fully local?
3. Does `browser_upload` work with the user's logged-in Chrome, through the DevTools or Playwright path?
4. Does Qwen's playbook planning hold up on real pages? The evaluation answers this.
