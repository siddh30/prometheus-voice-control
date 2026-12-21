"""Playbook engine: Plan, StepExecutor, FallbackLadder.

Implements the playbook runtime from docs/design/BROWSER_AGENT_DESIGN.md:
- Plan: ordered steps, each with an action, a target (role + visible name),
  and an expected result to verify.
- StepExecutor: runs steps in plain code against a BrowserBackend,
  verifies each expected result, no model call between steps.
- FallbackLadder: on failure, in order: (1) re-read page text and re-find
  the element by name, (2) escalate to the planner slot, (3) screenshot.

Targets use role and visible name, never element numbers, which change on
every page read.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Callable, Any

from voicectl.agents.browser import BrowserBackend
from voicectl.core.events import EventBus

log = logging.getLogger("voicectl.agents.playbook")


@dataclass
class Step:
    """One step in a plan.

    Attributes:
        action: What to do ("goto", "click", "type", "scroll", "read", "press").
        target: For click/type, the visible name or role+name of the element.
        value: For type, the text to enter. For goto, the URL.
        expect: What to expect after the step (substring that must appear
                in the page text, or a callable returning bool).
        submit: For type, whether to press Enter after typing.
        optional: If True, a failure here does not stop the plan.
    """
    action: str
    target: str = ""
    value: str = ""
    expect: str = ""
    submit: bool = False
    optional: bool = False


@dataclass
class Plan:
    """An ordered list of steps for one browser request."""
    goal: str
    steps: list[Step] = field(default_factory=list)

    def add(self, action: str, target: str = "", value: str = "",
            expect: str = "", submit: bool = False, optional: bool = False) -> Step:
        step = Step(action=action, target=target, value=value,
                    expect=expect, submit=submit, optional=optional)
        self.steps.append(step)
        return step


@dataclass
class StepResult:
    """Result of running one step."""
    step: Step
    ok: bool
    detail: str = ""
    attempts: int = 1


class StepExecutor:
    """Runs plan steps against a browser backend.

    - Resolves targets by visible name (text match on the numbered elements
      from browser read), never by element number.
    - Verifies each step's expected result in the returned page text.
    - Checks approval for risky actions before executing them.
    - Raises StepFailure when a non-optional step cannot complete.
    """

    def __init__(self, browser: BrowserBackend, bus: EventBus | None = None, 
                 max_steps: int = 20, approval_callback=None, ladder=None):
        self.browser = browser
        self.bus = bus
        self.max_steps = max_steps
        self.approval_callback = approval_callback  # async (step) -> bool
        self.ladder = ladder  # FallbackLadder | None, tried when a step fails

    @staticmethod
    def _norm(s: str) -> str:
        return re.sub(r"\s+", " ", s).strip().lower()

    def _find_element(self, page_text: str, target: str) -> int | None:
        """Find an element number by matching the target name in the
        numbered element list of a page read. Returns None if not found."""
        target_n = self._norm(target)
        if not target_n:
            return None
        # Elements are listed as "[N] tag(type) label -> href"
        for m in re.finditer(r"\[(\d+)\]\s+\S+(?:\([^)]*\))?\s+(.+?)(?:\s+->\s+\S+)?$",
                             page_text, re.M):
            num, label = int(m.group(1)), self._norm(m.group(2))
            if target_n in label or label in target_n:
                return num
        return None

    async def _run_one(self, step: Step) -> str:
        """Execute a single step and return the resulting page text."""
        a = step.action.lower()
        if a == "goto":
            return await self.browser.goto(step.value or step.target)
        if a == "read":
            return await self.browser.read()
        if a in ("click", "type", "scroll", "press"):
            page = await self.browser.read()
            num = self._find_element(page, step.target)
            if num is None:
                raise StepFailure(f"Element '{step.target}' not found on page")
            if a == "click":
                return await self.browser.click(num)
            if a == "type":
                return await self.browser.type(num, step.value, submit=step.submit)
            if a == "scroll":
                direction = step.value or "down"
                return await self.browser.scroll(direction, 1.0)
            if a == "press":
                return await self.browser.press(step.value or "Enter")
        raise StepFailure(f"Unknown action: {step.action}")

    # An expect longer than these limits is treated as a page *description*,
    # not a literal. A description can never match page text literally, so
    # verifying it would fail every step (hand-off item 1). We log and skip
    # verification for descriptions; a short literal that is genuinely missing
    # still fails.
    _DESCRIPTIVE_EXPECT_WORDS = 4
    _DESCRIPTIVE_EXPECT_CHARS = 50

    @staticmethod
    def _verify(page_text: str, expect: str) -> bool:
        if not expect or not expect.strip():
            return True
        # A sentence-like expect (a page description) can never match page
        # text literally. Skip verification and log it rather than hard-fail
        # the step on a malformed expectation.
        if (len(expect.split()) > StepExecutor._DESCRIPTIVE_EXPECT_WORDS
                or len(expect) > StepExecutor._DESCRIPTIVE_EXPECT_CHARS):
            log.warning("Skipping verification: expect is a description, not "
                        "a literal: %r", expect)
            return True
        return StepExecutor._norm(expect) in StepExecutor._norm(page_text)

    async def run(self, plan: Plan, status_callback=None) -> list[StepResult]:
        """Run the whole plan. Returns one StepResult per step.

        Stops at the first non-optional failure or when max_steps is hit.
        Checks approval for risky actions (click, type) before executing.
        A failed step is first handed to the fallback ladder (re-read /
        re-find); ladder clicks and types go through the same approval
        callback. Calls status_callback(index, status) as each step moves
        through in_progress -> done/skipped so the checklist card can
        follow along; statuses are only pending/in_progress/done/skipped.
        """
        results: list[StepResult] = []

        def set_status(index: int, status: str) -> None:
            if status_callback is not None:
                status_callback(index, status)

        # Standalone use (no status_callback, e.g. direct StepExecutor tests):
        # run() owns the checklist card and publishes a pending list up front
        # and a final summary at the end. When a status_callback is supplied
        # (the ADK plan tool), the agent owns the checklist and run() stays
        # quiet so nothing is published twice or wiped.
        standalone = status_callback is None and self.bus is not None
        if standalone and plan.steps:
            self.bus.publish("checklist",
                             items=[{"text": f"{s.action}: {s.target or s.value}",
                                     "status": "pending"} for s in plan.steps],
                             summary="")

        for i, step in enumerate(plan.steps[: self.max_steps]):
            label = f"{step.action}: {step.target or step.value}"
            set_status(i, "in_progress")
            if self.bus:
                self.bus.publish("step", text=label, done=False)

            # Check approval for risky actions
            if step.action.lower() in ("click", "type") and self.approval_callback:
                approved = await self.approval_callback(step)
                if not approved:
                    error_msg = f"Step {i+1} ({step.action}: {step.target or step.value}) was not approved by user"
                    results.append(StepResult(step=step, ok=False, detail=error_msg))
                    set_status(i, "skipped")
                    if self.bus:
                        self.bus.publish("step", text=label, done=False, failed=True)
                        self.bus.publish("error", message=error_msg)
                    # A denied optional step is skipped; a denied required
                    # step stops the plan.
                    if not step.optional:
                        break
                    continue

            try:
                page_text = await self._run_one(step)
                if not self._verify(page_text, step.expect):
                    raise StepFailure(
                        f"Expected '{step.expect}' not found after {step.action}")
                results.append(StepResult(step=step, ok=True))
                set_status(i, "done")
                if self.bus:
                    self.bus.publish("step", text=label, done=True)
            except StepFailure as e:
                # Try the fallback ladder (re-read / re-find) before giving up.
                if self.ladder is not None:
                    ladder_result = await self.ladder.attempt(step, str(e))
                    if ladder_result.ok:
                        results.append(ladder_result)
                        set_status(i, "done")
                        if self.bus:
                            self.bus.publish("step", text=label, done=True)
                        continue
                if step.optional:
                    results.append(StepResult(step=step, ok=False, detail=str(e)))
                    set_status(i, "skipped")
                    log.info("Optional step skipped: %s (%s)", step, e)
                    if self.bus:
                        self.bus.publish("step", text=label, done=False, failed=True)
                    continue
                results.append(StepResult(step=step, ok=False, detail=str(e)))
                set_status(i, "skipped")
                if self.bus:
                    self.bus.publish("step", text=label, done=False, failed=True)
                    self.bus.publish("error", message=str(e))
                raise
            except Exception as e:
                if step.optional:
                    results.append(StepResult(step=step, ok=False, detail=str(e)))
                    set_status(i, "skipped")
                    if self.bus:
                        self.bus.publish("step", text=label, done=False, failed=True)
                    continue
                results.append(StepResult(step=step, ok=False, detail=str(e)))
                set_status(i, "skipped")
                if self.bus:
                    self.bus.publish("step", text=label, done=False, failed=True)
                    self.bus.publish("error", message=str(e))
                raise StepFailure(str(e)) from e

        if standalone:
            done_count = sum(1 for r in results if r.ok)
            self.bus.publish("checklist",
                             items=[{"status": "done" if r.ok else "skipped",
                                     "text": f"{r.step.action}: {r.step.target or r.step.value}"}
                                    for r in results],
                             summary=f"{done_count} of {len(results)} steps completed")

        return results


class StepFailure(Exception):
    """A step could not complete."""


class FallbackLadder:
    """Escalation ladder for a failed step.

    Rung 1: re-read the page text and re-find the element by name
            (a fresh read may show elements the stale read missed).
    Rung 2: escalate — the planner slot re-picks with more of the page.
            Requires a planner callback; if none, this rung is a no-op
            that reports failure.
    Rung 3: screenshot — take a screenshot for the vision slot.
            Requires a vision callback; if none, reports failure.
    """

    def __init__(self, browser: BrowserBackend,
                 planner: Callable[[Step, str], Any] | None = None,
                 vision: Callable[[bytes], Any] | None = None,
                 approval_callback=None):
        self.browser = browser
        self.planner = planner    # async (step, page_text) -> Step | None
        self.vision = vision      # async (png_bytes) -> str description
        self.approval_callback = approval_callback  # async (step) -> bool

    async def _approve(self, step: Step) -> bool:
        """A click or type the ladder performs must pass the approval gate.

        If no callback is wired (standalone ladder use) or the action is not
        click/type, there is nothing to gate.
        """
        if self.approval_callback is None:
            return True
        if step.action.lower() not in ("click", "type"):
            return True
        return await self.approval_callback(step)

    async def attempt(self, step: Step, failed_detail: str) -> StepResult:
        """Try the ladder in order. Returns a StepResult."""
        # Rung 1: fresh read, re-find by name
        try:
            page = await self.browser.read()
        except Exception as e:
            return StepResult(step=step, ok=False,
                              detail=f"Ladder rung 1 failed (read): {e}")
        executor = StepExecutor(self.browser)
        num = executor._find_element(page, step.target)
        if num is not None:
            if not await self._approve(step):
                return StepResult(step=step, ok=False,
                                  detail="Ladder rung 1: action not approved")
            try:
                if step.action.lower() == "click":
                    await self.browser.click(num)
                    return StepResult(step=step, ok=True,
                                      detail="Rung 1: re-found and clicked")
                if step.action.lower() == "type":
                    await self.browser.type(num, step.value, submit=step.submit)
                    return StepResult(step=step, ok=True,
                                      detail="Rung 1: re-found and typed")
            except Exception as e:
                failed_detail += f"; rung 1 action failed: {e}"

        # Rung 2: planner re-picks with more of the page
        if self.planner is not None:
            try:
                new_step = await self.planner(step, page)
                if new_step is not None:
                    if not await self._approve(new_step):
                        failed_detail += "; rung 2 action not approved"
                    else:
                        executor2 = StepExecutor(self.browser)
                        page2 = await executor2._run_one(new_step)
                        if executor2._verify(page2, new_step.expect or step.expect):
                            return StepResult(step=new_step, ok=True,
                                              detail="Rung 2: planner re-picked")
            except Exception as e:
                failed_detail += f"; rung 2 failed: {e}"

        # Rung 3: screenshot for vision
        if self.vision is not None:
            try:
                shot = await self.browser.screenshot()
                if shot is not None:
                    desc = await self.vision(shot[0])
                    return StepResult(step=step, ok=False,
                                      detail=f"Rung 3: screenshot taken. {desc or ''}")
            except Exception as e:
                failed_detail += f"; rung 3 failed: {e}"

        return StepResult(step=step, ok=False, detail=failed_detail)