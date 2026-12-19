"""Page Reader: extended READ_JS with ARIA roles, containers/headings, and ObservationDeltas.

Phase 4.2 deliverables:
1. Extend READ_JS to include ARIA role, container/heading, and index
2. PageReader class
3. ObservationDeltas for sending only what changed
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger("voicectl.agents.page_reader")

# Extended READ_JS: includes ARIA role, nearest heading/container, and element index
READ_JS_V2 = r"""
(() => {
  document.querySelectorAll('[data-vc]').forEach(e => e.removeAttribute('data-vc'));
  const sel = 'a[href],button,input,textarea,select,[role=button],[role=link],[role=tab],[contenteditable=true]';
  const out = []; let n = 0;
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect(), st = getComputedStyle(el);
    if (r.width < 4 || r.height < 4 || st.visibility === 'hidden' || st.display === 'none') continue;
    if (r.bottom < 0 || r.top > innerHeight * 3) continue;
    n++; el.setAttribute('data-vc', n);
    const label = (el.innerText || el.value || el.placeholder || el.getAttribute('aria-label') || el.title || '').trim().replace(/\s+/g, ' ').slice(0, 80);
    const role = el.getAttribute('role') || el.tagName.toLowerCase();
    // Find nearest heading or landmark container
    let container = '';
    let node = el;
    while (node && node !== document.body) {
      const tag = node.tagName ? node.tagName.toLowerCase() : '';
      if (['h1','h2','h3','h4','h5','h6','nav','main','aside','header','footer','section','article'].includes(tag)) {
        const heading = node.querySelector('h1,h2,h3,h4,h5,h6');
        container = (heading ? heading.innerText.trim() : tag) || '';
        break;
      }
      node = node.parentElement;
    }
    out.push({n, tag: el.tagName.toLowerCase(), type: el.type || '', label, role, container,
              href: el.tagName === 'A' ? el.href.slice(0, 90) : ''});
    if (n >= 80) break;
  }
  return JSON.stringify({url: location.href, title: document.title,
                         text: (document.body ? document.body.innerText : '').slice(0, %d), elements: out});
})()
""" % 3500


@dataclass
class PageObservation:
    """A single page read result."""
    url: str
    title: str
    text: str
    elements: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ObservationDelta:
    """What changed between two page observations."""
    added_elements: list[dict[str, Any]] = field(default_factory=list)
    removed_elements: list[dict[str, Any]] = field(default_factory=list)
    changed_elements: list[dict[str, Any]] = field(default_factory=list)
    text_changed: bool = False
    title_changed: bool = False
    url_changed: bool = False


class PageReader:
    """Reads pages with extended metadata and computes deltas between reads."""

    def __init__(self, browser):
        self.browser = browser
        self._last_observation: PageObservation | None = None

    async def read(self) -> PageObservation:
        """Read the current page and return a structured observation."""
        raw = await self.browser.read()
        data = json.loads(raw)
        obs = PageObservation(
            url=data.get("url", ""),
            title=data.get("title", ""),
            text=data.get("text", ""),
            elements=data.get("elements", []),
        )
        return obs

    def delta(self, old: PageObservation, new: PageObservation) -> ObservationDelta:
        """Compute what changed between two observations."""
        delta = ObservationDelta()

        if old.url != new.url:
            delta.url_changed = True
        if old.title != new.title:
            delta.title_changed = True
        if old.text != new.text:
            delta.text_changed = True

        old_by_n = {e["n"]: e for e in old.elements}
        new_by_n = {e["n"]: e for e in new.elements}

        for n, e in new_by_n.items():
            if n not in old_by_n:
                delta.added_elements.append(e)
            elif old_by_n[n] != e:
                delta.changed_elements.append(e)

        for n, e in old_by_n.items():
            if n not in new_by_n:
                delta.removed_elements.append(e)

        return delta

    async def read_delta(self) -> ObservationDelta:
        """Read the page and return the delta from the last read."""
        new_obs = await self.read()
        if self._last_observation is None:
            # First read: everything is "added"
            delta = ObservationDelta(
                added_elements=new_obs.elements,
                text_changed=bool(new_obs.text),
                title_changed=bool(new_obs.title),
                url_changed=bool(new_obs.url),
            )
        else:
            delta = self.delta(self._last_observation, new_obs)
        self._last_observation = new_obs
        return delta