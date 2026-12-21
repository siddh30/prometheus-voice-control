"""Item 1b regression tests: clicks and typing must survive a page that re-renders.

Script-heavy pages (Bing et al.) replace their DOM a beat after `domcontentloaded`,
so the `data-vc="N"` stamp that `READ_JS` put on an element is gone by the time the
agent clicks. The backend must re-read and re-match by tag+label (+href for links)
instead of dying with "No such element".

These drive a real headless Chromium (Playwright runs headless on the Spark) with a
fake page that swaps its own DOM after load — the same thing a re-rendering site does.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from voicectl.agents.browser import PlaywrightBrowser

# A page that replaces its whole body after 400 ms: the data-vc stamps from the first
# read are dropped, but the same tag+label+href elements come back.
RERENDER_HTML = """<!DOCTYPE html>
<html><head><title>Rerender</title></head>
<body>
  <button onclick="window.__clicked=true">Search</button>
  <a href="/results">Results</a>
  <input placeholder="Search queries">
  <script>
    window.__renders = 0;
    setTimeout(() => {
      document.body.innerHTML =
        '<button onclick="window.__clicked=true">Search</button>' +
        '<a href="/results">Results</a>' +
        '<input placeholder="Search queries">';
      window.__renders += 1;
    }, 400);
  </script>
</body></html>"""

# A re-render that REMOVES the element entirely: nothing to match, so it must still raise.
REMOVED_HTML = """<!DOCTYPE html>
<html><head><title>Gone</title></head>
<body>
  <button onclick="window.__clicked=true">Search</button>
  <script>
    window.__renders = 0;
    setTimeout(() => { document.body.innerHTML = '<p>gone</p>'; window.__renders += 1; }, 400);
  </script>
</body></html>"""


async def _open(html: str):
    tmp = Path(tempfile.mkdtemp())
    b = PlaywrightBrowser(profile=tmp / "profile", headless=True)
    page = await b.page()
    await page.set_content(html)
    return b, page


async def test_click_rematches_by_label_after_dom_replaced():
    """[data-vc=1] is gone after the re-render; the click must re-match by tag+label."""
    b, page = await _open(RERENDER_HTML)
    try:
        await b.read()                                  # stamps data-vc: button=1, link=2, input=3
        await page.wait_for_function("window.__renders >= 1", timeout=5000)
        result = await b.click(1)                       # element is gone -> must re-match
        assert await page.evaluate("!!window.__clicked") is True, \
            f"click did not re-match and hit the button: {result[:120]}"
    finally:
        await b.close()


async def test_link_rematch_uses_href_and_hits_the_link():
    """A re-rendered <a href> must be re-matched by tag+label+href and clicked."""
    html = """<!DOCTYPE html><html><body>
      <a href="/first" onclick="event.preventDefault();window.__hit='first'">Alpha</a>
      <a href="/second" onclick="event.preventDefault();window.__hit='second'">Beta</a>
      <script>window.__renders=0;
        setTimeout(() => {
          document.body.innerHTML =
            '<a href="/first" onclick="event.preventDefault();window.__hit=\\'first\\'">Alpha</a>' +
            '<a href="/second" onclick="event.preventDefault();window.__hit=\\'second\\'">Beta</a>';
          window.__renders += 1;
        }, 400);
      </script>
    </body></html>"""
    b, page = await _open(html)
    try:
        await b.read()                                  # Alpha=1, Beta=2
        await page.wait_for_function("window.__renders >= 1", timeout=5000)
        await b.click(2)                                # Beta is gone -> re-match by href=/second
        assert await page.evaluate("window.__hit || ''") == "second", \
            "link re-match clicked the wrong link (href must disambiguate)"
    finally:
        await b.close()


async def test_type_rematches_by_placeholder_after_dom_replaced():
    """The input is re-created by the re-render; typing must re-match and fill it."""
    b, page = await _open(RERENDER_HTML)
    try:
        await b.read()                                  # input is index 3
        await page.wait_for_function("window.__renders >= 1", timeout=5000)
        await b.type(3, "hello world", False)
        typed = await page.evaluate("(document.querySelector('input')||{}).value || ''")
        assert typed == "hello world", f"type did not re-match into the input: {typed!r}"
    finally:
        await b.close()


async def test_click_raises_when_nothing_matches_after_rerender():
    """If the re-render removed the element, there is nothing to match: still raise."""
    b, page = await _open(REMOVED_HTML)
    try:
        await b.read()
        await page.wait_for_function("window.__renders >= 1", timeout=5000)
        with pytest.raises(LookupError):
            await b.click(1)
    finally:
        await b.close()