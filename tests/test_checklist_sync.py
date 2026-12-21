"""The checklist card follows what the browser is actually doing (hand-off items 1c, 1d, 1e).

Before: the card came only from the plan tool. When a plan stopped early, the model carried on with the browser tools
directly and the card stayed frozen on the dead plan, with "pending" steps that would never run. These tests drive the
real tools with a fake browser and assert on the published checklist snapshots: what the widget would show.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from voicectl.agents.playbook import Plan, Step, StepFailure
from test_tool_error_handling import FakeBrowser, make_agent, tool


def cards(events):
    return [d["items"] for t, d in events if t == "checklist"]


def last_card(events):
    return cards(events)[-1]


@pytest.mark.asyncio
async def test_direct_steps_appear_on_the_card_and_update_live(tmp_path):
    agent, events = make_agent(tmp_path, FakeBrowser())
    agent.task = "pizza recipe"
    await tool(agent, "browser_goto")("https://www.simplyrecipes.com/recipes/homemade_pizza/")
    # Live: the step is shown in progress first, then marked done in place (not added twice).
    shown = cards(events)
    assert shown[0] == [{"text": "Go to simplyrecipes.com", "status": "in_progress"}]
    assert shown[-1] == [{"text": "Go to simplyrecipes.com", "status": "done"}]
    await tool(agent, "browser_scroll")("down")
    await tool(agent, "browser_read")()                       # housekeeping: not on the card
    assert last_card(events) == [{"text": "Go to simplyrecipes.com", "status": "done"},
                                 {"text": "Scroll down", "status": "done"}]
    summary = [d["summary"] for t, d in events if t == "checklist"][-1]
    assert summary == "Working on: pizza recipe"


@pytest.mark.asyncio
async def test_a_failed_step_shows_failed_on_the_card(tmp_path):
    agent, events = make_agent(tmp_path, FakeBrowser(raise_on={"click"}))
    agent._check_approval = _yes
    out = await tool(agent, "browser_click")(17, "Jump to recipe")
    assert out.startswith("Failed:")
    assert last_card(events) == [{"text": "Click Jump to recipe", "status": "failed"}]
    await tool(agent, "browser_click")(3, "Click on the JUMP TO RECIPE button")    # Qwen often starts with "Click"
    assert last_card(events)[-1]["text"] == "Click JUMP TO RECIPE button"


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
    card = last_card(events)
    assert card[-1] == {"text": "Go to bing.com", "status": "done"}
    assert all(i["status"] != "pending" for i in card)


@pytest.mark.asyncio
async def test_card_is_capped(tmp_path):
    agent, events = make_agent(tmp_path, FakeBrowser())
    for i in range(20):
        await tool(agent, "browser_scroll")("down" if i % 2 else "up")
    assert len(last_card(events)) == agent.MAX_CARD_ITEMS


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
async def test_a_short_follow_up_keeps_the_card_and_its_title(tmp_path):
    agent, events = make_agent(tmp_path, FakeBrowser())

    class Runner:
        def __init__(self, steps): self.steps = steps
        async def run_async(self, **kw):
            for name, arg in self.steps:
                await tool(agent, name)(arg)
            yield _event("ok")

    async def turn(text, steps):
        async def ensure(): return Runner(steps), "s1"
        agent._ensure_session = ensure
        async for _ in agent.stream_turn(text, publish_result=False):
            pass

    await turn("Can you get me pizza from google?", [("browser_goto", "https://www.google.com")])
    await turn("yes", [("browser_scroll", "down")])
    summaries = [d["summary"] for t, d in events if t == "checklist"]
    assert summaries[-1] == "Working on: Can you get me pizza from google?"
    assert [i["text"] for i in last_card(events)] == ["Go to google.com", "Scroll down"]
    await turn("Now find me a pasta recipe instead", [("browser_goto", "https://www.bing.com")])
    assert [i["text"] for i in last_card(events)] == ["Go to bing.com"]                    # a new request: fresh card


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
