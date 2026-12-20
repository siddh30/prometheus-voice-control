# Local model swap — design & plan

**Status:** draft for review · **Branch:** `hermes/local-model-swap` · **Base:** `single-mode` @ `db0f7d6`

A working design doc for moving the assistant's model work off Anthropic Claude and onto the local **Qwen4-35B-A3B** served by vLLM on the DGX Spark. Pull it, read it, mark it up — we iterate here.

## Goal

Run the routine "brain" work on the local Qwen model instead of Claude, where that's sensible. **Keep dictation and transcription (Whisper) exactly as they are.**

Why:
- **Local-first / privacy** — routine model traffic stays on your machines and the Spark.
- **Cost** — no per-token Claude spend for the everyday calls.
- **It's already wired for this** — the Spark serves `Qwen4-35B-A3B` with tool calling enabled, and the app already treats the LLM as a swappable plugin.

## Current state (found in the code)

There are **two separate model paths**, and they have very different swap difficulty.

```mermaid
flowchart TB
    C1["modes/router.py"]
    C2["modes/conversation.py"]
    C3["actions/router.py"]
    C4["core/maintenance.py"]
    C5["modes/prometheus.py"]
    IF["LLM Protocol · one interface"]
    AL["AnthropicLLM"]
    CL["Anthropic Claude · cloud"]

    C1 --> IF
    C2 --> IF
    C3 --> IF
    C4 --> IF
    C5 --> IF
    IF --> AL
    AL --> CL

    RUN["agents/runner.py"]
    SDK["claude-agent-sdk"]
    RUN --> SDK
    SDK --> CL

    style IF fill:#dbeafe,color:#0f172a
    style CL fill:#e0e7ff,color:#0f172a
    style SDK fill:#fee2e2,color:#0f172a
```

### Path A — the main agent (Prometheus mode) — *hard*

Built on Anthropic's **`claude-agent-sdk`**. `agents/runner.py` drives the entire tool-use loop through `ClaudeSDKClient`:
- browser / memory / screen / prometheus tools, wired in as MCP servers (`create_sdk_mcp_server`),
- approval prompts via the `can_use_tool` callback,
- token streaming, session resume + compaction.

Model: `agent.model` = `claude-sonnet-4-6`.

### Path B — everything else — *easy*

All of it flows through one interface: `llm/__init__.py` → the `LLM` Protocol (`text`, `tool_calls`, `stream`), a single implementation `AnthropicLLM`, and a `set_llm()` swap hook.

| Caller | What it does | Method used | Model config |
|---|---|---|---|
| `modes/router.py` | decides action / agent / chat | `tool_calls()` | — |
| `modes/conversation.py` | chat replies | `stream()` | `conversation.model` = `claude-sonnet-4-6` |
| `actions/router.py` | picks an action when no pattern matches | `tool_calls()` | — |
| `core/maintenance.py` | memory digest + learning extraction | `text()` | hard-coded `claude-haiku-4-5` |
| `modes/prometheus.py` | fast / quick replies | `stream()` | `agent.fast_model` = `claude-haiku-4-5` |

## Design

```mermaid
flowchart LR
    S1["Phase 1<br/>Swap Path B to Qwen"]
    S2["Phase 2<br/>Verify tool calling"]
    G{"Qwen reliable<br/>for browser control?"}
    S3["Phase 3<br/>Rewrite main agent"]
    KEEP["Keep Claude<br/>for Path A"]

    S1 --> S2 --> G
    G -->|yes| S3
    G -->|no| KEEP

    style S1 fill:#dcfce7,color:#0f172a
    style S3 fill:#dcfce7,color:#0f172a
    style KEEP fill:#fee2e2,color:#0f172a
    style G fill:#fef9c3,color:#0f172a
```

### Constraints from DESIGN.md
- **Principle 1 — "One brain."** The swap must keep a single agent; don't split into a "chat model" + a separate "doer model."
- **Principle 5 — "Everything is a plugin."** The LLM already sits behind an interface with a `set_llm()` hook, so this is exactly the "adding one is a new file" pattern the design anticipates.

