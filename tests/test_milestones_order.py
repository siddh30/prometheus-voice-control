"""The checklist card must never show a later goal done while an earlier one is still spinning
(2026-12-21: "Search senior AI engineer roles" was ticked while "Read your LinkedIn profile" spun)."""

from __future__ import annotations

import asyncio
import json

import pytest

from voicectl.agents.milestones import Milestones
from test_tool_error_handling import FakeBrowser, make_agent, tool


def make(items, judge):
    """judge: tracker answers in call order — {"current": <goal the agent is on>, "done": [goals]}
    (the contract since 2026-12-23: a mid-run tick needs proof the agent moved on)."""
    cards = []

    async def ask(prompt, max_tokens):
        return json.dumps(judge.pop(0))

    m = Milestones(ask, lambda its, req: cards.append([dict(i) for i in its]))
    m.request = "find jobs"
    m.items = [{"text": t, "status": "pending"} for t in items]
    m._advance()
    return m, cards


def statuses(m):
    return [i["status"] for i in m.items]


@pytest.mark.asyncio
async def test_a_later_goal_done_marks_the_bypassed_earlier_goal_skipped():
    # the agent moved on to "Compile list" (current=3): "Search roles" is done, "Read profile" was bypassed
    m, cards = make(["Read profile", "Search roles", "Compile list"],
                    [{"current": 3, "done": [2]}])
    m.steps.append("done: goto linkedin.com/jobs/search")
    await m._track()
    assert statuses(m) == ["skipped", "done", "in_progress"]
    # never a card with step 1 spinning while step 2 is done
    for card in cards:
        s = [i["status"] for i in card]
        assert not (s[0] in ("pending", "in_progress") and s[1] == "done")


@pytest.mark.asyncio
async def test_an_in_order_run_is_unchanged():
    m, _ = make(["Open", "Search", "Report"],
                [{"current": 2, "done": [1]}, {"current": 3, "done": [1, 2]}])
    await m._track()
    assert statuses(m) == ["done", "in_progress", "pending"]
    await m._track()
    assert statuses(m) == ["done", "done", "in_progress"]


@pytest.mark.asyncio
async def test_a_skipped_goal_can_still_become_done_later():
    m, _ = make(["Read profile", "Search roles", "Report"],
                [{"current": 3, "done": [2]}, {"current": 3, "done": [1, 2]}])
    await m._track()
    assert statuses(m)[0] == "skipped"
    await m._track()
    assert statuses(m) == ["done", "done", "in_progress"]


# ------------------------------------------------- find points at the element so the model does not loop

PAGE = ("URL: https://www.linkedin.com/jobs/search/\nTITLE: Jobs\n\nTEXT (what is on screen now):\n"
        "Lead Agentic AI Research Engineer\n\nELEMENTS:\n"
        "[7] a Lead Agentic AI Research Engineer -> https://www.linkedin.com/jobs/view/123\n"
        "[8] button Save")


def test_find_hint_names_the_matching_clickable_element():
    from voicectl.agents.google_adk_agent import PrometheusBrowserAgent as A
    out = A._with_find_hint("lead agentic ai research engineer", PAGE)
    assert out.startswith("The text is in these clickable elements")
    assert "[7] a Lead Agentic AI Research Engineer -> https://www.linkedin.com/jobs/view/123" in out
    assert "[8] button Save" not in out.split("\n\nURL:")[0]


def test_find_hint_when_the_text_is_not_clickable():
    from voicectl.agents.google_adk_agent import PrometheusBrowserAgent as A
    out = A._with_find_hint("Staff Engineer", PAGE)
    assert "not in the clickable ELEMENTS list" in out and PAGE in out


def test_find_hint_leaves_a_page_without_elements_alone():
    from voicectl.agents.google_adk_agent import PrometheusBrowserAgent as A
    assert A._with_find_hint("x", "just text") == "just text"


# ------------------------------------------------- goals are outcome-sized, at most 4

@pytest.mark.asyncio
async def test_the_plan_is_capped_at_four_subtasks():
    cards = []

    async def ask(prompt, max_tokens):
        return json.dumps(["Read your profile", "Search roles", "Filter by pay", "Compile list", "Send it"])

    m = Milestones(ask, lambda its, req: cards.append(its))
    m.start("find jobs")
    await m._planning
    assert len(m.items) == 4


def test_the_planner_asks_for_outcomes_not_actions():
    from voicectl.agents.milestones import PLAN_PROMPT, TRACK_PROMPT, FINAL_TRACK_PROMPT
    assert "SUB-TASKS" in PLAN_PROMPT and "searching and filtering" in PLAN_PROMPT and "ONE sub-task" in PLAN_PROMPT
    assert "OUTCOME" in TRACK_PROMPT and "not the first related one" in TRACK_PROMPT
    # 2026-12-23: a mid-run tick needs proof the agent moved on — the tracker must report "current"
    assert '"current"' in TRACK_PROMPT and "moved on" in TRACK_PROMPT and "OFFICIALLY" in TRACK_PROMPT
    # 2026-12-23: the FINAL tick-off is a separate achievement judgment, not the strict mid-run one
    assert "finished working on" in FINAL_TRACK_PROMPT and "now playing" in FINAL_TRACK_PROMPT \
        and "could not" in FINAL_TRACK_PROMPT


