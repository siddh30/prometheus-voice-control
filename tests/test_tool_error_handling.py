"""Regression tests for hand-off blocker 1a: a failed browser step must not
end the whole turn.

Google ADK treats an exception raised inside a tool as fatal for the node, so
the browser tools must return the failure as their result ("Failed: ...")
instead of re-raising. These tests drive the REAL tools with a fake backend
that raises, and assert on the returned content and the published events --
not merely "no exception" (hermes_coding_guidelines B2/B3).

Blocker 1 (expect/verify) is covered separately in tests/test_plan_expect.py.
"""

from __future__ import annotations

import asyncio

import pytest

from voicectl.agents.google_adk_agent import PrometheusBrowserAgent
from voicectl.agents.playbook import Plan
from voicectl.core.config import Config
from voicectl.core.events import EventBus
from voicectl.core.memory import Memory

PAGE = (
    "[1] button Send message -> /s\n"
    "[2] link Docs -> /docs\n"
    "[3] textbox message box -> /m\n"
)


class FakeBrowser:
    """Configurable fake browser backend.

    ``raise_on`` names the methods that should raise (e.g. ``{"click"}``).
    Every method records its call and returns PAGE otherwise. ``screenshot``
    returns the real contract: ``tuple[bytes, str] | None``.
    """

    def __init__(self, raise_on=()):
        self.raise_on = set(raise_on)
        self.calls = []
        self.reads = 0

    def _maybe_raise(self, name):
        if name in self.raise_on:
            raise LookupError("No such element; call browser_read again.")

    async def goto(self, url):
        self.calls.append(("goto", url))
        self._maybe_raise("goto")
        return PAGE

    async def read(self):
        self.reads += 1
        self.calls.append(("read",))
        self._maybe_raise("read")
        return PAGE

    async def click(self, index):
        self.calls.append(("click", index))
        self._maybe_raise("click")
        return PAGE

    async def type(self, index, text, submit=False):
        self.calls.append(("type", index, text, submit))
        self._maybe_raise("type")
        return PAGE

    async def scroll(self, direction, amount=1.0):
        self.calls.append(("scroll", direction))
        self._maybe_raise("scroll")
        return PAGE

    async def press(self, key):
        self.calls.append(("press", key))
        self._maybe_raise("press")
        return PAGE

    async def back(self):
        self.calls.append(("back",))
        self._maybe_raise("back")
        return PAGE

    async def forward(self):
        self.calls.append(("forward",))
        self._maybe_raise("forward")
        return PAGE

    async def screenshot(self):
        self.calls.append(("screenshot",))
        self._maybe_raise("screenshot")
        return (b"x", "image/png")


def make_agent(tmp_path, browser):
    config = Config(raw={
        "agent": {"backend": "adk", "adk": {"model": "Qwen4-35B-A3B"},
                  "require_approval": True},
        "browser": {"backend": "playwright", "headless": True},
    })
    bus = EventBus()
    events = []
    real_publish = bus.publish

    def record(type, **data):
        events.append((type, data))
        return real_publish(type, **data)

    bus.publish = record
    agent = PrometheusBrowserAgent(config, bus, Memory(tmp_path / "m.db"), browser)
    return agent, events


def tool(agent, name):
    return next(t.func for t in agent._create_tools() if t.func.__name__ == name)


# ------------------------------------------------------- blocker 1a: click

@pytest.mark.asyncio
async def test_browser_click_returns_failure_string_not_exception(tmp_path):
    """A click whose backend raises must return 'Failed: ...' (not raise) so
    ADK hands it back to the model and the turn survives; the failed step is
    still published to the card."""
    b = FakeBrowser(raise_on={"click"})
    agent, events = make_agent(tmp_path, b)
    result = await tool(agent, "browser_click")(1, "results link")
    assert isinstance(result, str), f"tool must return a string, got {type(result)}"
    assert result.startswith("Failed:"), f"must be a Failed: result, got {result!r}"
    assert "No such element" in result, f"error text must reach the model: {result!r}"
    failed = [d for t, d in events if t == "step" and d.get("failed")]
    assert failed, "the failed step must still be published to the card"


