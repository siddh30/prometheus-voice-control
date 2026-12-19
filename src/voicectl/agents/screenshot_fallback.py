"""Screenshot Fallback: when text-based page reading fails, fall back to
taking a screenshot and (optionally) using a vision model to interpret it.

Phase 4.3 deliverables:
1. ScreenshotFallback class
2. Integrates with any BrowserBackend that has screenshot()
3. Detects when text reading fails and triggers fallback
4. Optional vision callback for interpreting the screenshot
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Callable, Any

log = logging.getLogger("voicectl.agents.screenshot_fallback")


@dataclass
class ScreenshotResult:
    """Result of a screenshot fallback attempt."""
    took_screenshot: bool
    png_bytes: bytes | None = None
    mime_type: str = ""
    vision_description: str = ""
    error: str = ""


class ScreenshotFallback:
    """Falls back to screenshots when text-based page reading fails.

    Usage:
        fallback = ScreenshotFallback(browser, vision_callback=my_vision_fn)

        # In a playbook step, when text reading fails:
        if text_read_failed:
            result = await fallback.take("Page text was empty or unreadable")
            if result.took_screenshot:
                # Use result.png_bytes or result.vision_description
    """

    def __init__(
        self,
        browser,  # BrowserBackend with screenshot() -> tuple[bytes, str] | None
        vision: Callable[[bytes], Any] | None = None,  # async (png) -> description
        min_text_length: int = 50,  # If page text is shorter than this, consider it failed
    ):
        self.browser = browser
        self.vision = vision
        self.min_text_length = min_text_length

    def text_read_failed(self, page_text: str) -> bool:
        """Determine if text-based reading should be considered failed.

        A page read is considered failed if:
        - The text is empty or very short (< min_text_length chars)
        - The text contains only whitespace or newlines
        """
        if not page_text:
            return True
        stripped = page_text.strip()
        return len(stripped) < self.min_text_length

    async def take(self, reason: str = "") -> ScreenshotResult:
        """Take a screenshot and optionally run vision on it.

        Args:
            reason: Why the fallback was triggered (for logging).

        Returns:
            ScreenshotResult with the screenshot data and optional vision output.
        """
        log.info("Screenshot fallback triggered: %s", reason or "no reason given")

        try:
            shot = await self.browser.screenshot()
        except Exception as e:
            return ScreenshotResult(
                took_screenshot=False,
                error=f"Screenshot failed: {e}",
            )

        if shot is None:
            return ScreenshotResult(
                took_screenshot=False,
                error="Backend returned no screenshot (may not be supported)",
            )

        png_bytes, mime_type = shot

        if not png_bytes:
            return ScreenshotResult(
                took_screenshot=False,
                error="Backend returned empty screenshot data",
            )

        result = ScreenshotResult(
            took_screenshot=True,
            png_bytes=png_bytes,
            mime_type=mime_type,
        )

        # Run vision if callback provided
        if self.vision is not None:
            try:
                description = await self.vision(png_bytes)
                if isinstance(description, str):
                    result.vision_description = description
                elif isinstance(description, dict):
                    result.vision_description = description.get("description", str(description))
                else:
                    result.vision_description = str(description)
            except Exception as e:
                log.warning("Vision callback failed: %s", e)
                result.error = f"Vision failed: {e}"

        return result

    async def take_if_text_fails(self, page_text: str, reason: str = "") -> ScreenshotResult | None:
        """Take a screenshot only if the text read appears to have failed.

        Args:
            page_text: The text obtained from the page read.
            reason: Why the fallback might be needed.

        Returns:
            ScreenshotResult if fallback was triggered, None otherwise.
        """
        if not self.text_read_failed(page_text):
            return None
        return await self.take(reason or f"Page text too short ({len(page_text.strip())} chars)")