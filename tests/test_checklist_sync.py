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
    assert steps == ["Go to linkedin.com/jobs", "Go to linkedin.com/jobs", "Click Easy Apply filter", "Click Easy Apply filter"]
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
    """Answers the checklist's plan and track calls; records them. `tracks` are the
    track answers in call order — the tracker's contract since 2026-12-23:
    {"current": <goal the agent is on>, "done": [goals]} — a tick needs proof of moving on."""

    def __init__(self, goals, tracks=None):
        self.goals, self.tracks, self.calls = goals, list(tracks or []), []

    async def __call__(self, prompt, max_tokens):
        self.calls.append(prompt)
        if "Break this request" in prompt:
            return json.dumps(self.goals)
        return json.dumps(self.tracks.pop(0)) if self.tracks else json.dumps({"current": 0, "done": []})


async def settle():
    for _ in range(20):
        await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_goals_are_planned_in_the_background_and_ticked_off_as_actions_finish(tmp_path):
    agent, events = make_agent(tmp_path, FakeBrowser())
    agent._check_approval = _yes                                               # typing with submit asks for approval
    model = FakeModel(["Open LinkedIn jobs", "Search VP AI roles", "Summarise the best matches"],
                      [{"current": 1, "done": []},          # goto: still opening the jobs page -> no tick
                       {"current": 1, "done": []},          # scroll: still on the same goal -> no tick
                       {"current": 3, "done": [1, 2]},      # search done, agent moved on to summarising
                       {"current": 3, "done": [3]}])        # final answer delivers the summary
    agent.milestones.ask = model
    agent.milestones.start("Find VP AI roles on LinkedIn")
    await settle()
    assert last_card(events) == [{"text": "Open LinkedIn jobs", "status": "in_progress"},
                                 {"text": "Search VP AI roles", "status": "pending"},
                                 {"text": "Summarise the best matches", "status": "pending"}]
    await tool(agent, "browser_goto")("https://www.linkedin.com/jobs/")
    await settle()
    # 2026-12-23: the first related step must NOT tick the goal — the agent is still on it
    assert [i["status"] for i in last_card(events)] == ["in_progress", "pending", "pending"]
    await tool(agent, "browser_scroll")("down")                                # still goal 1: nothing changes
    await settle()
    assert [i["status"] for i in last_card(events)] == ["in_progress", "pending", "pending"]
    await tool(agent, "browser_type")(3, "VP AI", True)
    await settle()
    # the search is done and the agent moved on: both tick
    assert [i["status"] for i in last_card(events)] == ["done", "done", "in_progress"]
    await agent.milestones.finish("Here are 5 roles for you.")
    assert [i["status"] for i in last_card(events)] == ["done", "done", "done"]
    summary = [d["summary"] for t, d in events if t == "checklist"][-1]
    assert summary == "Working on: Find VP AI roles on LinkedIn"


@pytest.mark.asyncio
async def test_unfinished_goals_are_skipped_when_the_turn_ends(tmp_path):
    agent, events = make_agent(tmp_path, FakeBrowser())
    agent.milestones.ask = FakeModel(["Open LinkedIn jobs", "Set location to New York"],
                                     [{"current": 1, "done": []},      # goto: still on goal 1 -> no tick
                                      {"current": 2, "done": [1]}])     # final answer: jobs found, location not set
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
        return json.dumps({"current": 2, "done": [1]})

    agent.milestones.ask = slow
    agent.milestones.start("Find roles")
    await settle()
    for _ in range(5):                                                         # all return at once although tracking hangs
        await asyncio.wait_for(tool(agent, "browser_goto")("https://www.linkedin.com/jobs/"), 1)
    gate.set()
    await settle()
    assert [i["status"] for i in last_card(events)] == ["done", "in_progress"]


# ---- 2026-12-20 diagnosis: what broke complex requests ----

def test_step_labels_say_where_the_agent_went():
    from voicectl.agents.google_adk_agent import PrometheusBrowserAgent as A
    assert A._card_label("goto: https://www.linkedin.com/in/me/") == "Go to linkedin.com/in/me"
    assert A._card_label("goto: https://www.google.com/search?q=best+pizza") == "Search google.com for 'best pizza'"
    assert A._card_label("goto: https://example.com") == "Go to example.com"
    assert A._card_label("find: Ingredients") == "Find 'Ingredients' on the page"