# ------------------------------------------- blocker 1a: every tool, no raise

@pytest.mark.asyncio
@pytest.mark.parametrize("tool_name,method,args", [
    ("browser_goto", "goto", ("http://example.com",)),
    ("browser_read", "read", ()),
    ("browser_type", "type", (3, "hello", False)),
    ("browser_scroll", "scroll", ("down",)),
    ("browser_back", "back", ()),
    ("browser_forward", "forward", ()),
])
async def test_every_tool_returns_failure_not_exception(tmp_path, tool_name, method, args):
    """No browser tool may let a backend exception escape as a turn-killing
    raise; each returns a 'Failed: ...' result instead."""
    b = FakeBrowser(raise_on={method})
    agent, events = make_agent(tmp_path, b)
    result = await tool(agent, tool_name)(*args)
    assert isinstance(result, str), f"{tool_name} must return a string"
    assert result.startswith("Failed:"), f"{tool_name} must return Failed:, got {result!r}"
    failed = [d for t, d in events if t == "step" and d.get("failed")]
    assert failed, f"{tool_name}: failed step must be published to the card"


@pytest.mark.asyncio
async def test_browser_screenshot_failure_does_not_raise(tmp_path):
    """screenshot returns bytes; a backend failure must not raise and must
    still mark the step failed on the card."""
    b = FakeBrowser(raise_on={"screenshot"})
    agent, events = make_agent(tmp_path, b)
    result = await tool(agent, "browser_screenshot")()
    assert isinstance(result, bytes), f"screenshot must return bytes, got {type(result)}"
    failed = [d for t, d in events if t == "step" and d.get("failed")]
    assert failed, "failed screenshot must be published to the card"


# ------------------------------------------- blocker 1a: consecutive cap

@pytest.mark.asyncio
async def test_consecutive_failure_counter_increments_and_resets(tmp_path):
    """Loop guard: consecutive tool failures are counted and a success resets
    the count, so a model stuck on a dead element stops the turn instead of
    looping to the event limit."""
    b = FakeBrowser(raise_on={"click"})
    agent, events = make_agent(tmp_path, b)
    click = tool(agent, "browser_click")
    assert not agent._failure_cap_reached()
    for _ in range(agent.MAX_CONSECUTIVE_FAILURES):
        result = await click(1, "results link")
        assert result.startswith("Failed:")
    assert agent._consecutive_failures == agent.MAX_CONSECUTIVE_FAILURES
    assert agent._failure_cap_reached(), "cap must be reached after MAX failures"

    # a successful action resets the counter
    ok_agent, _ = make_agent(tmp_path, FakeBrowser())
    await tool(ok_agent, "browser_click")(1, "results link")
    assert ok_agent._consecutive_failures == 0
    assert not ok_agent._failure_cap_reached()


# --------------------------------------- blocker 1a/1: plan tool catches it

@pytest.mark.asyncio
async def test_plan_tool_catches_step_failure_and_returns_message(tmp_path):
    """A non-optional step that fails (element not found) must not escape the
    plan tool as an exception; it returns a 'Failed' message and announces an
    error event so ADK does not kill the turn."""
    b = FakeBrowser()  # read works, but the target never exists
    agent, events = make_agent(tmp_path, b)

    plan = Plan(goal="g")
    plan.add(action="click", target="Nonexistent Button")

    async def fake_generate(goal):
        return plan

    agent._generate_plan = fake_generate

    try:
        result = await asyncio.wait_for(tool(agent, "plan")("g"), timeout=5)
    except Exception as e:  # noqa: BLE001 - the test asserts it does NOT raise
        result = f"RAISED: {e!r}"
    assert not result.startswith("RAISED"), f"plan tool must not raise: {result}"
    assert "failed" in result.lower() or "Failed" in result, \
        f"plan tool must report the failure, got {result!r}"
    assert any(t == "error" for t, _ in events), \
        "the step failure must be announced as an error event"