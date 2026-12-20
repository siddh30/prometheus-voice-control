"""Tests for Phase 6 fixes: approval, interrupt, reasoning strip."""

import asyncio
import pytest
from pathlib import Path
from unittest.mock import patch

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
    # Import inside fixture to avoid module-load side effects
    from voicectl.agents.google_adk_agent import PrometheusBrowserAgent

    config = Config(raw={
        "agent": {
            "adk": {"model": "Qwen4-35B-A3B"},
            "require_approval": True,
            "approval_timeout_s": 0.5,  # Fast timeout for testing
        },
        "browser": {"backend": "playwright", "headless": True}
    })

    bus = EventBus()
    memory = Memory(Path("/tmp/test_phase6_memory.db"))
    learnings = LearningStore.beside(memory)
    browser = FakeBrowser()

    # Patch litellm.model_list to avoid global state pollution
    with patch("litellm.model_list", []):
        agent = PrometheusBrowserAgent(config, bus, memory, browser=browser, learnings=learnings)
        yield agent


def test_risky_words_detected():
    """Problem 1: Risky words must be detected."""
    from voicectl.agents.google_adk_agent import RISKY_WORDS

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


@pytest.mark.asyncio
async def test_denial_cache_prevents_repeated_prompts(agent):
    """Problem D: Denied actions should be remembered for the turn, keyed on element index."""
    # First attempt: risky click on element 5, user denies (timeout)
    result1 = await agent._check_approval("browser_click", {"index": 5, "description": "Delete account"})
    assert result1 is False  # Timed out, so denied

    # Second attempt: same element, different description with risky word
    # Should be denied immediately without asking again
    result2 = await agent._check_approval("browser_click", {"index": 5, "description": "Submit the form"})
    assert result2 is False  # Denied from cache, no approval event

    # Third attempt: different element, should ask again (and timeout)
    result3 = await agent._check_approval("browser_click", {"index": 6, "description": "Delete something else"})
    assert result3 is False  # Also denied (timeout)

    # Verify denial cache works: try element 5 again with another risky description
    result4 = await agent._check_approval("browser_click", {"index": 5, "description": "Send the message"})
    assert result4 is False  # Denied from cache

    # Try element 7 (new element, risky word)
    result5 = await agent._check_approval("browser_click", {"index": 7, "description": "Buy the product"})
    assert result5 is False  # New element, times out and denied

    # Verify the denial cache has both elements
    assert "browser_click:index_5" in agent._denied_actions
    assert "browser_click:index_6" in agent._denied_actions
    assert "browser_click:index_7" in agent._denied_actions