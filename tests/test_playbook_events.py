"""Tests for widget event emission from playbook steps."""

import asyncio
import pytest
from pathlib import Path
from voicectl.agents.playbook import Plan, StepExecutor, StepFailure
from voicectl.agents.browser import BrowserBackend
from voicectl.core.events import EventBus


class FakeBrowser(BrowserBackend):
    """Fake browser that returns predictable page text."""
    
    def __init__(self):
        self.page_text = "[1] link Submit -> /submit\n[2] link Cancel -> /cancel"
        self.last_url = ""
        self.last_title = ""
    
    async def goto(self, url: str) -> str:
        self.last_url = url
        return f"Navigated to {url}\n{self.page_text}"
    
    async def read(self) -> str:
        return self.page_text
    
    async def click(self, index: int) -> str:
        return f"Clicked {index}\nDone"
    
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


@pytest.mark.asyncio
async def test_step_events_emitted():
    """Test that step events are emitted as steps run."""
    bus = EventBus()
    events = []
    
    async def collect_events():
        async for event in bus.subscribe():
            events.append(event)
    
    browser = FakeBrowser()
    executor = StepExecutor(browser, bus=bus)
    
    plan = Plan(goal="Test plan")
    plan.add("goto", value="https://example.com")
    plan.add("click", target="Submit")
    
    # Collect events in background
    task = asyncio.create_task(collect_events())
    await asyncio.sleep(0.05)  # Let collector start
    
    # Run plan
    results = await executor.run(plan)
    
    # Let events propagate
    await asyncio.sleep(0.1)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    
    # Check we got step events
    step_events = [e for e in events if e.type == "step"]
    assert len(step_events) >= 4, f"Expected at least 4 step events, got {len(step_events)}"
    
    # Check checklist events
    checklist_events = [e for e in events if e.type == "checklist"]
    assert len(checklist_events) == 2, f"Expected 2 checklist events (start and end), got {len(checklist_events)}"


@pytest.mark.asyncio
async def test_error_events_emitted_on_failure():
    """Test that error events are emitted when a step fails."""
    bus = EventBus()
    events = []
    
    async def collect_events():
        async for event in bus.subscribe():
            events.append(event)
    
    browser = FakeBrowser()
    executor = StepExecutor(browser, bus=bus)
    
    plan = Plan(goal="Test plan")
    plan.add("click", target="Nonexistent")  # This will fail
    
    # Collect events in background
    task = asyncio.create_task(collect_events())
    await asyncio.sleep(0.05)  # Let collector start
    
    # Run plan (should raise StepFailure)
    with pytest.raises(StepFailure):
        await executor.run(plan)
    
    # Let events propagate
    await asyncio.sleep(0.1)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    
    # Check we got error event
    error_events = [e for e in events if e.type == "error"]
    assert len(error_events) == 1, f"Expected 1 error event, got {len(error_events)}"
    assert "Nonexistent" in error_events[0].data.get("message", "")


@pytest.mark.asyncio
async def test_checklist_summary_correct():
    """Test that checklist summary is correct."""
    bus = EventBus()
    events = []
    
    async def collect_events():
        async for event in bus.subscribe():
            events.append(event)
    
    browser = FakeBrowser()
    executor = StepExecutor(browser, bus=bus)
    
    plan = Plan(goal="Test plan")
    plan.add("goto", value="https://example.com")
    plan.add("click", target="Submit")
    plan.add("click", target="Cancel")
    
    # Collect events in background
    task = asyncio.create_task(collect_events())
    await asyncio.sleep(0.05)  # Let collector start
    
    # Run plan
    results = await executor.run(plan)
    
    # Let events propagate
    await asyncio.sleep(0.1)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    
    # Get the final checklist event
    checklist_events = [e for e in events if e.type == "checklist"]
    assert len(checklist_events) == 2
    
    final_checklist = checklist_events[-1]
    assert "3 of 3 steps completed" in final_checklist.data.get("summary", "")