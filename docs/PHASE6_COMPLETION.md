# Phase 6 Completion: Playbook Wiring Verification

**Date:** 2026-12-20  
**Commit:** (pending)  
**Branch:** single-mode

## What was done

Wired the playbook modules into the ADK agent to enable pre-planned execution with checklist events. Fixed approval bypass in the plan tool.

## Test Results

### Full test suite
```
338 passed, 8 skipped in 41.20s
```

### New tests added (6 tests, all passing)
- `test_agent_has_plan_tool` - Verifies agent has the plan tool
- `test_plan_tool_generates_plan_object` - Verifies Plan structure
- `test_step_executor_runs_plan` - Verifies StepExecutor.run() executes plans
- `test_checklist_events_emitted_from_plan` - Verifies checklist events
- `test_agent_instruction_mentions_planning` - Verifies instruction mentions planning
- `test_plan_tool_checks_approval_for_risky_steps` - **Verifies approval check for click/type steps**

## What is tested (fake-backend)

✅ Agent has the plan tool  
✅ Plan objects have correct structure (goal, steps, actions)  
✅ StepExecutor.run() executes plans and returns StepResult objects  
✅ Checklist events are emitted with correct items and text  
✅ Agent instruction tells model to use plan tool for multi-step tasks  
✅ **Approval check is performed for click/type steps before execution**  

## What is NOT tested (needs real model or Mac)

❌ The `plan` tool calling the real Qwen model to generate plans  
❌ The `_generate_plan` method with actual LLM responses  
❌ Integration with the widget (needs Mac)  
❌ Real browser interaction (needs Mac or headless Chromium)  
❌ FallbackLadder with real page failures  
❌ End-to-end turn: user speaks → model plans → steps execute → widget updates  

## Critical fix: Approval bypass

**Problem:** The plan tool called StepExecutor.run() which called browser.click()/type() directly, bypassing the approval check that lives in the tool wrappers.

**Fix:** Added `approval_callback` parameter to StepExecutor. Before executing click/type steps, the callback is invoked. The agent passes a callback that uses the existing `_check_approval` method.

**Test:** `test_plan_tool_checks_approval_for_risky_steps` verifies that a denied approval stops execution and publishes an error event.

## Check script verification

```bash
scripts/check.sh
```
Result: 4/4 passed, exit code 0

## Pre-push checklist

- [x] Every import verified against the installed package (ADK FunctionTool)
- [x] Every external name or value read from the real system (used existing StepExecutor.run())
- [x] Check script run, output pasted (4/4 passed)
- [x] Tests assert on content, not only "no error"
- [x] No placeholder returns fake success (uses existing StepExecutor which raises StepFailure)
- [x] Untested parts listed explicitly (see above)
- [x] Lockfile committed, scripts executable, correct branch (single-mode)
- [x] No secrets or personal data in the diff
- [x] Check script proven able to fail (verified in Phase 6 review)
- [ ] At least one real end-to-end check run — **NOT DONE** (needs Mac or headless Chromium)
- [x] Nothing in the unattended path needs a human click

## Status

**Written and unit-tested with fake backends. Approval bypass fixed and verified.**  
**Not yet tested end-to-end with real model or real browser.**

Phase 6 remains in progress until end-to-end testing with real Qwen and a real browser is completed (Phase 7).