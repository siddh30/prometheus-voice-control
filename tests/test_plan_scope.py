"""Regression tests for hand-off item 3 and item 1e point 3 (planner scope
and targets).

Item 3: a "go to a site" request produced a 14-step card that included
"Checkout", "Add to Cart" and "Type user's delivery address". The planner
prompt must scope the plan to what the user asked, stop ordering plans at
the approval step, and the code must cap over-long plans (announced, never
silent).

Item 1e pt3: the planner used the input's name attribute ("q") as a target;
StepExecutor matches visible labels, so every such step failed with
"Element 'q' not found". The prompt must demand visible-text targets and
forbid name attributes / ids / CSS selectors.

Prompt-content assertions follow the pattern of tests/test_plan_expect.py:
capture the prompt via a fake acompletion and assert on its text. The cap
test drives the real _generate_plan with a fake model and asserts on the
returned Plan and the published events.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from voicectl.agents.google_adk_agent import PrometheusBrowserAgent
from voicectl.core.config import Config
from voicectl.core.events import EventBus
from voicectl.core.memory import Memory


class NullBrowser:
    """Browser backend that is never touched: _generate_plan only calls the
    model. Present so the agent constructor is satisfied."""

    last_url = ""
    last_title = ""

    async def goto(self, url):
        return ""

    async def read(self):
        return ""

    async def click(self, index):
        return ""

    async def type(self, index, text, submit=False):
        return ""

    async def scroll(self, direction, amount=1.0):
        return ""

    async def press(self, key):
        return ""

    async def back(self):
        return ""

    async def forward(self):
        return ""

    async def media(self, action):
        return ""

    def has_page(self):
        return True

    async def screenshot(self):
        return (b"", "")

    async def close(self):
        pass


def make_agent(tmp_path, steps_payload):
    """Agent whose model always answers with the given JSON plan, plus a
    bus that records every published event."""
    body = json.dumps(steps_payload)
    captured = {}

    async def fake_acompletion(**kwargs):
        captured["messages"] = kwargs.get("messages", [])
        msg = SimpleNamespace(content=body)
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

    config = Config(raw={"agent": {"backend": "adk",
                                   "adk": {"model": "Qwen4-35B-A3B"},
                                   "risk": {"enabled": False}}})
    bus = EventBus()
    events = []
    real_publish = bus.publish

    def record(type, **data):
        events.append((type, data))
        return real_publish(type, **data)

    bus.publish = record
    agent = PrometheusBrowserAgent(config, bus,
                                   Memory(tmp_path / "m.db"), NullBrowser())
    return agent, events, captured, patch("litellm.acompletion", fake_acompletion)


def _steps(n, action="read"):
    return {"goal": "g", "steps": [{"action": action, "expect": ""} for _ in range(n)]}


# ------------------------------------------- item 3: the prompt's scope rules

@pytest.mark.asyncio
async def test_plan_prompt_forbids_unrequested_steps(tmp_path):
    """The hand-off's exact failure: 'go to a site' produced Checkout,
    Add to Cart and delivery-address steps. The prompt must forbid planning
    beyond what the user asked and must stop ordering plans at the approval
    step."""
    agent, events, captured, ctx = make_agent(tmp_path, _steps(1))
    with ctx:
        await agent._generate_plan("go to a site")
    prompt = captured["messages"][0]["content"].lower()
    assert "only the steps the user asked for" in prompt
    assert "checkout" in prompt and "add-to-cart" in prompt
    assert "delivery-address" in prompt
    assert "approval" in prompt, "ordering plans must stop at the approval step"
    assert "last step" in prompt


@pytest.mark.asyncio
async def test_plan_prompt_forbids_name_attribute_targets(tmp_path):
    """1e pt3: targets must be visible text (label/placeholder/button text),
    never a name attribute, id or CSS selector like 'q'."""
    agent, events, captured, ctx = make_agent(tmp_path, _steps(1))
    with ctx:
        await agent._generate_plan("find recipes")
    prompt = captured["messages"][0]["content"].lower()
    assert "visible text" in prompt
    assert "name attribute" in prompt
    assert "css selector" in prompt
    # The old failure mode, named explicitly so the model cannot miss it.
    assert '"q"' in prompt


@pytest.mark.asyncio
async def test_plan_prompt_keeps_the_expect_rules(tmp_path):
    """The item-1 fixes must survive: a one-or-two-word literal (or "") and
    never a page description. Pinned here and in tests/test_plan_expect.py."""
    agent, events, captured, ctx = make_agent(tmp_path, _steps(1))
    with ctx:
        await agent._generate_plan("find recipes")
    prompt = captured["messages"][0]["content"].lower()
    assert "one or two word" in prompt or "1-2 word" in prompt
    assert "never describe" in prompt or "do not describe" in prompt


# ------------------------------------------- item 3: the code-level cap

@pytest.mark.asyncio
async def test_over_long_plan_is_capped_and_announced(tmp_path):
    """A 12-step plan for a one-line request must come back capped at
    MAX_PLAN_STEPS, and the user must be told (A6: announce caps, never
    truncate silently)."""
    agent, events, captured, ctx = make_agent(tmp_path, _steps(12))
    with ctx:
        plan = await agent._generate_plan("go to a site")
    assert len(plan.steps) == agent.MAX_PLAN_STEPS == 8
    notices = [d for t, d in events if t == "notice"]
    assert notices, "capping a plan must be announced, not silent"
    assert "8" in notices[0]["text"]


@pytest.mark.asyncio
async def test_plan_within_the_cap_is_untouched(tmp_path):
    """The cap must not touch plans that fit: 8 steps in, 8 steps out, no
    notice."""
    agent, events, captured, ctx = make_agent(tmp_path, _steps(8))
    with ctx:
        plan = await agent._generate_plan("go to a site")
    assert len(plan.steps) == 8
    assert not [d for t, d in events if t == "notice"]