### Phase 1 — Path B → local Qwen *(easy, contained)*
- New file `llm/openai_compat.py`: an `OpenAICompatibleLLM` implementing the `LLM` Protocol via the `openai` package (**already a dependency**).
  - `text()` → `chat.completions.create`
  - `stream()` → `chat.completions.create(stream=True)`
  - `tool_calls()` → `chat.completions.create(tools=..., tool_choice="auto")`, mapping OpenAI's tool-call shape ⇄ the existing `ToolCall` dataclass.
- Point `base_url` at the Spark's vLLM. **No API key needed** (this vLLM doesn't require one).
- Call `set_llm(...)` at daemon startup behind a config switch so Claude can stay as a fallback.
- Config: add `llm.provider: local | anthropic`; map `claude-sonnet-4-6` / `claude-haiku-4-5` → `Qwen4-35B-A3B`.

```mermaid
flowchart LR
    C1["5 caller files"]
    IF["LLM Protocol<br/>provider: local"]
    OC["OpenAICompatibleLLM<br/>openai_compat.py"]
    QWEN["Qwen4-35B-A3B<br/>vLLM on Spark"]
    RUN["agents/runner.py"]
    SDK["claude-agent-sdk"]
    CL["Anthropic Claude<br/>cloud"]

    C1 --> IF --> OC --> QWEN
    RUN --> SDK --> CL

    style OC fill:#dcfce7,color:#0f172a
    style QWEN fill:#dcfce7,color:#0f172a
    style CL fill:#e0e7ff,color:#0f172a
    style SDK fill:#fee2e2,color:#0f172a
```

### Phase 2 — verify tool calling *(gate for Phase 3)*
- The Spark's vLLM already runs with `--enable-auto-tool-choice --tool-call-parser qwen4`.
- Run the repo's `tools/check.py` "tool call" test against the live endpoint, then a realistic browser-control tool-call test.
- Decide: **is Qwen4-35B reliable enough for tool-heavy browser control?**

### Phase 3 — Path A (main agent) rewrite *(big, deferred)*
- `claude-agent-sdk` is Anthropic-only — it can't be pointed at Qwen.
- Replace the `ClaudeSDKClient` loop in `agents/runner.py` with a custom loop built on the `LLM` Protocol (`tool_calls()`).
- Re-wire the MCP tools as plain function tools; re-implement approvals, streaming, session resume/compaction.
- Only after Phase 2 proves reliability. This is also the layer the browser-computer-use agent will build on.

## Keep as-is
- **STT / dictation (Whisper)** — untouched, per your call. (FYI: currently cloud `stt.backend: openai`; a local `faster_whisper` backend exists if you ever want it offline.)
- **TTS (Edge)** — online + free; an offline `say` backend exists. Optional.
- **Risk check (TypeSafe Jev)** — optional cloud API; `agent.risk.enabled: false` turns it off (falls back to the word list).

## Open questions — need your call
1. **Tool-call reliability** of Qwen4-35B for browser control → settle with the Phase-2 test first.
2. **Networking path.** The app runs on the Mac; Qwen is on the Spark. **Decided (2026-12-20):** vLLM binds `127.0.0.1:8000` on the Spark, so the Mac uses an SSH tunnel kept up by `scripts/spark_tunnel.sh` (LAN at home, Tailscale away); the app uses `http://127.0.0.1:8000/v1`.
3. **Reasoning / sampling quirks.** My notes say Qwen4 rejects `reasoning_effort: medium`. Confirm the right settings for the agent.
4. **Fallback.** Keep Claude as an automatic fallback when the local model is down/weak, or go fully local-only?
5. **Phase-1 scope.** All secondary calls at once, or start with the lowest-risk (memory digests) and widen?

## Checklist
- [ ] Agree Phase-1 scope + fallback behavior
- [x] Pick the networking path (tunnel: LAN at home, Tailscale away, `scripts/spark_tunnel.sh`)
- [ ] Run the tool-call check (Phase 2)
- [ ] Implement `OpenAICompatibleLLM` + config switch
- [ ] Test router / chat / action-selection on Qwen
- [ ] (Later) decide on the Phase-3 main-agent rewrite
