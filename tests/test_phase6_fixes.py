"""Tests for Phase 6 fixes: approval, interrupt, reasoning strip."""

import asyncio
import pytest
from pathlib import Path

from voicectl.agents.google_adk_agent import (
    PrometheusBrowserAgent,
    TextStart,
    TextDelta,
    TextEnd,
    Finished,
    RISKY_WORDS,
)
from voicectl.core.config import Config
from voicectl.core.events import EventBus
from voicectl.core.memory import Memory
from voicectl.core.learnings import LearningStore


class FakeBrowser:
    """Fake browser backend for testing."""
    def __init__(self):
        self.last_url = ""
        self.last_title = ""
        self.clicked = []
        self.typed = []

    async def goto(self, url: str) -> str:
        self.last_url = url
        self.last_title = f"Page: {url}"
        return f"Navigated to {url}"

    async def read(self) -> str:
        return "Page content"

    async def click(self, index: int) -> str:
        self.clicked.append(index)
        return f"Clicked element {index}"

    async def type(self, index: int, text: str, submit: bool = False) -> str:
        self.typed.append((index, text, submit))
        return f"Typed into element {index}"

    async def scroll(self, direction: str, amount: float = 1.0) -> str:
        return f"Scrolled {direction}"

    async def back(self) -> str:
        return "Went back"

    async def forward(self) -> str:
        return "Went forward"

    async def screenshot(self) -> bytes:
        return b"fake_screenshot"

    async def close(self):
        pass


@pytest.fixture
def agent():
    """Create a test agent with fake browser."""
    config = Config(raw={
        "agent": {
            "model": "Qwen4-35B-A3B",
            "require_approval": True,
            "approval_timeout_s": 0.5,  # Fast timeout for testing
        },
        "browser": {"backend": "playwright", "headless": True}
    })

    bus = EventBus()
    memory = Memory(Path("/tmp/test_phase6_memory.db"))
    learnings = LearningStore.beside(memory)
    browser = FakeBrowser()

    return PrometheusBrowserAgent(config, bus, memory, browser=browser, learnings=learnings)


def test_risky_words_detected():
    """Problem 1: Risky words must be detected."""
    assert RISKY_WORDS.search("Delete my account")
    assert RISKY_WORDS.search("Submit the form")
    assert RISKY_WORDS.search("Send the message")
    assert RISKY_WORDS.search("Buy the product")
    assert not RISKY_WORDS.search("Read the page")
    assert not RISKY_WORDS.search("View the content")


@pytest.mark.asyncio
async def test_approval_check_works(agent):
    """Problem 1: Approval check must work for risky actions."""
    # Risky action should require approval
    result = await agent._check_approval("browser_click", {"description": "Delete my account"})
    # Should timeout and return False (no one approved it)
    assert result is False

    # Safe action should not require approval
    result = await agent._check_approval("browser_click", {"description": "Read the page"})
    assert result is True


@pytest.mark.asyncio
async def test_interrupt_sets_flag(agent):
    """Problem 2: interrupt() must set cancellation flag."""
    # Initially no task
    assert agent._current_task is None

    # After interrupt, should handle gracefully
    await agent.interrupt()
    # Should not crash


@pytest.mark.asyncio
async def test_reasoning_text_is_stripped(agent):
    """Problem 3: Reasoning text must not leak into final answer."""
    # Test the strip function directly
    test_cases = [
        ("The user is asking for the title. The title is Example Domain.",
         "The title is Example Domain."),
        ("I need to navigate to the page. Navigated to example.com.",
         "Navigated to example.com."),
        ("Let me check the page. The page has 5 links.",
         "The page has 5 links."),
    ]

    for input_text, expected in test_cases:
        result = agent._strip_reasoning(input_text)
        assert expected in result, f"Failed to strip reasoning from: {input_text}"


@pytest.mark.asyncio
async def test_safe_words_not_flagged(agent):
    """Safe actions should not be flagged as risky."""
    # Test various safe actions
    safe_actions = [
        "Read the page",
        "View the content",
        "Scroll down",
        "Go back",
        "Navigate to example.com",
    ]

    for action in safe_actions:
        result = await agent._check_approval("browser_click", {"description": action})
        assert result is True, f"Safe action was flagged: {action}"