@pytest.mark.asyncio
async def test_the_final_judgment_credits_a_reached_subtask():
    """2026-12-23: a completed "play the song" task struck through its last item because the
    final tick-off used the strict mid-run prompt and under-judged it. The final judgment credits
    a sub-task the steps + answer achieved (clicking a result to play it = "now playing")."""
    m, _ = make(["Find the song", "Play the song"], [{"done": [1, 2]}])
    m.steps.append("done: Type 'Chris Brown Obvious'")
    m.steps.append("done: Click Chris Brown - Obvious (Audio)")
    await m.finish("Now playing \"Obvious\" by Chris Brown.")
    assert statuses(m) == ["done", "done"], "a completed task must not strike through its last item"


@pytest.mark.asyncio
async def test_the_final_judgment_leaves_a_failed_subtask_skipped():
    """The achievement judgment must still strike through what genuinely was not achieved."""
    m, _ = make(["Open jobs", "Set location"], [{"done": [1]}])
    m.steps.append("done: goto linkedin.com/jobs")
    await m.finish("I found roles, but couldn't set the location.")
    assert statuses(m) == ["done", "skipped"]


# ------------------------------------------------- retry from the checkpoint instead of giving up

@pytest.mark.asyncio
async def test_a_finished_goal_records_the_page_it_was_reached_on_as_the_checkpoint():
    judged = [{"current": 2, "done": [1]}]

    async def ask(prompt, max_tokens):
        return json.dumps(judged.pop(0))

    m = Milestones(ask, lambda its, req: None, where=lambda: "https://www.linkedin.com/jobs/search/?keywords=ai")
    m.items = [{"text": "Find the roles", "status": "pending"}, {"text": "Shortlist them", "status": "pending"}]
    await m._track()
    assert m.checkpoint == {"goal": "Find the roles", "url": "https://www.linkedin.com/jobs/search/?keywords=ai"}


async def _stuck_runner_test(tmp_path, checkpoint, recover_on_run):
    from google.adk import Event
    from google.genai import types
    from test_finish_tool import _event, _patch_session, _collect

    browser = FakeBrowser(raise_on=("click",))
    agent, events = make_agent(tmp_path, browser)
    click, finish = tool(agent, "browser_click"), tool(agent, "finish")
    runs = []

    class Runner:
        async def run_async(self, **kwargs):
            runs.append(kwargs)
            if checkpoint:                                          # a goal finished earlier in this request
                agent.milestones.checkpoint = {"goal": "Find the roles", "url": "http://site.test/results"}
            if recover_on_run and len(runs) == recover_on_run:     # a different route works
                await finish(summary="Found 2 roles.", details_markdown="- [Role](https://x/job/1) ACME. Fits: X.")
                yield _event(None)
                return
            for i in range(3):                                      # three failed clicks in a row
                await click(index=i + 1, description=f"Open job {i}")
            yield Event(content=types.Content(role="model", parts=[types.Part(text="working")]))   # mid-turn, not final

    _patch_session(agent, Runner())
    finals, _ = await _collect(agent, "find me jobs and open the best ones please now")
    return agent, browser, events, runs, finals


@pytest.mark.asyncio
async def test_a_stuck_request_goes_back_to_the_checkpoint_and_tries_again(tmp_path):
    agent, browser, events, runs, finals = await _stuck_runner_test(tmp_path, checkpoint=True, recover_on_run=2)
    assert len(runs) == 2, "the request must continue after going back to the checkpoint"
    assert ("goto", "http://site.test/results") in browser.calls, "it must go back to the checkpoint page"
    assert "different way" in runs[1]["new_message"].parts[0].text
    assert finals and finals[-1] == "Found 2 roles." and "kept failing" not in finals[-1]
    assert any(t == "notice" and "another way" in d["text"] for t, d in events)


@pytest.mark.asyncio
async def test_without_a_checkpoint_it_still_stops_as_before(tmp_path):
    agent, browser, events, runs, finals = await _stuck_runner_test(tmp_path, checkpoint=False, recover_on_run=0)
    assert len(runs) == 1 and "kept failing" in finals[-1]


@pytest.mark.asyncio
async def test_recovery_is_limited(tmp_path):
    agent, browser, events, runs, finals = await _stuck_runner_test(tmp_path, checkpoint=True, recover_on_run=0)
    assert len(runs) == 1 + agent.MAX_RECOVERIES
    assert "kept failing" in finals[-1]
