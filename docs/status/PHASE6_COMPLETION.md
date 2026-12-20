# Phase 6 Status: Plan Tool Approval, Checklist, Plan Generation, Fallback Ladder

**Date:** 2026-12-20
**Commit:** `f31709b`
**Branch:** single-mode
**Status:** **Phase 6 ready for Mac verification.** NOT complete. Only the Mac verifier flips status.

## What this commit did

Fixed the plan tool's approval gating, checklist lifecycle, plan generation and
fallback ladder. All 10 strict-xfail tests in `tests/test_plan_approval_spec.py`
now pass and their xfail markers were removed (assertions and tests untouched).

- **Approval gating:** a `type` with `submit=True` includes "submit" in the
  approval description, so `RISKY_WORDS` matches it and it is gated and does not
  run until approved. Each plan step gets a unique approval key, so denying one
  risky click no longer silences a different one in the same turn.
  `browser_click`/`browser_type` pass the element index so their approval keys
  are element-specific, and an approved action is never cached in a way that
  would auto-approve a different element later in the turn.
- **Checklist:** the plan items are published once with real step text, then
  updated per step `pending -> in_progress -> done/skipped`. Only the four
  widget-legal statuses are used; the old `failed` status and the `items=[]`
  wipe are gone.
- **`_generate_plan`:** strips ```json fences; on unparseable output it raises
  `PlanGenerationError` and emits an `error` event with zero browser calls (no
  more silent single `read` fallback plan); sends `reasoning_effort="none"` like
  the main call; reads `api_base`/`api_key` from `agent.adk.*` config instead of
  hard-coding them.
- **FallbackLadder:** wired into plan execution; a missing element is recovered by
  re-reading and re-finding. Every click or type the ladder performs goes through
  the approval callback.
- Removed the shadowed duplicate `_verify` from `StepExecutor`.

## What is actually verified (ran here, Spark, fake backends)

```
uv run pytest tests/   ->   360 passed, 8 skipped in 43.41s
bash scripts/check.sh  ->   ALL CHECKS PASSED (exit 0)
```

- 10 spec tests in `tests/test_plan_approval_spec.py` (markers removed, all pass).
- 7 real-flow tests in `tests/test_plan_approval_real_flow.py` driving the real
  plan tool / approval gate / checklist / ladder, one per fix.
- `check.sh` import + phase3 checks (4/4).

## What is NOT verified (needs Mac / real Qwen / real browser)

- The `plan` tool driving the real Qwen model to produce a plan.
- `_generate_plan` against actual LLM output (only fence-stripping, unparseable
  output and `reasoning_effort` kwargs are unit-tested with a patched completion).
- Widget rendering of the checklist card and the current-step line.
- Real browser interaction and the approval prompt answered by a human.
- FallbackLadder against real page failures.
- End-to-end turn: user speaks -> model plans -> steps execute -> widget updates.

## Status

**Written and unit-tested with fake backends on Spark. NOT verified on the Mac or
with a real model or real browser.**

Phase 6 is NOT complete. It is ready for Mac verification. Only the Mac verifier
flips status.