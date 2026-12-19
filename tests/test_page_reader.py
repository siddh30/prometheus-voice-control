"""Tests for the PageReader and ObservationDeltas."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import pytest
from voicectl.agents.page_reader import PageReader, PageObservation, ObservationDelta


RAW_PAGE_1 = '{"url": "https://example.com", "title": "Example", "text": "Hello world", "elements": [{"n": 1, "tag": "a", "type": "", "label": "Link 1", "role": "link", "container": "", "href": "https://example.com/1"}]}'

RAW_PAGE_2 = '{"url": "https://example.com", "title": "Example", "text": "Hello world changed", "elements": [{"n": 1, "tag": "a", "type": "", "label": "Link 1", "role": "link", "container": "", "href": "https://example.com/1"}, {"n": 2, "tag": "button", "type": "", "label": "Button", "role": "button", "container": "", "href": ""}]}'

RAW_PAGE_3 = '{"url": "https://example.com/other", "title": "Other Page", "text": "Different content", "elements": [{"n": 1, "tag": "a", "type": "", "label": "Other Link", "role": "link", "container": "", "href": "https://example.com/other"}]}'


class FakeBrowser:
    """A browser backend stub that serves canned pages in sequence."""

    def __init__(self, pages: list[str]):
        self.pages = pages
        self.idx = 0

    async def read(self) -> str:
        page = self.pages[min(self.idx, len(self.pages) - 1)]
        self.idx += 1
        return page


def test_page_reader_basic_read():
    """PageReader.read() returns a structured PageObservation."""
    browser = FakeBrowser([RAW_PAGE_1])
    reader = PageReader(browser)

    import asyncio
    obs = asyncio.run(reader.read())

    assert obs.url == "https://example.com"
    assert obs.title == "Example"
    assert obs.text == "Hello world"
    assert len(obs.elements) == 1
    assert obs.elements[0]["label"] == "Link 1"
    assert obs.elements[0]["role"] == "link"


def test_delta_detects_changes():
    """ObservationDelta correctly identifies added, removed, and changed elements."""
    old = PageObservation(
        url="https://example.com",
        title="Example",
        text="Hello",
        elements=[{"n": 1, "label": "A", "role": "link"}],
    )
    new = PageObservation(
        url="https://example.com",
        title="Example 2",
        text="Hello changed",
        elements=[
            {"n": 1, "label": "A", "role": "link"},
            {"n": 2, "label": "B", "role": "button"},
        ],
    )

    browser = FakeBrowser([RAW_PAGE_1])
    reader = PageReader(browser)
    delta = reader.delta(old, new)

    assert delta.url_changed is False
    assert delta.title_changed is True
    assert delta.text_changed is True
    assert len(delta.added_elements) == 1
    assert delta.added_elements[0]["label"] == "B"
    assert len(delta.changed_elements) == 0


def test_read_delta_first_read():
    """First read_delta() reports everything as added."""
    browser = FakeBrowser([RAW_PAGE_1])
    reader = PageReader(browser)

    import asyncio
    delta = asyncio.run(reader.read_delta())

    assert len(delta.added_elements) == 1
    assert delta.added_elements[0]["label"] == "Link 1"


def test_read_delta_second_read():
    """Second read_delta() computes the actual delta."""
    browser = FakeBrowser([RAW_PAGE_1, RAW_PAGE_2])
    reader = PageReader(browser)

    import asyncio
    # First read
    asyncio.run(reader.read_delta())
    # Second read
    delta = asyncio.run(reader.read_delta())

    assert delta.text_changed is True
    assert len(delta.added_elements) == 1
    assert delta.added_elements[0]["label"] == "Button"


def test_read_delta_url_change():
    """Delta detects URL change."""
    browser = FakeBrowser([RAW_PAGE_1, RAW_PAGE_3])
    reader = PageReader(browser)

    import asyncio
    asyncio.run(reader.read_delta())
    delta = asyncio.run(reader.read_delta())

    assert delta.url_changed is True
    assert delta.title_changed is True