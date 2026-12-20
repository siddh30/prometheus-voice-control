"""Spec tests for the `plan` tool: approval, checklist, plan parsing, fallback.

Written by the Mac verifier from probes against the real `plan` tool.
They drive the REAL tool (agent._create_tools()["plan"]) with
require_approval=True and stub only the model call (_generate_plan).

Tests marked xfail(strict=True) describe behaviour the design requires but the
code does not have yet. When you fix one, delete ONLY its xfail marker. Do not
edit the assertions. A strict xfail that starts passing fails the suite until
the marker is removed, so you cannot forget.
"""

import asyncio
import json
import re
from pathlib import Path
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
        self.actions = []          # ("click", 1), ("type", 3, "hi", True) ...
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
    """Run the real plan tool. `answers` is a list of bool replies, one per
    approval prompt, consumed in order. Returns (summary_or_exc, prompts)."""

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


# --------------------------------------------------------------- approval

@pytest.mark.asyncio
async def test_risky_click_asks_and_does_not_run_when_denied(tmp_path):
    b = RecordingBrowser()
    agent, _ = make_agent(tmp_path, b)
    await run_plan(agent, plan_of(dict(action="click", target="Send message")), [False])
    assert b.actions == []


@pytest.mark.asyncio
async def test_risky_click_runs_after_approval(tmp_path):
    b = RecordingBrowser()
    agent, _ = make_agent(tmp_path, b)
    _, prompts = await run_plan(agent, plan_of(dict(action="click", target="Send message")), [True])
    assert len(prompts) == 1
    assert b.actions == [("click", 1)]


@pytest.mark.asyncio
async def test_non_risky_click_needs_no_prompt(tmp_path):
    b = RecordingBrowser()
    agent, _ = make_agent(tmp_path, b)
    _, prompts = await run_plan(agent, plan_of(dict(action="click", target="Docs")), [])
    assert prompts == []
    assert b.actions == [("click", 4)]


@pytest.mark.xfail(strict=True, reason="spec: type with submit=True must be gated like a send")
@pytest.mark.asyncio
async def test_type_with_submit_asks_approval_and_waits(tmp_path):
    b = RecordingBrowser()
    agent, _ = make_agent(tmp_path, b)
    step = dict(action="type", target="message box", value="hello", submit=True)
    _, prompts = await run_plan(agent, plan_of(step), [False])
    assert len(prompts) == 1, "submitting text must ask the user first"
    assert b.actions == [], "denied submit must not run"


@pytest.mark.xfail(strict=True, reason="spec: each distinct risky action must be asked separately")
@pytest.mark.asyncio
async def test_denying_one_risky_click_does_not_silence_another(tmp_path):
    b = RecordingBrowser()
    agent, _ = make_agent(tmp_path, b)
    plan = plan_of(
        dict(action="click", target="Send message", optional=True),
        dict(action="click", target="Delete account"),
    )
    _, prompts = await run_plan(agent, plan, [False, False])
    assert len(prompts) == 2, "the second, different risky click must also ask"
    assert b.actions == []


# -------------------------------------------------------------- checklist

@pytest.mark.xfail(strict=True, reason="spec: run() must not wipe the checklist with an empty one")
@pytest.mark.asyncio
async def test_checklist_never_wiped_after_plan_published(tmp_path):
    b = RecordingBrowser()
    agent, events = make_agent(tmp_path, b)
    await run_plan(agent, plan_of(dict(action="click", target="Docs")), [])
    checklists = [d for t, d in events if t == "checklist"]
    assert checklists, "a checklist must be published"
    assert checklists[0]["items"], "first checklist must contain the plan steps"
    assert all(c["items"] for c in checklists), "no later checklist may be empty"


@pytest.mark.xfail(strict=True, reason="spec: only pending/in_progress/done/skipped are valid statuses")
@pytest.mark.asyncio
async def test_checklist_statuses_valid_even_when_step_fails(tmp_path):
    b = RecordingBrowser()
    agent, events = make_agent(tmp_path, b)
    # Optional failing step lets run() finish and publish its final checklist.
    plan = plan_of(dict(action="click", target="Nonexistent thing", optional=True),
                   dict(action="click", target="Docs"))
    await run_plan(agent, plan, [])
    seen = set()
    for t, d in events:
        if t == "checklist":
            for item in d["items"]:
                seen.add(item["status"])
            if d.get("status"):
                seen.add(d["status"])
    assert seen, "expected at least one checklist with statuses"
    assert seen <= VALID_STATUSES, f"invalid statuses: {seen - VALID_STATUSES}"


