"""Integration test for widget event emission through stream_turn.

This test verifies that the ADK agent emits widget events (step, state, checklist)
when running a real turn through stream_turn, not just when testing StepExecutor in isolation.
"""

import asyncio
import pytest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from voicectl.agents.google_adk_agent import PrometheusBrowserAgent
from voicectl.core.config import Config
from voicectl.core.events import EventBus
from voicectl.core.memory import Memory


class FakeBrowser:
    """Fake browser that returns predictable page text."""
    
    def __init__(self):
        self.last_url = ""
        self.last_title = ""
    
    async def goto(self, url: str) -> str:
        self.last_url = url
        return f"Navigated to {url}\n[1] link Learn more -> /learn\n[2] link Example -> /example"
    
    async def read(self) -> str:
        return "[1] link Learn more -> /learn\n[2] link Example -> /example"
    
    async def click(self, index: int) -> str:
        return f"Clicked {index}\nPage loaded successfully"
    
    async def type(self, index: int, text: str, submit: bool = False) -> str:
        return f"Typed {text} into {index}"
    
    async def scroll(self, direction: str, amount: float) -> str:
        return f"Scrolled {direction}"
    
    async def press(self, key: str) -> str:
        return f"Pressed {key}"
    
    async def back(self) -> str:
        return "Went back"
    
    async def forward(self) -> str:
        return "Went forward"
    
    async def screenshot(self) -> tuple[bytes, str] | None:
        return (b"fake_png", "fake_image.png")
    
    async def media(self, action: str) -> str:
        return f"Media {action}"
    
    def has_page(self) -> bool:
        return True
    
    async def close(self) -> None:
        pass


@pytest.fixture
def agent():
    """Create a test agent with fake browser."""
    config = Config(raw={
        'agent': {
            'backend': 'adk',
            'adk': {'model': 'Qwen4-35B-A3B'},
            'require_approval': True,
            'approval_timeout_s': 0.1,
        },
        'browser': {'backend': 'playwright', 'headless': True}
    })
    bus = EventBus()
    memory = Memory(Path('/tmp/test_integration_memory.db'))
    browser = FakeBrowser()
    
    # Patch litellm to avoid actual API calls
    with patch('litellm.model_list', []):
        agent = PrometheusBrowserAgent(config, bus, memory, browser=browser)
        yield agent


@pytest.mark.asyncio
async def test_stream_turn_emits_step_events(agent):
    """Test that stream_turn emits step events during a real turn."""
    events = []
    
    async def collect_events():
        async for event in agent.bus.subscribe():
            events.append(event)
    
    # Start collecting events
    task = asyncio.create_task(collect_events())
    await asyncio.sleep(0.05)  # Let collector start
    
    # Run a turn
    chunks = []
    async for chunk in agent.stream_turn("Go to example.com and click Learn more"):
        chunks.append(chunk)
    
    # Let events propagate
    await asyncio.sleep(0.1)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    
    # Check we got step events
    step_events = [e for e in events if e.type == "step"]
    assert len(step_events) >= 2, f"Expected at least 2 step events (goto + click), got {len(step_events)}"
    
    # Check we got state events
    state_events = [e for e in events if e.type == "state"]
    assert len(state_events) >= 1, f"Expected at least 1 state event, got {len(state_events)}"


@pytest.mark.asyncio
async def test_stream_turn_emits_checklist_events(agent):
    """Test that stream_turn emits checklist events."""
    events = []
    
    async def collect_events():
        async for event in agent.bus.subscribe():
            events.append(event)
    
    # Start collecting events
    task = asyncio.create_task(collect_events())
    await asyncio.sleep(0.05)  # Let collector start
    
    # Run a turn
    chunks = []
    async for chunk in agent.stream_turn("Go to example.com"):
        chunks.append(chunk)
    
    # Let events propagate
    await asyncio.sleep(0.1)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    
    # Check we got checklist events
    checklist_events = [e for e in events if e.type == "checklist"]
    assert len(checklist_events) >= 1, f"Expected at least 1 checklist event, got {len(checklist_events)}"


@pytest.mark.asyncio
async def test_stream_turn_emits_error_events_on_failure(agent):
    """Test that stream_turn emits error events when a step fails."""
    # Make the browser fail
    agent.browser.should_fail = True
    
    events = []
    
    async def collect_events():
        async for event in agent.bus.subscribe():
            events.append(event)
    
    # Start collecting events
    task = asyncio.create_task(collect_events())
    await asyncio.sleep(0.05)  # Let collector start
    
    # Run a turn that will fail
    chunks = []
    try:
        async for chunk in agent.stream_turn("Go to example.com"):
            chunks.append(chunk)
    except Exception:
        pass  # Expected to fail
    
    # Let events propagate
    await asyncio.sleep(0.1)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    
    # Check we got error events
    error_events = [e for e in events if e.type == "error"]
    assert len(error_events) >= 1, f"Expected at least 1 error event when browser fails, got {len(error_events)}"
    
    # Check we got idle state after error
    state_events = [e for e in events if e.type == "state"]
    states = [e.data.get('state') for e in state_events]
    assert 'idle' in states, f"Expected 'idle' state after error, got {states}"