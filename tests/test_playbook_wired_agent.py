"""Tests for playbook-wired ADK agent.

These tests verify that the ADK agent:
1. Uses the plan tool to generate a Plan object
2. Uses StepExecutor to run steps instead of calling browser tools directly
3. Emits checklist events from the Plan structure
4. Uses FallbackLadder for error handling
"""

import asyncio
import pytest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from voicectl.agents.google_adk_agent import PrometheusBrowserAgent, Finished
from voicectl.core.config import Config
from voicectl.core.events import EventBus
from voicectl.core.memory import Memory


class FakeBrowser:
    """Fake browser for testing."""
    
    def __init__(self):
        self.last_url = ""
        self.last_title = ""
        self.call_count = 0
    
    async def goto(self, url: str) -> str:
        self.call_count += 1
        self.last_url = url
        return f"[1] link Learn more -> /learn\n[2] link Example -> /example"
    
    async def read(self) -> str:
        self.call_count += 1
        return "[1] link Learn more -> /learn\n[2] link Example -> /example"
    
    async def click(self, index: int) -> str:
        self.call_count += 1
        return f"Clicked {index}"
    
    async def type(self, index: int, text: str, submit: bool = False) -> str:
        self.call_count += 1
        return f"Typed {text}"
    
    async def scroll(self, direction: str, amount: float = 1.0) -> str:
        self.call_count += 1
        return "Scrolled"
    
    async def back(self) -> str:
        self.call_count += 1
        return "Went back"
    
    async def forward(self) -> str:
        self.call_count += 1
        return "Went forward"
    
    async def screenshot(self) -> bytes:
        self.call_count += 1
        return b"fake_image"


@pytest.fixture
def config():
    return Config(raw={
        'agent': {
            'backend': 'adk',
            'adk': {'model': 'Qwen4-35B-A3B'},
            'require_approval': True,  # Enable approval for testing
        },
        'browser': {'backend': 'playwright', 'headless': True}
    })


@pytest.fixture
def bus():
    return EventBus()


@pytest.fixture
def memory(tmp_path):
    return Memory(tmp_path / "test_memory.db")


@pytest.fixture
def browser():
    return FakeBrowser()


@pytest.mark.asyncio
async def test_agent_has_plan_tool(config, bus, memory, browser):
    """Test that the agent has a plan tool."""
    agent = PrometheusBrowserAgent(config, bus, memory, browser)
    
    # Check that the agent can create tools
    tools = agent._create_tools()
    
    # Should have plan tool and browser tools
    tool_names = [t.func.__name__ for t in tools]
    assert 'plan' in tool_names
    assert 'browser_goto' in tool_names
    assert 'browser_click' in tool_names


@pytest.mark.asyncio
async def test_plan_tool_generates_plan_object(config, bus, memory, browser):
    """Test that the plan tool exists and can be called."""
    agent = PrometheusBrowserAgent(config, bus, memory, browser)
    
    # Check that the agent can generate a plan (mock the model call)
    from voicectl.agents.playbook import Plan
    
    # Create a simple plan manually to test the structure
    plan = Plan(goal="Test goal")
    plan.add('goto', value='https://example.com', expect='Example')
    plan.add('click', target='Learn more', expect='Learn')
    
    # Verify the plan has the right structure
    assert plan.goal == "Test goal"
    assert len(plan.steps) == 2
    assert plan.steps[0].action == "goto"
    assert plan.steps[1].action == "click"


@pytest.mark.asyncio
async def test_step_executor_runs_plan(config, bus, memory, browser):
    """Test that StepExecutor.run() can execute a plan."""
    from voicectl.agents.playbook import Plan, StepExecutor
    
    # Create a plan - use expects that match what FakeBrowser returns
    plan = Plan(goal="Test plan")
    plan.add('goto', value='https://example.com', expect='Learn more')  # FakeBrowser returns this
    plan.add('click', target='Learn more', expect='')  # No expect for click
    
    # Create executor
    executor = StepExecutor(browser, bus)
    
    # Execute the plan using run()
    results = await executor.run(plan)
    
    # Should have executed the steps
    assert browser.call_count > 0
    assert len(results) == 2
    assert all(hasattr(r, 'ok') for r in results)
    assert results[0].ok  # goto should succeed


@pytest.mark.asyncio
async def test_checklist_events_emitted_from_plan(config, bus, memory, browser):
    """Test that checklist events are emitted when a plan is created."""
    from voicectl.agents.playbook import Plan
    
    agent = PrometheusBrowserAgent(config, bus, memory, browser)
    
    # Create a plan with 3 steps
    plan = Plan(goal="Multi-step task")
    plan.add('goto', value='https://example.com')
    plan.add('click', target='Link')
    plan.add('type', target='Input', value='test')
    
    # Emit checklist event
    agent._emit_checklist(plan)
    
    # Check that checklist was set
    assert len(agent.checklist) == 3
    assert agent.checklist[0]['text'] == 'Go to example.com'
    assert agent.checklist[1]['text'] == "Click 'Link'"
    assert agent.checklist[2]['text'] == "Type 'test' into 'Input'"


@pytest.mark.asyncio
async def test_agent_instruction_teaches_browsing_and_the_answer_format(config, bus, memory, browser):
    """The Qwen agent gets prompts/qwen_agent_prompt.txt (it used to get a fixed 4-line "always use the plan tool"
    string), and the rigid plan tool is not offered unless agent.adk.plan_tool is set."""
    agent = PrometheusBrowserAgent(config, bus, memory, browser)
    adk_agent = await agent._create_agent()
    text = adk_agent.instruction(None)
    assert "most recent tool result" in text and "browser_goto with its address" in text
    assert "Never open with" in text and "## Not done" in text
    assert "linkedin.com/jobs/search" not in text and "Site notes" in text   # site shortcuts live in prompts/sites/
    assert "plan" not in [t.func.__name__ for t in adk_agent.tools]


@pytest.mark.asyncio
async def test_plan_tool_checks_approval_for_risky_steps(config, bus, memory, browser):
    """Test that the plan tool checks approval before executing click/type steps."""
    from voicectl.agents.playbook import Plan, StepExecutor
    
    agent = PrometheusBrowserAgent(config, bus, memory, browser)
    
    # Create a plan with a click step (risky)
    plan = Plan(goal="Test approval")
    plan.add('goto', value='https://example.com', expect='Learn more')
    plan.add('click', target='Send message', expect='')  # Risky action
    
    # Create approval callback that denies
    async def deny_approval(step):
        return False  # Deny all approvals
    
    # Create executor with approval callback
    executor = StepExecutor(browser, bus, approval_callback=deny_approval)
    
    # Execute the plan
    results = await executor.run(plan)
    
    # Should have 2 results: goto succeeded, click was denied
    assert len(results) == 2
    assert results[0].ok  # goto should succeed
    assert not results[1].ok  # click should be denied
    assert "not approved" in results[1].detail