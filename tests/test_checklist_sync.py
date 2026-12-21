"""The checklist card and the "now doing" line follow what the browser is actually doing (hand-off items 1c-1e).

Before: the card came only from the plan tool. When a plan stopped early, the model carried on with the browser tools
directly and the card stayed frozen on the dead plan, with "pending" steps that would never run. These tests drive the
real tools with a fake browser and assert on the published checklist snapshots: what the widget would show.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from voicectl.agents.playbook import Plan, Step, StepFailure
from test_tool_error_handling import FakeBrowser, make_agent, tool


def cards(events):
    return [d["items"] for t, d in events if t == "checklist"]


def last_card(events):
    return cards(events)[-1]


@pytest.mark.asyncio
async def test_a_stopped_plan_is_skipped_and_the_card_keeps_following_the_browser(tmp_path):
    agent, events = make_agent(tmp_path, FakeBrowser())
    plan = Plan(goal="pizza recipe", steps=[
        Step(action="goto", value="https://www.google.com"),
        Step(action="type", target="q", value="pizza recipe"),
        Step(action="click", target="Google Search"),
    ])

    async def gen(goal):
        return plan

    class StopsAtStep2:
        def __init__(self, *a, **k): pass

        async def run(self, p, status_callback=None):
            status_callback(0, "in_progress")
            status_callback(0, "done")
            status_callback(1, "in_progress")
            raise StepFailure("Element 'q' not found on page")

    agent._generate_plan = gen
    import voicectl.agents.google_adk_agent as mod
    real = mod.StepExecutor
    mod.StepExecutor = StopsAtStep2
    try:
        out = await tool(agent, "plan")("pizza recipe")
    finally:
        mod.StepExecutor = real
    assert out.startswith("Failed:")
    after_plan = last_card(events)
    assert [i["status"] for i in after_plan] == ["done", "skipped", "skipped"]
    assert after_plan[0]["text"] == "Go to google.com"   # nothing left "pending"
    assert not any(t == "state" and d.get("state") == "idle" for t, d in events)  # no idle mid-turn (1d)

    await tool(agent, "browser_goto")("https://www.bing.com/search?q=pizza+recipe")
    assert last_card(events) == after_plan                                    # actions never add card items


async def _yes(*a, **k):
    return True


def _event(text=None, call=False):
    parts = []
    if text is not None:
        parts.append(SimpleNamespace(text=text, function_call=None))
    if call:
        parts.append(SimpleNamespace(text=None, function_call=SimpleNamespace(name="browser_scroll")))
    return SimpleNamespace(content=SimpleNamespace(parts=parts), turn_complete=False)


@pytest.mark.asyncio
async def test_empty_last_message_falls_back_to_the_last_thing_said(tmp_path):
    agent, events = make_agent(tmp_path, FakeBrowser())
    said = "Here is the recipe: 500 g flour, 325 ml water, 10 g salt, 7 g yeast."
    script = [_event(said), _event(call=True), _event("")]

    class Runner:
        async def run_async(self, **kw):
            for e in script:
                yield e

    async def ensure():
        return Runner(), "s1"

    agent._ensure_session = ensure
    final = ""
    async for ev in agent.stream_turn("pizza recipe", publish_result=False):
        final = getattr(ev, "text", final)
    assert final == said


@pytest.mark.asyncio
async def test_a_turn_that_ends_silently_after_a_failure_says_what_failed(tmp_path):
    """Seen on the Air: Chrome's Apple Events setting was off, goto failed, and the turn ended with no answer."""
    from voicectl.agents.chrome import JS_OFF_HELP

    class Off(FakeBrowser):
        async def goto(self, url):
            raise RuntimeError(JS_OFF_HELP)

    agent, events = make_agent(tmp_path, Off())

    class Runner:
        async def run_async(self, **kw):
            await tool(agent, "browser_goto")("https://www.linkedin.com")
            yield _event(call=True)
            yield _event("")                      # the model said nothing after the failure

    async def ensure():
        return Runner(), "s1"

    agent._ensure_session = ensure
    final = ""
    async for ev in agent.stream_turn("Can you get me my profile on linkedin", publish_result=False):
        final = getattr(ev, "text", final)
    assert "Allow JavaScript from Apple Events" in final and "View" in final


def test_the_adk_agent_yields_the_classes_the_voice_mode_checks_for():
    """The Prometheus voice mode matches agent events with isinstance against voicectl.agents.runner's classes.
    The ADK agent once defined its own copies, so the mode dropped every word: every answer was empty."""
    import voicectl.agents.google_adk_agent as adk
    import voicectl.agents.runner as runner
    for name in ("TextStart", "TextDelta", "TextEnd", "Finished"):
        assert getattr(adk, name) is getattr(runner, name), name


@pytest.mark.asyncio
async def test_chrome_setup_failure_gives_the_model_the_users_steps(tmp_path):
    from voicectl.agents.chrome import JS_OFF_HELP

    class Off(FakeBrowser):
        async def goto(self, url):
            raise RuntimeError(JS_OFF_HELP)

    agent, _ = make_agent(tmp_path, Off())
    out = await tool(agent, "browser_goto")("https://www.linkedin.com")
    assert out.startswith("Failed:") and "View, then Developer" in out
    assert "chrome_setup" not in out


# ---- the "now doing" line: real actions in plain words, no housekeeping ----

