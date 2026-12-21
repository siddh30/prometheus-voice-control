"""Regression tests for hand-off blocker 1: the plan fails at step 1 on every
request.

Root cause: `_generate_plan` lets Qwen write `expect` as a *description* of
the page, but `StepExecutor._verify` treats `expect` as a literal
case-insensitive substring of the page text — so a description can never
match and every step fails with "Expected '...' not found".

Fix: the planner prompt must demand a one-or-two-word literal (or ""), and
`_verify` must skip (and log) a sentence-like `expect` instead of hard-failing
on it. A short literal that is genuinely missing must STILL fail.

These tests assert on outcomes (hermes_coding_guidelines B2/B3): a descriptive
`expect` must not fail the run; a missing literal must still fail; a present
literal must pass; and the planner prompt must forbid descriptions.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from voicectl.agents.google_adk_agent import PrometheusBrowserAgent
from voicectl.agents.playbook import Plan, StepExecutor, StepFailure
from voicectl.core.config import Config
from voicectl.core.events import EventBus
from voicectl.core.memory import Memory


class PageBrowser:
    """Fake browser whose goto/read return a fixed page.

    Implements the full BrowserBackend protocol so it type-checks.
    """

    def __init__(self, page):
        self.page = page
        self.reads = 0
        self.last_url = ""
        self.last_title = ""

    async def goto(self, url):
        self.last_url = url
        return self.page

    async def read(self):
        self.reads += 1
        return self.page

    async def click(self, index):
        return self.page

    async def type(self, index, text, submit=False):
        return self.page

    async def scroll(self, direction, amount=1.0):
        return self.page

    async def press(self, key):
        return self.page

    async def back(self):
        return self.page

    async def forward(self):
        return self.page

    async def media(self, action):
        return f"Media {action}"

    def has_page(self):
        return True

    async def screenshot(self):
        return (b"x", "image/png")

    async def close(self):
        pass


def _plan_with_expect(expect):
    p = Plan(goal="g")
    p.add(action="goto", value="http://example.com", expect=expect)
    return p


# ------------------------------------------- blocker 1: descriptive expect

@pytest.mark.asyncio
async def test_descriptive_expect_does_not_fail_the_run():
    """The hand-off's exact failure: goto Google with expect
    'Google search page with search bar' (a description). It can never match
    page text literally, so it must NOT fail the step."""
    b = PageBrowser("Google\n[1] link Maps -> /maps\n")
    ex = StepExecutor(b)
    results = await ex.run(_plan_with_expect(
        "Google search page with a search bar"))  # 7-word description
    assert len(results) == 1
    assert results[0].ok, \
        f"a descriptive expect must not fail the step: {results[0].detail}"


@pytest.mark.asyncio
async def test_sentence_like_expect_is_skipped_not_failed():
    """A multi-sentence expect is a description too; it must be skipped (and
    logged), not treated as a literal that is 'missing'."""
    b = PageBrowser("Recipe\n[1] link Pizza -> /pizza\n")
    ex = StepExecutor(b)
    results = await ex.run(_plan_with_expect(
        "This page shows a recipe for pizza with all the ingredients listed"))
    assert results[0].ok, \
        f"a sentence-like expect must not fail the step: {results[0].detail}"


# --------------------------------- blocker 1: real literals still enforced

@pytest.mark.asyncio
async def test_missing_literal_expect_still_fails_the_step():
    """The fix must not weaken verification: a short literal that is genuinely
    absent must still fail the step."""
    b = PageBrowser("Something else entirely\n")
    ex = StepExecutor(b)
    with pytest.raises(StepFailure):
        await ex.run(_plan_with_expect("Zebra"))  # 1-word literal, absent


@pytest.mark.asyncio
async def test_present_literal_expect_passes():
    """A short literal that is present must pass (verification still works)."""
    b = PageBrowser("Welcome to Google\n")
    ex = StepExecutor(b)
    results = await ex.run(_plan_with_expect("Google"))  # 1-word literal
    assert results[0].ok


@pytest.mark.asyncio
async def test_empty_expect_skips_verification():
    """expect='' means 'nothing to verify' and must always pass."""
    b = PageBrowser("whatever\n")
    ex = StepExecutor(b)
    results = await ex.run(_plan_with_expect(""))
    assert results[0].ok


# --------------------------------------- blocker 1: planner prompt forbids

@pytest.mark.asyncio
async def test_generate_plan_prompt_demands_literal_expect(tmp_path):
    """The planner prompt must tell the model to use a one-or-two-word literal
    (or empty) for expect and never describe the page."""
    captured = {}

    async def fake_acompletion(**kwargs):
        captured["messages"] = kwargs.get("messages", [])
        msg = SimpleNamespace(content='{"goal": "g", "steps": []}')
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

    config = Config(raw={"agent": {"backend": "adk",
                                   "adk": {"model": "Qwen4-35B-A3B"},
                                   "risk": {"enabled": False}}})
    agent = PrometheusBrowserAgent(config, EventBus(),
                                   Memory(tmp_path / "m.db"), PageBrowser("x"))

    with patch("litellm.acompletion", fake_acompletion):
        await agent._generate_plan("test goal")

    prompt = captured["messages"][0]["content"].lower()
    assert "one or two word" in prompt or "1-2 word" in prompt, \
        f"prompt must demand a one/two-word literal, got:\n{prompt}"
    assert "never describe" in prompt or "do not describe" in prompt, \
        f"prompt must forbid page descriptions, got:\n{prompt}"