def test_working_steps_carry_no_words_and_broken_calls_are_recovered():
    from google.genai import types
    from voicectl.agents.qwen_toolcalls import _recover, strip_markup
    # A reply that calls a tool loses its narration, so the sentence can't pile up in the history and be copied.
    r = SimpleNamespace(content=types.Content(role="model", parts=[
        types.Part(text="I'll open LinkedIn and find positions."),
        types.Part(function_call=types.FunctionCall(name="browser_goto", args={"url": "https://x.com"}))]))
    _recover(r)
    assert [p.function_call.name for p in r.content.parts] == ["browser_goto"]
    # The malformed call that ended the LinkedIn request (no opening <tool_call>, stray </parameter>).
    r = SimpleNamespace(content=types.Content(role="model", parts=[types.Part(
        text="I'll open LinkedIn.\n<function=browser_back>\n</parameter>\n</function>\n</tool_call>")]))
    _recover(r)
    assert [p.function_call.name for p in r.content.parts if p.function_call] == ["browser_back"]
    assert not any(p.text for p in r.content.parts)
    assert strip_markup("Done.</tool_call>") == "Done."


def test_the_agent_gets_the_checklist_plan_instead_of_the_claude_hint():
    from voicectl.agents.google_adk_agent import PrometheusBrowserAgent as A
    claude_hint = '<TaskComplexity level="multi">... call checklist_set ...</TaskComplexity>'
    out = A._qwen_hints(claude_hint, "multi", ["Read your LinkedIn profile", "Search matching jobs"])
    assert "checklist_set" not in out and "1. Read your LinkedIn profile" in out
    assert A._qwen_hints(claude_hint, "single", []) == ""


def test_page_text_follows_the_scroll_position():
    from voicectl.agents.browser import READ_JS, format_page
    assert "scrollTop" in READ_JS and "position" in READ_JS
    page = format_page('{"url": "u", "title": "t", "position": "40% down the page; scroll down for more", '
                       '"text": "Ingredients", "elements": []}')
    assert "POSITION: 40% down" in page


@pytest.mark.asyncio
async def test_an_action_answered_without_a_tool_is_nudged_once(tmp_path):
    agent, events = make_agent(tmp_path, FakeBrowser())
    sent = []

    class Runner:
        async def run_async(self, user_id, session_id, new_message):
            sent.append(new_message.parts[0].text)
            say = "I've opened your profile." if len(sent) == 1 else "Your profile is open."
            yield SimpleNamespace(content=SimpleNamespace(parts=[SimpleNamespace(
                text=say, function_call=None, thought=None)]), turn_complete=True)

    async def session():
        return Runner(), "s"
    agent._ensure_session = session
    out = [e async for e in agent.stream_turn("open my profile", complexity="single")]
    assert len(sent) == 2 and "not used any tool" in sent[1]
    assert out[-1].text == "Your profile is open."


@pytest.mark.asyncio
async def test_repeating_the_same_action_is_pointed_out(tmp_path):
    agent, _ = make_agent(tmp_path, FakeBrowser())
    first = await tool(agent, "browser_goto")("https://example.com")
    again = await tool(agent, "browser_goto")("https://example.com")
    assert not first.startswith("Note:") and again.startswith("Note: you already did exactly this")


def test_site_notes_are_given_where_they_apply_and_only_once(tmp_path):
    from voicectl.agents import site_skills
    skills = site_skills.load()
    assert {"linkedin", "gmail", "google", "youtube", "github"} <= {k.name for k in skills}
    assert [k.name for k in site_skills.for_request("check my inbox", skills)] == ["gmail"]
    assert site_skills.for_url("https://mail.google.com/mail/u/0/", skills).name == "gmail"
    assert site_skills.for_url("https://news.ycombinator.com/", skills) is None
    agent, _ = make_agent(tmp_path, FakeBrowser())
    assert "linkedin.com/jobs/search" in agent._skills_for_request("open LinkedIn jobs")
    assert agent._skills_for_request("open LinkedIn again") == ""                 # once per session


