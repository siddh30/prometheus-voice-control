"""MCP browser client for Playwright automation.

This client communicates with the Playwright MCP server to control
the browser for automation tasks.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import AsyncExitStack
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

log = logging.getLogger("voicectl.agents.mcp_browser")


class MCPBrowserClient:
    """Client for MCP browser automation via Playwright.

    This client communicates with the Playwright MCP server to control
    the browser. It provides methods for navigation, clicking, typing,
    and taking screenshots.
    """

    def __init__(self, mcp_server_path: str | None = None):
        """Initialize the MCP browser client.

        Args:
            mcp_server_path: Path to the MCP server executable
        """
        self.session: ClientSession | None = None
        self._stack: AsyncExitStack | None = None
        self.connected = False
        self.mcp_server_path = mcp_server_path or "@playwright/mcp"

    async def connect(self) -> None:
        """Connect to the MCP server."""
        if self.connected:
            return

        stack = AsyncExitStack()
        try:
            server_params = StdioServerParameters(
                command="npx",
                args=["-y", self.mcp_server_path],
            )
            # Keep the stdio process and session open for the client's lifetime;
            # close() unwinds the stack. (Leaving the `async with` blocks here
            # closed the connection before the first tool call.)
            read, write = await stack.enter_async_context(stdio_client(server_params))
            session = await stack.enter_async_context(ClientSession(read, write))
            await session.initialize()
        except Exception as e:
            await stack.aclose()
            log.error("Failed to connect to MCP server: %s", e)
            raise

        self._stack = stack
        self.session = session
        self.connected = True
        log.info("Connected to MCP browser server")

    async def navigate(self, url: str) -> str:
        """Navigate to a URL.

        Args:
            url: The URL to navigate to

        Returns:
            Success message or error
        """
        if not self.connected:
            await self.connect()

        if not self.session:
            return "Error: Not connected to MCP server"

        try:
            result = await self.session.call_tool(
                "browser_navigate",
                {"url": url}
            )
            return f"Navigated to {url}"
        except Exception as e:
            log.error("Navigation failed: %s", e)
            return f"Error navigating to {url}: {str(e)}"

    async def click(self, selector: str) -> str:
        """Click an element.

        Args:
            selector: CSS selector or element identifier

        Returns:
            Success message or error
        """
        if not self.connected:
            await self.connect()

        if not self.session:
            return "Error: Not connected to MCP server"

        try:
            result = await self.session.call_tool(
                "browser_click",
                {"selector": selector}
            )
            return f"Clicked {selector}"
        except Exception as e:
            log.error("Click failed: %s", e)
            return f"Error clicking {selector}: {str(e)}"

    async def type_text(self, selector: str, text: str) -> str:
        """Type text into an element.

        Args:
            selector: CSS selector or element identifier
            text: Text to type

        Returns:
            Success message or error
        """
        if not self.connected:
            await self.connect()

        if not self.session:
            return "Error: Not connected to MCP server"

        try:
            result = await self.session.call_tool(
                "browser_type",
                {"selector": selector, "text": text}
            )
            return f"Typed '{text}' into {selector}"
        except Exception as e:
            log.error("Typing failed: %s", e)
            return f"Error typing into {selector}: {str(e)}"

    async def screenshot(self) -> bytes:
        """Take a screenshot.

        Returns:
            Screenshot as bytes
        """
        if not self.connected:
            await self.connect()

        if not self.session:
            return b""

        try:
            result = await self.session.call_tool("browser_screenshot", {})
            # Extract screenshot data from result
            if hasattr(result, 'content') and result.content:
                for content in result.content:
                    if content.type == "image":
                        return content.data
            return b""
        except Exception as e:
            log.error("Screenshot failed: %s", e)
            return b""

    async def get_page_content(self) -> str:
        """Get the current page content.

        Returns:
            Page content as text
        """
        if not self.connected:
            await self.connect()

        if not self.session:
            return "Error: Not connected to MCP server"

        try:
            result = await self.session.call_tool("browser_read", {})
            if hasattr(result, 'content') and result.content:
                for content in result.content:
                    if content.type == "text":
                        return content.text
            return ""
        except Exception as e:
            log.error("Get page content failed: %s", e)
            return f"Error getting page content: {str(e)}"

    async def close(self) -> None:
        """Close the connection."""
        if self._stack:
            await self._stack.aclose()
            self._stack = None
        self.connected = False
        self.session = None
        log.info("Closed MCP browser connection")