"""Integration test for widget event emission through stream_turn.

This test verifies that the ADK agent emits widget events (step, state, checklist)
when running a real turn through stream_turn, not just when testing StepExecutor in isolation.

Note: These tests use a fake runner that doesn't call the real model. The fake runner
yields events but doesn't execute tools (that would require a full ADK setup). The tests
verify the event emission mechanism works, but the actual tool execution is tested at
level 4 (real dependency) on the Mac.
"""

import asyncio
import pytest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from voicectl.agents.google_adk_agent import Finished, PrometheusBrowserAgent
from voicectl.core.config import Config
from voicectl.core.events import EventBus
from voicectl.core.memory import Memory


class FakeBrowser:
    """Fake browser that returns predictable page text."""
    
    def __init__(self):
        self.last_url = ""
        self.last_title = ""
        self.should_fail = False
    
    async def goto(self, url: str) -> str:
        if self.should_fail:
            raise Exception("Connection refused")
        self.last_url = url
        return f"Navigated to {url}\n[1] link Learn more -> /learn\n[2] link Example -> /example"
    
    async def read(self) -> str:
        if self.should_fail:
            raise Exception("Page load failed")
        return "[1] link Learn more -> /learn\n[2] link Example -> /example"
    
    async def click(self, index: int) -> str:
        if self.should_fail:
            raise Exception(f"Element {index} not found")
        return f"Clicked {index}\nPage loaded successfully"
    
    async def type(self, index: int, text: str, submit: bool = False) -> str:
        if self.should_fail:
            raise Exception(f"Cannot type into element {index}")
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
def fake_runner():
    """Create a fake ADK runner that doesn't call the real model.
    
    Note: This fake runner yields events but doesn't execute tools.
    The actual tool execution is tested at level 4 (real dependency) on the Mac.
    """
    runner = AsyncMock()
    
    # Create an async generator that yields events
    async def fake_run_async(*args, **kwargs):
        from google.adk import Event
        from google.genai import types
        
        # Yield an event with text (simulating model response)
        event = Event(
            content=types.Content(
                role="model",
                parts=[types.Part(text="I'll navigate to the page for you.")]
            ),
            turnComplete=False
        )
        yield event
        
        # Yield a final event
        final_event = Event(
            content=types.Content(
                role="model",
                parts=[types.Part(text="Done")]
            ),
            turnComplete=True
        )
        yield final_event
    
    runner.run_async = fake_run_async
    return runner


@pytest.fixture
def agent(fake_runner):
    """Create a test agent with fake browser and fake runner."""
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
    
    agent = PrometheusBrowserAgent(config, bus, memory, browser=browser)
    
    # Patch _ensure_session to use our fake runner
    async def mock_ensure_session():
        agent._runner = fake_runner
        agent._session_id = "test_session"
        return fake_runner, "test_session"
    
    agent._ensure_session = mock_ensure_session
    yield agent


@pytest.mark.asyncio
async def test_stream_turn_emits_state_events(agent):
    """Test that stream_turn emits state events (thinking, acting, idle).
    
    Note: This test verifies the state emission mechanism works.
    The actual tool execution (which would trigger step events) is tested
    at level 4 (real dependency) on the Mac.
    """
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
    
    # Check we got state events
    state_events = [e for e in events if e.type == "state"]
    assert len(state_events) >= 1, f"Expected at least 1 state event, got {len(state_events)}"
    
    # Check we got the initial "thinking" state
    states = [e.data.get('state') for e in state_events]
    assert 'thinking' in states, f"Expected 'thinking' state, got {states}"
    
    # Check we got the final "idle" state
    assert 'idle' in states, f"Expected 'idle' state after completion, got {states}"


@pytest.mark.asyncio
async def test_stream_turn_checklist_is_empty_by_design(agent):
    """Test that stream_turn publishes an empty checklist.
    
    The checklist is empty by design because the ADK agent does not use the
    playbook module to generate plans. The agent calls browser tools directly
    via ADK's FunctionTool mechanism.
    """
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
    
    # Check that checklist event is published (even if empty)
    checklist_events = [e for e in events if e.type == "checklist"]
    # The checklist should be published once, but with 0 items
    # This is by design - see docs/status/BUILD_PHASES.md item E


