"""Real-flow tests for the plan tool, one per fix.

These drive the REAL `plan` tool through the REAL approval gate
(RISKY_WORDS -> approval event -> user reply), the REAL checklist
publisher, and the REAL FallbackLadder. Unlike the injected-deny style,
nothing is stubbed except the model call (_generate_plan), and assertions
are made on event content, not merely "no exception".

Covers the fixes in tests/test_plan_approval_spec.py from an independent
angle so a regression in either direction is caught.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from voicectl.agents.google_adk_agent import PrometheusBrowserAgent
from voicectl.agents.playbook import Plan
from voicectl.core.config import Config
from voicectl.core.events import EventBus
from voicectl.core.memory import Memory

VALID_STATUSES = {"pending", "in_progress", "done", "skipped"}

PAGE = (
    "[1] button Send message -> /s\n"
    "[2] button Delete account -> /d\n"
    "[3] textbox message box -> /m\n"
    "[4] link Docs -> /docs\n"
)


class RecordingBrowser:
    """Records every state-changing action. read() returns PAGE."""

    def __init__(self, pages=None):
        self.actions = []
        self.pages = list(pages) if pages else None
        self.reads = 0

    async def goto(self, url):
        return PAGE

    async def read(self):
        self.reads += 1
        if self.pages:
            return self.pages.pop(0) if len(self.pages) > 1 else self.pages[0]
        return PAGE

    async def click(self, index):
        self.actions.append(("click", index))
        return PAGE

    async def type(self, index, text, submit=False):
        self.actions.append(("type", index, text, submit))
        return PAGE

    async def scroll(self, direction, amount=1.0):
        return PAGE

    async def press(self, key):
        return PAGE

    async def back(self):
        return PAGE

    async def forward(self):
        return PAGE

    async def screenshot(self):
        return b"x"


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


def plan_of(*steps):
    p = Plan(goal="g")
    for s in steps:
        p.add(**s)
    return p


async def run_plan(agent, plan, answers):
    """Run the real plan tool. `answers` are bool replies consumed in order."""

    async def fake_generate(goal):
        return plan

    agent._generate_plan = fake_generate
    tool = next(t.func for t in agent._create_tools() if t.func.__name__ == "plan")
    prompts = []

    async def responder():
        remaining = list(answers)
        while True:
            await asyncio.sleep(0.01)
            pa = agent.pending_approval
            if pa is not None:
                prompts.append(pa)
                agent.respond_approval(remaining.pop(0) if remaining else False)
                await asyncio.sleep(0.02)

    task = asyncio.create_task(responder())
    try:
        result = await asyncio.wait_for(tool("g"), timeout=5)
    except Exception as e:  # noqa: BLE001 - tests inspect the exception
        result = e
    finally:
        task.cancel()
    return result, prompts


def fake_completion(content):
    async def acompletion(**kwargs):
        msg = SimpleNamespace(content=content)
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])
    return acompletion


# --------------------------------------------------------------- fix 1: submit

@pytest.mark.asyncio
async def test_real_gate_submit_type_asks_and_plain_type_does_not(tmp_path):
    """Fix 1 real flow: submit=True hits RISKY_WORDS and waits for approval;
    a plain type with no risky word is never gated."""
    # submit=True -> asks, and does not run until approved
    b = RecordingBrowser()
    agent, events = make_agent(tmp_path, b)
    step = dict(action="type", target="message box", value="hello", submit=True)
    _, prompts = await run_plan(agent, plan_of(step), [True])
    approval_texts = [d.get("text", "") for t, d in events if t == "approval"]
    assert len(prompts) == 1, "submitting text must ask exactly once"
    assert len(approval_texts) == 1 and "submit" in approval_texts[0].lower(), \
        f"approval prompt must mention submit, got {approval_texts}"
    assert b.actions == [("type", 3, "hello", True)], "approved submit must run"

    # submit=False, neutral text -> never gated, runs immediately
    b2 = RecordingBrowser()
    agent2, events2 = make_agent(tmp_path, b2)
    step2 = dict(action="type", target="message box", value="hello", submit=False)
    _, prompts2 = await run_plan(agent2, plan_of(step2), [])
    assert prompts2 == [], "a plain type must not ask"
    assert not any(t == "approval" for t, _ in events2)
    assert b2.actions == [("type", 3, "hello", False)]


# --------------------------------------------------------- fix 2: denial keys

@pytest.mark.asyncio
async def test_denied_risky_does_not_silence_a_different_risky_action(tmp_path):
    """Fix 2 real flow: two distinct risky clicks get distinct keys; denying
    the first still lets the second ask (and its prompt names the right target)."""
    b = RecordingBrowser()
    agent, events = make_agent(tmp_path, b)
    plan = plan_of(
        dict(action="click", target="Send message", optional=True),
        dict(action="click", target="Delete account"),
    )
    _, prompts = await run_plan(agent, plan, [False, False])
    approval_texts = [d.get("text", "") for t, d in events if t == "approval"]
    assert len(prompts) == 2, "each distinct risky click must ask"
    assert len(approval_texts) == 2
    assert "Send message" in approval_texts[0]
    assert "Delete account" in approval_texts[1]
    assert b.actions == [], "neither denied click may run"


# ------------------------------------------------------------- fix 3: checklist

@pytest.mark.asyncio
async def test_checklist_text_and_status_transitions_via_plan_tool(tmp_path):
    """Fix 3 real flow: the plan tool publishes the step text once, then moves
    it pending -> in_progress -> done; every status is a valid one."""
    b = RecordingBrowser()
    agent, events = make_agent(tmp_path, b)
    await run_plan(agent, plan_of(dict(action="click", target="Docs")), [])
    checklists = [d for t, d in events if t == "checklist"]
    assert checklists, "a checklist must be published"
    assert checklists[0]["items"][0]["text"] == "Click 'Docs'"
    assert checklists[0]["items"][0]["status"] == "pending"
    statuses = [i["status"] for c in checklists for i in c["items"]]
    assert "in_progress" in statuses
    assert checklists[-1]["items"][0]["status"] == "done"
    assert set(statuses) <= VALID_STATUSES, f"invalid statuses: {set(statuses)}"


# ------------------------------------------------------- fix 4: plan generation

@pytest.mark.asyncio
async def test_garbage_model_output_is_announced_and_never_executed(tmp_path):
    """Fix 4 real flow: unparseable model output is announced (error event +
    a 'could not'/'failed' result) and performs zero browser calls."""
    b = RecordingBrowser()
    agent, events = make_agent(tmp_path, b)
    with patch("litellm.acompletion", fake_completion("I am not sure how to do that.")):
        tool = next(t.func for t in agent._create_tools() if t.func.__name__ == "plan")
        try:
            result = await tool("g")
        except Exception:  # noqa: BLE001
            result = "raised"
    assert b.reads == 0 and b.actions == [], "no browser calls on a failed plan"
    errored = any(t == "error" for t, _ in events) \
        or result == "raised" \
        or "could not" in str(result).lower() \
        or "failed" in str(result).lower()
    assert errored, "user/model must be told the plan failed"


# ----------------------------------------------------------- fix 6: fallback

@pytest.mark.asyncio
async def test_risky_click_recovered_by_ladder_asks_exactly_once(tmp_path):
    """Fix 6 real flow: a risky click whose element only appears on a re-read
    is recovered by the ladder, and the approval cache means the ladder retry
    is NOT asked about a second time."""
    b = RecordingBrowser(pages=["[9] link Other -> /o\n", PAGE])
    agent, events = make_agent(tmp_path, b)
    _, prompts = await run_plan(agent, plan_of(dict(action="click", target="Send message")), [True])
    assert len(prompts) == 1, "the ladder retry must reuse the first approval, not re-ask"
    assert b.actions == [("click", 1)], "ladder rung 1 should find and click it once"


# --------------------------------------------- fix 2b: individual-tool keys

def _click_tool(agent):
    return next(t.func for t in agent._create_tools() if t.func.__name__ == "browser_click")


async def _drive_clicks(agent, answers, calls):
    prompts = []

    async def responder():
        remaining = list(answers)
        while True:
            await asyncio.sleep(0.01)
            if agent.pending_approval is not None:
                prompts.append(agent.pending_approval)
                agent.respond_approval(remaining.pop(0) if remaining else False)
                await asyncio.sleep(0.02)

    task = asyncio.create_task(responder())
    try:
        for index, desc in calls:
            await asyncio.wait_for(_click_tool(agent)(index, desc), timeout=5)
    finally:
        task.cancel()
    return prompts


@pytest.mark.asyncio
async def test_individual_click_denial_does_not_silence_a_different_element(tmp_path):
    """Fix 2b real flow: browser_click keys per element, so denying one risky
    click does not silence a different risky click in the same turn."""
    b = RecordingBrowser()
    agent, events = make_agent(tmp_path, b)
    prompts = await _drive_clicks(agent, [False, False],
                                  [(1, "Send message"), (2, "Delete account")])
    assert len(prompts) == 2, "each distinct risky click must ask its own question"
    assert b.actions == [], "neither denied click may run"


@pytest.mark.asyncio
async def test_approving_one_click_never_auto_approves_another_element(tmp_path):
    """Fix 2b real flow: the approval cache must not leak to index-keyed
    individual-tool calls, so approving one element never auto-approves a
    different element later in the turn."""
    b = RecordingBrowser()
    agent, events = make_agent(tmp_path, b)
    prompts = await _drive_clicks(agent, [True, True],
                                  [(1, "Send message"), (2, "Delete account")])
    assert len(prompts) == 2, "approving one click must not auto-approve another element"
    assert b.actions == [("click", 1), ("click", 2)], "both approved clicks run"