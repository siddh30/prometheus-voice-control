"""Tests for the playbook engine.

Uses a fake browser backend so the tests are deterministic and can run
anywhere (Spark, Mac, CI). Asserts on content, not just "no exception".
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import pytest
from voicectl.agents.playbook import (
    Plan, Step, StepExecutor, StepFailure, StepResult, FallbackLadder,
)


PAGE_1 = """URL: https://example.com/login
TITLE: Example Login

TEXT:
Welcome to the example site.

ELEMENTS:
[1] input(email) Email address
[2] input(password) Password
[3] button(type=submit) Sign in
[4] a Sign up
"""

PAGE_2 = """URL: https://example.com/dashboard
TITLE: Dashboard

TEXT:
You are signed in.

ELEMENTS:
[1] a Settings
[2] button Sign out
"""


class FakeBrowser:
    """A browser backend stub that serves canned pages in sequence."""

    def __init__(self, pages: list[str]):
        self.pages = pages
        self.idx = 0
        self.calls: list[tuple] = []
        self.last_url = ""
        self.last_title = ""

    async def goto(self, url: str) -> str:
        self.calls.append(("goto", url))
        self.last_url = url
        page = self.pages[min(self.idx, len(self.pages) - 1)]
        return page

    async def read(self) -> str:
        self.calls.append(("read",))
        return self.pages[min(self.idx, len(self.pages) - 1)]

    async def click(self, index: int) -> str:
        self.calls.append(("click", index))
        self.idx = min(self.idx + 1, len(self.pages) - 1)
        return self.pages[self.idx]

    async def type(self, index: int, text: str, submit: bool) -> str:
        self.calls.append(("type", index, text, submit))
        return self.pages[min(self.idx, len(self.pages) - 1)]

    async def scroll(self, direction: str, amount: float) -> str:
        self.calls.append(("scroll", direction))
        return self.pages[min(self.idx, len(self.pages) - 1)]

    async def press(self, key: str) -> str:
        self.calls.append(("press", key))
        return self.pages[min(self.idx, len(self.pages) - 1)]

    async def back(self) -> str:
        self.calls.append(("back",))
        return self.pages[min(self.idx, len(self.pages) - 1)]

    async def forward(self) -> str:
        self.calls.append(("forward",))
        return self.pages[self.idx]

    def has_page(self) -> bool:
        return True

    async def screenshot(self):
        return b"\x89PNG-fake", "image/png"

    async def close(self) -> None:
        pass

    async def media(self, action: str) -> str:
        return "NO_MEDIA"


def make_plan_login() -> Plan:
    p = Plan(goal="Sign in to example.com")
    p.add("goto", value="https://example.com/login", expect="Sign in")
    p.add("type", target="Email address", value="user@example.com")
    p.add("type", target="Password", value="secret", submit=True)
    p.add("click", target="Sign in", expect="signed in")
    return p


@pytest.mark.asyncio
async def test_plan_runs_and_verifies():
    """A correct plan against canned pages completes and every expect matches."""
    browser = FakeBrowser([PAGE_1, PAGE_2])
    plan = make_plan_login()
    executor = StepExecutor(browser, max_steps=10)

    results = await executor.run(plan)

    assert len(results) == 4, f"Expected 4 step results, got {len(results)}"
    assert all(r.ok for r in results), f"Some steps failed: {[r.detail for r in results if not r.ok]}"
    # Assert on content: the steps ran in order against the right targets
    assert browser.calls[0] == ("goto", "https://example.com/login")
    assert ("type", 1, "user@example.com", False) in browser.calls
    assert ("click", 3) in browser.calls, "Should have clicked element 3 (Sign in)"
    # Verify the page transitioned
    assert browser.idx == 1, "Should have advanced to PAGE_2 after click"


@pytest.mark.asyncio
async def test_failed_expect_raises_stepfailure():
    """When the expected text is missing, a StepFailure is raised with detail."""
    browser = FakeBrowser(["TITLE: Wrong page\n\nELEMENTS:\n[1] a Nothing here\n"])
    plan = Plan(goal="will fail")
    plan.add("goto", value="https://example.com/login", expect="SIGNIN_NOT_PRESENT")

    executor = StepExecutor(browser, max_steps=10)
    with pytest.raises(StepFailure) as exc_info:
        await executor.run(plan)

    assert "SIGNIN_NOT_PRESENT" in str(exc_info.value)


@pytest.mark.asyncio
async def test_missing_element_raises():
    """A click on a target not present on the page raises StepFailure."""
    browser = FakeBrowser([PAGE_1])
    plan = Plan(goal="click missing")
    plan.add("click", target="Nonexistent button", expect="")

    executor = StepExecutor(browser, max_steps=10)
    with pytest.raises(StepFailure) as exc_info:
        await executor.run(plan)

    assert "Nonexistent button" in str(exc_info.value)


@pytest.mark.asyncio
async def test_optional_step_continues():
    """An optional step that fails does not stop the plan."""
    browser = FakeBrowser([PAGE_1, PAGE_2])
    plan = Plan(goal="with optional")
    plan.add("goto", value="https://example.com/login")
    plan.add("click", target="Missing element", optional=True)  # will fail
    plan.add("click", target="Sign in", expect="signed in")

    executor = StepExecutor(browser, max_steps=10)
    results = await executor.run(plan)

    assert len(results) == 3
    assert results[0].ok and not results[1].ok and results[2].ok


@pytest.mark.asyncio
async def test_fallback_ladder_rung1():
    """Rung 1 of the ladder re-reads and re-finds the element."""
    # First read: target missing. After a re-read, the element appears.
    class FlakyBrowser(FakeBrowser):
        def __init__(self):
            super().__init__(["ELEMENTS:\n[1] a Other\n", PAGE_1])
            self.reads = 0

        async def read(self) -> str:
            self.reads += 1
            self.calls.append(("read",))
            return self.pages[min(self.reads - 1, len(self.pages) - 1)]

    browser = FlakyBrowser()
    ladder = FallbackLadder(browser)
    step = Step(action="click", target="Sign in", expect="signed in")

    # First attempt fails because the element is missing
    executor = StepExecutor(browser)
    with pytest.raises(StepFailure):
        await executor.run(Plan(goal="x", steps=[step]))

    # Now the ladder should find it on re-read
    result = await ladder.attempt(step, "initial failure")
    assert result.ok, f"Ladder should have succeeded: {result.detail}"
    assert "Rung 1" in result.detail
    assert ("click", 3) in browser.calls