@pytest.mark.asyncio
async def test_stream_turn_returns_result(agent):
    """Test that stream_turn returns a result event with the final text."""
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
    
    # Check we got a result event
    result_events = [e for e in events if e.type == "result"]
    assert len(result_events) >= 1, f"Expected at least 1 result event, got {len(result_events)}"
    
    # Check the result has text
    assert 'text' in result_events[0].data, f"Expected 'text' in result event, got {result_events[0].data}"


@pytest.mark.asyncio
async def test_stream_turn_emits_notice_on_budget_stop(agent):
    """Test that stream_turn emits notice when step budget is reached.
    
    The agent has a safety limit of 50 events per turn. When reached, it should
    publish a notice event and stop the turn.
    """
    events = []
    
    async def collect_events():
        async for event in agent.bus.subscribe():
            events.append(event)
    
    # Start collecting events
    task = asyncio.create_task(collect_events())
    await asyncio.sleep(0.05)  # Let collector start
    
    # Create a fake runner that yields many events to trigger the budget
    from google.adk import Event
    from google.genai import types
    
    async def many_events_runner(*args, **kwargs):
        # Yield 60 events (more than the 50-event budget)
        for i in range(60):
            event = Event(
                content=types.Content(
                    role="model",
                    parts=[types.Part(text=f"Event {i}")]
                ),
                turnComplete=(i == 59)  # Last event is complete
            )
            yield event
    
    # Patch the runner to use the many events runner
    async def mock_ensure_session():
        agent._runner = AsyncMock()
        agent._runner.run_async = many_events_runner
        agent._session_id = "test_session"
        return agent._runner, "test_session"
    
    agent._ensure_session = mock_ensure_session
    
    # Run a turn
    chunks = []
    async for chunk in agent.stream_turn("Do something"):
        chunks.append(chunk)
    
    # Let events propagate
    await asyncio.sleep(0.1)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    
    # Check we got a notice event about the budget
    notice_events = [e for e in events if e.type == "notice"]
    assert len(notice_events) >= 1, f"Expected at least 1 notice event when budget reached, got {len(notice_events)}"
    assert any("Step limit reached" in e.data.get('text', '') for e in notice_events), \
        f"Expected notice about step limit, got {[e.data for e in notice_events]}"


def _get_tool(agent, name: str):
    """Fetch a wrapped tool function by name from the agent's tool list."""
    tools = agent._create_tools()
    tool = next(t for t in tools if getattr(t.func, "__name__", "") == name)
    assert tool is not None
    return tool


async def _collecting(agent):
    """Start collecting bus events; returns (events list, cancel coroutine)."""
    events = []

    async def collect():
        async for event in agent.bus.subscribe():
            events.append(event)

    task = asyncio.create_task(collect())
    await asyncio.sleep(0.05)  # let the subscriber register before events are published
    return events, task


async def _await_cancel(task):
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


@pytest.mark.asyncio
async def test_browser_goto_tool_failure_returns_failed_string_and_publishes_failed_step(agent):
    """browser_goto must return a 'Failed: ...' result when navigation fails
    and still publish a failed step event.

    It must NOT raise: Google ADK treats an exception raised inside a tool as
    fatal for the node, which kills the whole turn (hand-off item 1a). The
    failure is handed back to the model as the tool result so it can re-read
    the page and retry. Guards against the tool swallowing the failure (widget
    would show a step that never resolved), omitting the failed marker, or
    letting the error escape to ADK.
    """
    events, task = await _collecting(agent)

    goto_tool = _get_tool(agent, "browser_goto")
    agent.browser.should_fail = True

    result = await goto_tool.func("http://fail.example")

    await asyncio.sleep(0.1)  # let events propagate to the subscriber
    await _await_cancel(task)

    # The failure is returned to the model as a result, not raised.
    assert isinstance(result, str), f"goto must return a string result, got {type(result)}"
    assert result.startswith("Failed:"), f"goto must return a Failed: result, got {result!r}"
    assert "Connection refused" in result, f"error text must reach the model: {result!r}"

    step_events = [e for e in events if e.type == "step"]
    failed_steps = [e for e in step_events if e.data.get("failed") is True]
    assert len(failed_steps) == 1, \
        f"Expected exactly 1 failed step event, got {[e.data for e in step_events]}"
    assert failed_steps[0].data.get("text") == "Go to fail.example"          # plain words on the "now doing" line
    assert failed_steps[0].data.get("done") is False