@pytest.mark.asyncio
async def test_scrolling_reaches_panels_inside_app_like_pages():
    from voicectl.agents.browser import scroll_js
    js = scroll_js("down", 1)
    assert "overflowY" in js and "scrollBy" in js
    assert scroll_js("sideways", 1) == "'BAD_DIRECTION'"


def test_a_request_has_a_step_budget(tmp_path):
    agent, _ = make_agent(tmp_path, FakeBrowser())
    t = SimpleNamespace(name="browser_click")
    limit = agent._max_steps()
    for _ in range(limit - 3):
        assert agent._budget_gate(t, {}, None) is None
    assert "3 browser steps left" in agent._budget_note(t, {}, None, {"result": "page"})["result"]
    for _ in range(3):
        assert agent._budget_gate(t, {}, None) is None
    over = agent._budget_gate(t, {}, None)
    assert over and "Do not call any more browser tools" in over["result"]
    assert agent._budget_gate(SimpleNamespace(name="remember"), {}, None) is None   # only browser steps count


def test_big_requests_get_a_bigger_budget_only_when_asked(tmp_path):
    from voicectl.agents.google_adk_agent import PrometheusBrowserAgent as A
    assert not A._is_big_request("get the relevant positions for my profile", "multi")
    assert A._is_big_request("do a deep dive on AI roles in New York", "multi")
    assert A._is_big_request("find 20 jobs for me", "multi")
    assert not A._is_big_request("top 3 stories on hacker news", "multi")
    assert A._is_big_request("anything", "extended")
    agent, _ = make_agent(tmp_path, FakeBrowser())
    agent._big_request = True
    assert agent._max_steps() == 40


@pytest.mark.asyncio
async def test_a_question_to_the_user_is_not_nudged_and_the_answer_continues_the_request(tmp_path):
    agent, events = make_agent(tmp_path, FakeBrowser())
    sent = []

    class Runner:
        async def run_async(self, user_id, session_id, new_message):
            sent.append(new_message.parts[0].text)
            say = "Which dates work for you?" if len(sent) == 1 else "Here are flights to Paris."
            yield SimpleNamespace(content=SimpleNamespace(parts=[SimpleNamespace(
                text=say, function_call=None, thought=None)]), turn_complete=True)

    async def session():
        return Runner(), "s"
    agent._ensure_session = session
    out = [e async for e in agent.stream_turn("plan a weekend trip to Paris for me", complexity="multi")]
    assert len(sent) == 1 and out[-1].text.endswith("?")          # asked, not nudged
    assert agent._asked_user
    started = []
    agent.milestones.start = lambda request: started.append(request)
    [e async for e in agent.stream_turn("the second weekend of March works best", complexity="multi")]
    assert agent._card_task == "plan a weekend trip to Paris for me"     # same request, same card
    assert started and "second weekend of March" in started[0] and "trip to Paris" in started[0]
    assert not agent._asked_user


@pytest.mark.asyncio
async def test_the_agent_can_save_what_the_user_tells_it(tmp_path):
    agent, _ = make_agent(tmp_path, FakeBrowser())
    adk_agent = await agent._create_agent()
    remember = next(t.func for t in adk_agent.tools if t.func.__name__ == "remember")
    assert await remember("Dream Companies", "OpenAI, Anthropic") == "Saved dream_companies."
    assert agent.memory.facts()["dream_companies"] == "OpenAI, Anthropic"
    from voicectl.core.maintenance import PROTECTED_FACTS
    assert {"dream_companies", "career_goals"} <= PROTECTED_FACTS


def test_job_requests_bring_the_jobs_notes():
    from voicectl.agents import site_skills
    names = [k.name for k in site_skills.for_request("find relevant positions on LinkedIn", site_skills.load())]
    assert "jobs" in names and "linkedin" in names


