"""Tests for the ScreenshotFallback."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import pytest
from voicectl.agents.screenshot_fallback import ScreenshotFallback, ScreenshotResult


FAKE_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100  # Minimal fake PNG


class FakeBrowserWithScreenshot:
    """Browser backend that returns a canned screenshot."""

    def __init__(self, screenshot_result=None):
        self._screenshot_result = screenshot_result

    async def screenshot(self):
        return self._screenshot_result


class FakeBrowserNoScreenshot:
    """Browser backend that returns None for screenshot."""

    async def screenshot(self):
        return None


class FakeBrowserScreenshotError:
    """Browser backend that raises on screenshot."""

    async def screenshot(self):
        raise RuntimeError("Screenshot not supported on this platform")


def test_text_read_failed_empty():
    """Empty text is considered a failed read."""
    browser = FakeBrowserWithScreenshot((FAKE_PNG, "image/png"))
    fallback = ScreenshotFallback(browser)

    assert fallback.text_read_failed("") is True
    assert fallback.text_read_failed("   ") is True
    assert fallback.text_read_failed("\n\n") is True


def test_text_read_failed_short():
    """Very short text is considered a failed read."""
    browser = FakeBrowserWithScreenshot((FAKE_PNG, "image/png"))
    fallback = ScreenshotFallback(browser, min_text_length=50)

    assert fallback.text_read_failed("Hello") is True
    assert fallback.text_read_failed("A" * 49) is True
    assert fallback.text_read_failed("A" * 50) is False
    assert fallback.text_read_failed("A" * 100) is False


@pytest.mark.asyncio
async def test_take_screenshot_success():
    """Successful screenshot returns the PNG bytes."""
    browser = FakeBrowserWithScreenshot((FAKE_PNG, "image/png"))
    fallback = ScreenshotFallback(browser)

    result = await fallback.take("test reason")

    assert result.took_screenshot is True
    assert result.png_bytes == FAKE_PNG
    assert result.mime_type == "image/png"
    assert result.error == ""


@pytest.mark.asyncio
async def test_take_screenshot_no_data():
    """Backend returning None gives an error result."""
    browser = FakeBrowserNoScreenshot()
    fallback = ScreenshotFallback(browser)

    result = await fallback.take("test")

    assert result.took_screenshot is False
    assert "no screenshot" in result.error.lower()


@pytest.mark.asyncio
async def test_take_screenshot_exception():
    """Backend raising gives an error result."""
    browser = FakeBrowserScreenshotError()
    fallback = ScreenshotFallback(browser)

    result = await fallback.take("test")

    assert result.took_screenshot is False
    assert "screenshot failed" in result.error.lower()


@pytest.mark.asyncio
async def test_take_with_vision():
    """Vision callback is called and its result stored."""
    browser = FakeBrowserWithScreenshot((FAKE_PNG, "image/png"))

    async def fake_vision(png: bytes) -> str:
        return f"Vision saw {len(png)} bytes of image data"

    fallback = ScreenshotFallback(browser, vision=fake_vision)

    result = await fallback.take("test with vision")

    assert result.took_screenshot is True
    assert "Vision saw" in result.vision_description
    assert str(len(FAKE_PNG)) in result.vision_description


@pytest.mark.asyncio
async def test_take_with_vision_returning_dict():
    """Vision callback returning a dict is handled."""
    browser = FakeBrowserWithScreenshot((FAKE_PNG, "image/png"))

    async def fake_vision(png: bytes) -> dict:
        return {"description": "A login form", "elements": 3}

    fallback = ScreenshotFallback(browser, vision=fake_vision)

    result = await fallback.take("test")

    assert result.took_screenshot is True
    assert "login form" in result.vision_description


@pytest.mark.asyncio
async def test_take_with_vision_failure():
    """Vision callback raising does not crash the fallback."""
    browser = FakeBrowserWithScreenshot((FAKE_PNG, "image/png"))

    async def broken_vision(png: bytes) -> str:
        raise ValueError("Vision model not available")

    fallback = ScreenshotFallback(browser, vision=broken_vision)

    result = await fallback.take("test")

    assert result.took_screenshot is True  # Screenshot still succeeded
    assert "Vision failed" in result.error


@pytest.mark.asyncio
async def test_take_if_text_fails_triggers():
    """take_if_text_fails triggers when text is too short."""
    browser = FakeBrowserWithScreenshot((FAKE_PNG, "image/png"))
    fallback = ScreenshotFallback(browser, min_text_length=50)

    result = await fallback.take_if_text_fails("Hi", reason="short text")

    assert result is not None
    assert result.took_screenshot is True


@pytest.mark.asyncio
async def test_take_if_text_fails_skips():
    """take_if_text_fails returns None when text is adequate."""
    browser = FakeBrowserWithScreenshot((FAKE_PNG, "image/png"))
    fallback = ScreenshotFallback(browser, min_text_length=10)

    result = await fallback.take_if_text_fails("This is a long enough page text to pass the check")

    assert result is None