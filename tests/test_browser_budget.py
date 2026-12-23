"""The browser budget: steps AND wall-time per request, whichever runs out
first forces the answer.

Why these numbers (trace 658c873c…, 2026-12-23): a LinkedIn job-match run
was cut off mid-task at the old 15-step default and the note came back
incomplete. An efficient LinkedIn search needs ~20-25 steps (~2-3 min of
browser time). Small budget: 25 steps / 5 min. Big: 40 steps / 10 min.
The old failure mode (opening postings one by one until the 50-event cap,
~10 min of waiting) is now capped by the time budget.

The budget gate is a before_tool_callback on the ADK agent; these tests
drive it exactly as ADK does (B8: the fake does what the real thing does).
"""

from __future__ import annotations

import time as _time

import pytest

from test_tool_error_handling import FakeBrowser, make_agent
from voicectl.core.config import Config
from voicectl.core.events import EventBus
from voicectl.core.memory import Memory
from voicectl.agents.google_adk_agent import PrometheusBrowserAgent


class FakeTool:
    """Stands in for an ADK FunctionTool: the gate only reads .name."""

    def __init__(self, name: str):
        self.name = name


def _agent(tmp_path, **adk_extra):
    config = Config(raw={
        "agent": {"backend": "adk",
                  "adk": {"model": "Qwen4-35B-A3B", **adk_extra},
                  "require_approval": True},
        "browser": {"backend": "playwright", "headless": True},
    })
    return PrometheusBrowserAgent(config, EventBus(), Memory(tmp_path / "m.db"),
                                  FakeBrowser())


# ------------------------------------------------------- the numbers

def test_default_budgets(tmp_path):
    a = _agent(tmp_path)
    assert a._max_steps() == 25
    assert a._max_browser_seconds() == 300
    a._big_request = True
    assert a._max_steps() == 40
    assert a._max_browser_seconds() == 600


def test_config_overrides(tmp_path):
    a = _agent(tmp_path, max_steps=7, max_browser_seconds=42,
               max_steps_large=9, max_browser_seconds_large=99)
    assert a._max_steps() == 7
    assert a._max_browser_seconds() == 42
    a._big_request = True
    assert a._max_steps() == 9
    assert a._max_browser_seconds() == 99


# ------------------------------------------------------- what counts

def test_non_browser_tools_are_free(tmp_path):
    a = _agent(tmp_path)
    assert a._budget_gate(FakeTool("finish"), {}, None) is None
    assert a._budget_gate(FakeTool("remember"), {}, None) is None
    assert a._budget_gate(FakeTool("read_document"), {}, None) is None
    assert a._steps_used == 0
    assert a._browser_started_at is None


def test_first_browser_call_starts_the_clock(tmp_path):
    a = _agent(tmp_path)
    before = _time.monotonic()
    assert a._budget_gate(FakeTool("browser_goto"), {}, None) is None
    assert a._browser_started_at is not None
    assert a._browser_started_at >= before
    assert a._steps_used == 1


# ------------------------------------------------------- the gates

def test_step_budget_forces_answer_when_spent(tmp_path):
    a = _agent(tmp_path)
    a._steps_used = a._max_steps() - 1        # one call left
    assert a._budget_gate(FakeTool("browser_goto"), {}, None) is None
    blocked = a._budget_gate(FakeTool("browser_goto"), {}, None)
    assert blocked is not None
    assert "step limit" in blocked["result"]
    assert "final answer" in blocked["result"]
    assert "not done" in blocked["result"].lower()


def test_time_budget_forces_answer_when_spent(tmp_path):
    a = _agent(tmp_path)
    a._budget_gate(FakeTool("browser_goto"), {}, None)   # starts the clock
    a._browser_started_at = _time.monotonic() - a._max_browser_seconds() - 1
    blocked = a._budget_gate(FakeTool("browser_read"), {}, None)
    assert blocked is not None
    assert "browser time" in blocked["result"]
    assert "final answer" in blocked["result"]
    # the blocked call must not also burn a step
    assert a._steps_used == 1


# ------------------------------------------------------- the warnings

def test_note_announces_low_steps_and_low_time(tmp_path):
    a = _agent(tmp_path)
    a._budget_gate(FakeTool("browser_goto"), {}, None)
    a._steps_used = a._max_steps() - 2                    # 2 steps left
    # 269.5 s ago -> ~30.5 s left -> int() = 30 regardless of microsecond drift
    a._browser_started_at = _time.monotonic() - (a._max_browser_seconds() - 30.5)
    out = a._budget_note(FakeTool("browser_goto"), {}, None, {"result": "page text"})
    assert out is not None
    assert "2 browser steps left" in out["result"]
    assert "30s of browser time left" in out["result"]
    assert out["result"].startswith("page text")          # original result kept


def test_no_note_when_plenty_left(tmp_path):
    a = _agent(tmp_path)
    a._budget_gate(FakeTool("browser_goto"), {}, None)
    assert a._budget_note(FakeTool("browser_goto"), {}, None,
                          {"result": "x"}) is None
    # non-dict responses and non-browser tools never get a note
    assert a._budget_note(FakeTool("browser_goto"), {}, None, "string") is None
    assert a._budget_note(FakeTool("finish"), {}, None, {"result": "x"}) is None


# ------------------------------------------------------- big-request scope

def test_answer_to_a_big_request_keeps_the_big_budget(tmp_path):
    """A "yes" answer must not shrink "find me 20 jobs" back to the small
    budget (the 2026-12-23 LinkedIn run got the small budget because the
    budget was classified on "Yes, same as before." alone)."""
    a = _agent(tmp_path)
    a._card_task = "Find me 20 machine learning jobs"
    scope = a._budget_scope(answering=True, text="Yes, same as before.")
    assert scope == "Find me 20 machine learning jobs Yes, same as before."
    assert a._is_big_request(scope, "multi") is True
    # a plain small request stays small
    assert a._is_big_request(a._budget_scope(False, "Open LinkedIn"), "multi") is False
    # answering with no card task falls back to the answer text
    a._card_task = ""
    assert a._budget_scope(True, "scroll down") == "scroll down"