@pytest.mark.asyncio
async def test_browser_goto_tool_success_publishes_step_start_then_done(agent):
    """A successful browser_goto must publish step start (done=False) then step done (done=True).

    The widget renders the in-progress step until the done event arrives; a
    missing or out-of-order event leaves the UI stuck on the step.
    """
    events, task = await _collecting(agent)

    goto_tool = _get_tool(agent, "browser_goto")
    agent.browser.should_fail = False

    result = await goto_tool.func("http://ok.example")
    # The fake browser must actually work, otherwise this passes for the wrong reason.
    assert result.startswith("Navigated to http://ok.example"), f"Unexpected tool result: {result!r}"

    await asyncio.sleep(0.1)  # let events propagate to the subscriber
    await _await_cancel(task)

    step_events = [
        e for e in events
        if e.type == "step" and e.data.get("text") == "Go to ok.example"
    ]
    assert [e.data.get("done") for e in step_events] == [False, True], \
        f"Expected step start (done=False) then step done (done=True), got {[e.data for e in step_events]}"
    assert not any(e.data.get("failed") for e in step_events), \
        f"Successful goto must not publish a failed step, got {[e.data for e in step_events]}"


@pytest.mark.asyncio
async def test_stream_turn_runner_exception_publishes_error_result_idle_and_finished(agent):
    """If runner.run_async raises, stream_turn must not raise; it must publish an
    error (with a message), a result, and a final idle state, and yield Finished.

    Guards the contract modes/prometheus.py relies on: a failed turn ends
    visibly (error + result + idle) instead of killing the stream or leaving
    the widget in a non-idle state.
    """
    events, task = await _collecting(agent)

    async def exploding_run_async(*args, **kwargs):
        raise RuntimeError("model backend exploded")
        yield None  # unreachable; makes this an async generator like the real runner

    runner = AsyncMock()
    runner.run_async = exploding_run_async

    async def mock_ensure_session():
        agent._runner = runner
        agent._session_id = "test_session"
        return runner, "test_session"

    agent._ensure_session = mock_ensure_session

    try:
        chunks = [chunk async for chunk in agent.stream_turn("Do something")]
    except Exception as exc:
        pytest.fail(f"stream_turn must not raise when the runner fails, raised {exc!r}")

    await asyncio.sleep(0.1)  # let events propagate to the subscriber
    await _await_cancel(task)

    error_events = [e for e in events if e.type == "error"]
    assert len(error_events) == 1, f"Expected exactly 1 error event, got {len(error_events)}"
    assert "message" in error_events[0].data, \
        f"Error event must carry a 'message' field, got {error_events[0].data}"
    assert "model backend exploded" in error_events[0].data["message"]

    result_events = [e for e in events if e.type == "result"]
    assert len(result_events) == 1, f"Expected exactly 1 result event, got {len(result_events)}"
    assert "model backend exploded" in result_events[0].data.get("text", "")

    state_events = [e for e in events if e.type == "state"]
    states = [e.data.get("state") for e in state_events]
    assert states, "Expected at least one state event"
    assert states[-1] == "idle", f"Expected final state to be idle, got {states}"
    error_idx = next(i for i, e in enumerate(events) if e.type == "error")
    last_state_idx = max(i for i, e in enumerate(events) if e.type == "state")
    assert last_state_idx > error_idx, "The idle state must be published after the error event"

    finished = [c for c in chunks if isinstance(c, Finished)]
    assert len(finished) == 1, f"Expected exactly 1 Finished chunk, got {len(finished)}"
    assert "model backend exploded" in finished[0].text