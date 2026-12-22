"""The checklist card must never show a later goal done while an earlier one is still spinning
(2026-12-21: "Search senior AI engineer roles" was ticked while "Read your LinkedIn profile" spun)."""

from __future__ import annotations

import asyncio
import json

import pytest

from voicectl.agents.milestones import Milestones
from test_tool_error_handling import FakeBrowser, make_agent, tool


def make(items, judge):
    cards = []

    async def ask(prompt, max_tokens):
        return json.dumps({"done": judge.pop(0)})

    m = Milestones(ask, lambda its, req: cards.append([dict(i) for i in its]))
    m.request = "find jobs"
    m.items = [{"text": t, "status": "pending"} for t in items]
    m._advance()
    return m, cards


def statuses(m):
    return [i["status"] for i in m.items]


@pytest.mark.asyncio
async def test_a_later_goal_done_marks_the_bypassed_earlier_goal_skipped():
    m, cards = make(["Read profile", "Search roles", "Compile list"], [[2]])
    m.steps.append("done: goto linkedin.com/jobs/search")
    await m._track()
    assert statuses(m) == ["skipped", "done", "in_progress"]
    # never a card with step 1 spinning while step 2 is done
    for card in cards:
        s = [i["status"] for i in card]
        assert not (s[0] in ("pending", "in_progress") and s[1] == "done")


@pytest.mark.asyncio
async def test_an_in_order_run_is_unchanged():
    m, _ = make(["Open", "Search", "Report"], [[1], [1, 2]])
    await m._track()
    assert statuses(m) == ["done", "in_progress", "pending"]
    await m._track()
    assert statuses(m) == ["done", "done", "in_progress"]


@pytest.mark.asyncio
async def test_a_skipped_goal_can_still_become_done_later():
    m, _ = make(["Read profile", "Search roles", "Report"], [[2], [1, 2]])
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
