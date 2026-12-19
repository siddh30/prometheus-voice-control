"""Google ADK-based browser agent implementation.

This module implements the browser agent using Google ADK + LiteLLM + vLLM + Qwen4-35B-A3B.
It integrates with the existing AgentRunner but uses the local Qwen model via LiteLLM
instead of Claude.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import litellm
from google.adk import Agent
from google.adk.tools import FunctionTool

from voicectl.core.config import Config
from voicectl.core.learnings import LearningStore
from voicectl.agents.browser import default_browser

log = logging.getLogger("voicectl.agents.google_adk")


class PrometheusBrowserAgent:
    """Browser agent using Google ADK and native browser backends.

    This agent uses the local Qwen model via LiteLLM and integrates with
    the project's browser backends (DevTools, Chrome, or Playwright)
    for browser automation, avoiding the overhead and debugging issues
    of the MCP approach.
    """

    def __init__(self, config: Config, learnings: LearningStore | None = None):
        """Initialize the browser agent.

        Args:
            config: Configuration object
            learnings: Learning store for tracking successful routes
        """
        self.config = config
        self.learnings = learnings or LearningStore.beside(None)

        # Set up LiteLLM configuration
        self._setup_litellm()

        # Initialize the ADK agent
        self.agent = None
        self._browser = None

    def _setup_litellm(self) -> None:
        """Configure LiteLLM to use the local vLLM endpoint."""
        model_name = self.config.get("agent.model", "Qwen4-35B-A3B")

        # Configure LiteLLM
        litellm.model_list = [
            {
                "model_name": model_name,
                "litellm_params": {
                    "model": f"openai/{model_name}",
                    "api_base": "http://localhost:8000/v1",
                    "api_key": "not-needed",
                    "temperature": 0,
                    "max_tokens": 4096,
                },
            }
        ]

        log.info("LiteLLM configured for model: %s", model_name)

    def _get_browser_backend(self):
        """Get the native browser backend.

        Defaults to the separate Playwright Chromium profile, which never shows Chrome's
        "Allow remote debugging?" dialog. Set browser.backend (auto | devtools | chrome) in the
        config to drive the user's real Chrome instead.
        """
        raw = dict(self.config.raw)
        browser_cfg = dict(raw.get("browser") or {})
        browser_cfg.setdefault("backend", "playwright")
        raw["browser"] = browser_cfg
        return default_browser(Config(raw=raw))

    async def _create_agent(self) -> Agent:
        """Create the ADK agent with browser tools."""
        # Initialize browser backend
        self._browser = self._get_browser_backend()

        # Wrap browser methods as FunctionTools
        async def browser_goto(url: str) -> str:
            """Navigate to a URL and return page text."""
            return await self._browser.goto(url)

        async def browser_read() -> str:
            """Read current page text and elements."""
            return await self._browser.read()

        async def browser_click(index: int, description: str) -> str:
            """Click an element by index."""
            return await self._browser.click(index)

        async def browser_type(index: int, text: str, submit: bool = False) -> str:
            """Type text into an input."""
            return await self._browser.type(index, text, submit)

        async def browser_scroll(direction: str, amount: float = 1.0) -> str:
            """Scroll the page."""
            return await self._browser.scroll(direction, amount)

        async def browser_back() -> str:
            """Go back in history."""
            return await self._browser.back()

        async def browser_forward() -> str:
            """Go forward in history."""
            return await self._browser.forward()

        async def browser_screenshot() -> bytes:
            """Take a screenshot."""
            result = await self._browser.screenshot()
            return result[0] if result else b""

        # Create FunctionTools
        tools = [
            FunctionTool(func=browser_goto, name="browser_goto", description="Navigate to a URL"),
            FunctionTool(func=browser_read, name="browser_read", description="Read current page"),
            FunctionTool(func=browser_click, name="browser_click", description="Click an element"),
            FunctionTool(func=browser_type, name="browser_type", description="Type text into an input"),
            FunctionTool(func=browser_scroll, name="browser_scroll", description="Scroll the page"),
            FunctionTool(func=browser_back, name="browser_back", description="Go back in history"),
            FunctionTool(func=browser_forward, name="browser_forward", description="Go forward in history"),
            FunctionTool(func=browser_screenshot, name="browser_screenshot", description="Take a screenshot"),
        ]

        # Create the agent
        agent = Agent(
            name="prometheus_browser_agent",
            model="Qwen4-35B-A3B",  # ADK expects model name string
            description="Browser automation agent using local Qwen model",
            instruction=(
                "You are a browser automation agent. You help users complete tasks "
                "by navigating websites, clicking elements, typing text, and extracting "
                "information. Always be precise and confirm actions before executing them."
            ),
            tools=tools,
        )

        return agent

    async def run(self, task: str, context: str = "") -> str:
        """Run the agent on a task.

        Args:
            task: The task description
            context: Additional context

        Returns:
            The agent's response
        """
        if self.agent is None:
            self.agent = await self._create_agent()

        # Build the prompt with context
        prompt = task
        if context:
            prompt = f"{context}\n\nTask: {task}"

        # Run the agent
        try:
            response = await self.agent.run_async(prompt)
            return response
        except Exception as e:
            log.error("Agent run failed: %s", e)
            return f"Error: {str(e)}"

    async def cleanup(self) -> None:
        """Clean up resources."""
        if self._browser:
            await self._browser.close()