@pytest.mark.xfail(strict=True, reason="spec: checklist is updated per step (in_progress then done)")
@pytest.mark.asyncio
async def test_checklist_updates_per_step(tmp_path):
    b = RecordingBrowser()
    agent, events = make_agent(tmp_path, b)
    await run_plan(agent, plan_of(dict(action="click", target="Docs")), [])
    statuses = [[i["status"] for i in d["items"]] for t, d in events if t == "checklist"]
    flat = [s for group in statuses for s in group]
    assert "in_progress" in flat
    assert statuses[-1] == ["done"]


# ------------------------------------------------------- plan generation

def fake_completion(content, captured=None):
    async def acompletion(**kwargs):
        if captured is not None:
            captured.update(kwargs)
        msg = SimpleNamespace(content=content)
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])
    return acompletion


GOOD = json.dumps({"goal": "g", "steps": [{"action": "click", "target": "Docs", "expect": ""}]})


@pytest.mark.asyncio
async def test_generate_plan_parses_plain_json(tmp_path):
    agent, _ = make_agent(tmp_path, RecordingBrowser())
    with patch("litellm.acompletion", fake_completion(GOOD)):
        plan = await agent._generate_plan("g")
    assert [s.action for s in plan.steps] == ["click"]


@pytest.mark.xfail(strict=True, reason="spec: models wrap JSON in ``` fences; must be tolerated")
@pytest.mark.asyncio
async def test_generate_plan_accepts_code_fenced_json(tmp_path):
    agent, _ = make_agent(tmp_path, RecordingBrowser())
    with patch("litellm.acompletion", fake_completion(f"```json\n{GOOD}\n```")):
        plan = await agent._generate_plan("g")
    assert [s.action for s in plan.steps] == ["click"]
    assert plan.steps[0].target == "Docs"


@pytest.mark.xfail(strict=True, reason="spec: unparseable plan must fail loudly, not run a silent read-only plan")
@pytest.mark.asyncio
async def test_unparseable_plan_fails_loudly_and_does_nothing(tmp_path):
    b = RecordingBrowser()
    agent, events = make_agent(tmp_path, b)
    with patch("litellm.acompletion", fake_completion("sorry, I cannot do that")):
        tool = next(t.func for t in agent._create_tools() if t.func.__name__ == "plan")
        try:
            result = await tool("g")
        except Exception:
            result = "raised"
    assert b.reads == 0 and b.actions == [], "no browser calls on a failed plan"
    errored = any(t == "error" for t, _ in events) or result == "raised" \
        or "could not" in str(result).lower() or "failed" in str(result).lower()
    assert errored, "user/model must be told the plan failed"


@pytest.mark.xfail(strict=True, reason="spec: planning call must disable thinking like the main model call")
@pytest.mark.asyncio
async def test_generate_plan_disables_thinking(tmp_path):
    agent, _ = make_agent(tmp_path, RecordingBrowser())
    captured = {}
    with patch("litellm.acompletion", fake_completion(GOOD, captured)):
        await agent._generate_plan("g")
    extra = json.dumps(captured.get("extra_body", {}))
    assert captured.get("reasoning_effort") == "none" or "enable_thinking" in extra


# ------------------------------------------------------ playbook hygiene

@pytest.mark.xfail(strict=True, reason="spec: remove the shadowed duplicate _verify")
def test_step_executor_has_exactly_one_verify_definition():
    src = Path(__file__).resolve().parent.parent / "src/voicectl/agents/playbook.py"
    text = src.read_text()
    cls = text.split("class StepExecutor", 1)[1].split("\nclass ", 1)[0]
    assert len(re.findall(r"def _verify\(", cls)) == 1


# --------------------------------------------------------- fallback ladder

@pytest.mark.xfail(strict=True, reason="spec: design requires fallback ladder (re-read, re-find) in plan execution")
@pytest.mark.asyncio
async def test_missing_element_recovers_via_reread(tmp_path):
    # First read lacks the element, later reads have it (late-rendering page).
    b = RecordingBrowser(pages=["[9] link Other -> /o\n", PAGE])
    agent, _ = make_agent(tmp_path, b)
    result, _ = await run_plan(agent, plan_of(dict(action="click", target="Docs")), [])
    assert b.actions == [("click", 4)], "ladder rung 1 (re-read) should find it"


@pytest.mark.asyncio
async def test_risky_click_with_late_element_still_asks(tmp_path):
    b = RecordingBrowser(pages=["[9] link Other -> /o\n", PAGE])
    agent, _ = make_agent(tmp_path, b)
    _, prompts = await run_plan(agent, plan_of(dict(action="click", target="Send message")), [False])
    assert len(prompts) == 1
    assert b.actions == []