@pytest.mark.asyncio
async def test_step_line_shows_actions_in_plain_words_and_hides_scrolls_and_reads(tmp_path):
    agent, events = make_agent(tmp_path, FakeBrowser())
    agent._check_approval = _yes
    await tool(agent, "browser_goto")("https://www.linkedin.com/jobs/")
    await tool(agent, "browser_scroll")("down")
    await tool(agent, "browser_read")()
    await tool(agent, "browser_click")(7, "Click on the Easy Apply filter")
    steps = [d["text"] for t, d in events if t == "step"]
    assert steps == ["Go to linkedin.com", "Go to linkedin.com", "Click Easy Apply filter", "Click Easy Apply filter"]
    assert not cards(events)                                                   # actions never become card items


@pytest.mark.asyncio
async def test_a_failed_action_shows_failed_on_the_step_line(tmp_path):
    agent, events = make_agent(tmp_path, FakeBrowser(raise_on={"click"}))
    agent._check_approval = _yes
    out = await tool(agent, "browser_click")(17, "Jump to recipe")
    assert out.startswith("Failed:")
    assert [d for t, d in events if t == "step"][-1] == {"text": "Click Jump to recipe", "done": False, "failed": True}


# ---- the checklist card: the plan's goals, ticked off in the background ----

class FakeModel:
    """Answers the checklist's plan and track calls; records them."""

    def __init__(self, goals, done_after):
        self.goals, self.done_after, self.calls = goals, done_after, []

    async def __call__(self, prompt, max_tokens):
        self.calls.append(prompt)
        if "Break this request" in prompt:
            return json.dumps(self.goals)
        steps = prompt.split("What it has done so far (oldest first):")[1]
        done = [n for n, needle in self.done_after.items() if needle in steps or needle in prompt.split("Its final answer")[-1:][0] and "Its final answer" in prompt]
        return json.dumps({"done": done})


async def settle():
    for _ in range(20):
        await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_goals_are_planned_in_the_background_and_ticked_off_as_actions_finish(tmp_path):
    agent, events = make_agent(tmp_path, FakeBrowser())
    agent._check_approval = _yes                                               # typing with submit asks for approval
    model = FakeModel(["Open LinkedIn jobs", "Search VP AI roles", "Summarise the best matches"],
                      {1: "goto: https://www.linkedin.com/jobs/", 2: "type: VP AI", 3: "Here are 5 roles"})
    agent.milestones.ask = model
    agent.milestones.start("Find VP AI roles on LinkedIn")
    await settle()
    assert last_card(events) == [{"text": "Open LinkedIn jobs", "status": "in_progress"},
                                 {"text": "Search VP AI roles", "status": "pending"},
                                 {"text": "Summarise the best matches", "status": "pending"}]
    await tool(agent, "browser_goto")("https://www.linkedin.com/jobs/")
    await settle()
    assert [i["status"] for i in last_card(events)] == ["done", "in_progress", "pending"]
    await tool(agent, "browser_scroll")("down")                                # no goal for a scroll: nothing changes
    await settle()
    assert [i["status"] for i in last_card(events)] == ["done", "in_progress", "pending"]
    await tool(agent, "browser_type")(3, "VP AI", True)
    await settle()
    assert [i["status"] for i in last_card(events)] == ["done", "done", "in_progress"]
    await agent.milestones.finish("Here are 5 roles for you.")
    assert [i["status"] for i in last_card(events)] == ["done", "done", "done"]
    summary = [d["summary"] for t, d in events if t == "checklist"][-1]
    assert summary == "Working on: Find VP AI roles on LinkedIn"


@pytest.mark.asyncio
async def test_unfinished_goals_are_skipped_when_the_turn_ends(tmp_path):
    agent, events = make_agent(tmp_path, FakeBrowser())
    agent.milestones.ask = FakeModel(["Open LinkedIn jobs", "Set location to New York"], {1: "goto: https://www.linkedin.com/jobs/"})
    agent.milestones.start("Find roles in New York")
    await settle()
    await tool(agent, "browser_goto")("https://www.linkedin.com/jobs/")
    await settle()
    await agent.milestones.finish("I found roles, but couldn't set the location.")
    assert [i["status"] for i in last_card(events)] == ["done", "skipped"]


@pytest.mark.asyncio
async def test_a_quick_action_gets_no_card_and_a_broken_model_never_breaks_the_turn(tmp_path):
    agent, events = make_agent(tmp_path, FakeBrowser())
    agent.milestones.ask = FakeModel(["Open your LinkedIn profile"], {})
    agent.milestones.start("open my linkedin profile")
    await settle()
    assert not cards(events)

    async def down(prompt, max_tokens):
        raise RuntimeError("model server unreachable")

    agent.milestones.ask = down
    agent.milestones.start("Find VP AI roles on LinkedIn")
    await settle()
    await tool(agent, "browser_goto")("https://www.linkedin.com/jobs/")
    await agent.milestones.finish("Done.")
    assert not cards(events)


@pytest.mark.asyncio
async def test_tracking_never_blocks_the_agent(tmp_path):
    """A slow checklist model must not slow the browser tools: on_step only schedules work."""
    agent, events = make_agent(tmp_path, FakeBrowser())
    gate = asyncio.Event()

    async def slow(prompt, max_tokens):
        if "Break this request" in prompt:
            return json.dumps(["Open LinkedIn jobs", "Search roles"])
        await gate.wait()
        return json.dumps({"done": [1]})

    agent.milestones.ask = slow
    agent.milestones.start("Find roles")
    await settle()
    for _ in range(5):                                                         # all return at once although tracking hangs
        await asyncio.wait_for(tool(agent, "browser_goto")("https://www.linkedin.com/jobs/"), 1)
    gate.set()
    await settle()
    assert [i["status"] for i in last_card(events)] == ["done", "in_progress"]