@pytest.mark.asyncio
async def test_a_job_search_asks_for_what_only_the_user_knows_first(tmp_path):
    agent, _ = make_agent(tmp_path, FakeBrowser())
    sent = []

    class Runner:
        async def run_async(self, user_id, session_id, new_message):
            sent.append(new_message.parts[0].text)
            yield SimpleNamespace(content=SimpleNamespace(parts=[SimpleNamespace(
                text="Here are roles at OpenAI.", function_call=None, thought=None)]), turn_complete=True)

    async def session():
        return Runner(), "s"
    agent._ensure_session = session
    out = [e async for e in agent.stream_turn("find relevant job positions on LinkedIn", complexity="multi")]
    assert not sent and "dream companies" in out[-1].text                # asked by the app, before any model call
    [e async for e in agent.stream_turn("OpenAI and Anthropic; go ahead", complexity="multi")]
    assert "find relevant job positions on LinkedIn" in sent[0] and "OpenAI and Anthropic" in sent[0]
    # asked once per session; and never when the facts are known
    agent._asked_skills.clear()
    agent.memory.remember("dream_companies", "OpenAI")
    agent.memory.remember("career_goals", "lead an AI team")
    agent.memory.remember("resume_summary", "VP Applied AI")
    assert agent._question_first("more jobs please").startswith("Same as before?")   # confirmed, not re-asked


@pytest.mark.asyncio
async def test_repeats_are_counted_across_the_request(tmp_path):
    agent, _ = make_agent(tmp_path, FakeBrowser())
    goto = tool(agent, "browser_goto")
    await goto("https://a.example"); await goto("https://b.example")
    again = await goto("https://a.example")
    assert "already did exactly this" in again


def test_saved_answers_are_confirmed_not_asked_again(tmp_path):
    agent, _ = make_agent(tmp_path, FakeBrowser())
    agent.memory.remember("dream_companies", "OpenAI, Anthropic")
    q = agent._question_first("find jobs for me")
    assert q.startswith("From before, I have dream companies: OpenAI, Anthropic")
    assert "career goals" in q and "resume" in q
    agent._asked_skills.clear()
    agent.memory.remember("career_goals", "lead an applied AI team")
    agent.memory.remember("resume_summary", "VP Applied AI")
    q = agent._question_first("find jobs for me")
    assert q.startswith("Same as before?") and "lead an applied AI team" in q and "your resume" in q
    assert agent._question_first("more jobs please") == ""                       # once per session


def test_question_in_the_last_sentences_is_the_users_turn():
    from voicectl.agents.google_adk_agent import asks_something
    assert asks_something('Before I search: any dream companies? If you like, add your resume. Or say "go ahead" and I\'ll use your profile.')
    assert asks_something("Want me to apply?")
    assert not asks_something("Here are 5 jobs. All linked below.")
    assert not asks_something("Is it good? Yes. Here are the jobs. All set. Enjoy.")


@pytest.mark.asyncio
async def test_a_crashed_turn_still_finalizes_the_checklist(tmp_path):
    """2026-12-23: a turn that crashed (a unicode encode error) left its checklist items stuck
    "pending" because milestones.finish only ran on the success path. The finally block must
    finalize the checklist even when the runner raises, so nothing is left hanging."""
    agent, events = make_agent(tmp_path, FakeBrowser())
    # complexity="" skips stream_turn's background planning, so set the checklist directly
    agent.milestones.request = "play the song Residuals"
    agent.milestones.items = [{"text": "Find the song", "status": "pending"},
                              {"text": "Play the song", "status": "pending"}]
    agent.milestones._advance()

    # the final-judgment tracker credits "Find the song" (a step reached it)
    async def fake_ask(prompt, max_tokens=90):
        return json.dumps({"done": [1]})
    agent.milestones.ask = fake_ask

    class CrashingRunner:
        async def run_async(self, **kw):
            raise RuntimeError("'utf-8' codec can't encode character '\ud83d' in position 25118")
            yield  # unreachable; makes run_async an async generator

    async def ensure():
        return CrashingRunner(), "s1"
    agent._ensure_session = ensure

    final = ""
    async for ev in agent.stream_turn("play the song Residuals", complexity="", publish_result=False):
        final = getattr(ev, "text", final)
    await asyncio.sleep(0.2)                       # let the fire-and-forget finish task run

    statuses = [i["status"] for i in agent.milestones.items]
    assert statuses == ["done", "skipped"], f"a crashed turn must still finalize the checklist: {statuses}"
    assert "utf-8" in final, f"the error must still reach the user: {final!r}"
