from __future__ import annotations

"""Browser tools for the agent, served in-process (no Node/npx needed).

Two interchangeable backends behind the same interface:
  * ChromeBrowser (agents/chrome.py): drives your REAL Google Chrome through its AppleScript support. Your logins are
    already there and no extra browser/window is opened. This is the default.
  * PlaywrightBrowser: a separate automated Chromium with its own saved profile (fallback / headless-style use).

The agent reads a page as text plus a numbered list of interactive elements and acts by number, which keeps working
when sites change their markup.
"""

import json
import logging
import re
from pathlib import Path
from typing import Any, Protocol

from claude_agent_sdk import create_sdk_mcp_server, tool

from voicectl.core.config import DATA_DIR, Config

MAX_TEXT = 3500
log = logging.getLogger("voicectl.browser")

SELECTOR = "a[href],button,input,textarea,select,[role=button],[role=link],[role=tab],[role=option],[role=menuitem],[contenteditable=true]"

# What scrolls: the window, or, when the window can't (LinkedIn's job list, Gmail, chat apps and other app-like pages
# keep the page fixed and scroll a panel inside it), the largest visible panel that can. Before this, scrolling such a
# page did nothing and the agent scrolled in circles.
SCROLLER_JS = """(() => {
  const doc = document.scrollingElement || document.documentElement;
  if (doc.scrollHeight > innerHeight * 1.05) return doc;
  let best = null, area = 0;
  for (const el of document.querySelectorAll('body *')) {
    if (el.scrollHeight <= el.clientHeight + 20 || el.clientHeight < 150) continue;
    const oy = getComputedStyle(el).overflowY; if (oy !== 'auto' && oy !== 'scroll') continue;
    const r = el.getBoundingClientRect(); const a = r.width * r.height;
    if (r.bottom > 0 && r.top < innerHeight && a > area) { best = el; area = a; }
  }
  return best || doc;
})()"""


# Injected into the page. Numbers every visible interactive element (data-vc="N") and returns everything as JSON.
# It also keeps a description of each numbered element in window.__vcReg, because script-heavy pages (LinkedIn, Bing,
# recipe sites) redraw themselves after loading and drop the data-vc attributes: FIND_JS uses the description to find the
# same element again instead of failing with "No such element".
READ_JS = r"""
(() => {
  document.querySelectorAll('[data-vc]').forEach(e => e.removeAttribute('data-vc'));
  const sel = '%s';
  const out = []; const reg = {}; let n = 0;
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect(), st = getComputedStyle(el);
    if (r.width < 4 || r.height < 4 || st.visibility === 'hidden' || st.display === 'none') continue;
    if (r.bottom < 0 || r.top > innerHeight * 3) continue;
    n++; el.setAttribute('data-vc', n);
    const label = (el.innerText || el.value || el.placeholder || el.getAttribute('aria-label') || el.title || '').trim().replace(/\s+/g, ' ').slice(0, 80);
    const href = el.tagName === 'A' ? el.href.slice(0, 90) : '';
    out.push({n, tag: el.tagName.toLowerCase(), type: el.type || '', label, href});
    reg[n] = {tag: el.tagName.toLowerCase(), label, href, name: el.getAttribute('name') || '', aria: el.getAttribute('aria-label') || ''};
    if (n >= 80) break;
  }
  window.__vcReg = reg;
  // The text the user would see from where the page is scrolled to (a little above, about two screens below), not
  // the top of the page: with the top only, scrolling never showed the model anything new and it scrolled in circles.
  const parts = []; let size = 0, prev = null;
  const rects = new Map();
  const walk = document.body ? document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT) : null;
  while (walk && size < %d) {
    const t = walk.nextNode(); if (!t) break;
    const s = t.nodeValue.replace(/\s+/g, ' ').trim(); if (!s) continue;
    const p = t.parentElement; if (!p || /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE|SVG)$/i.test(p.tagName)) continue;
    let r = rects.get(p);
    if (r === undefined) {
      const b = p.getBoundingClientRect();
      r = (b.width > 0 && b.height > 0 && b.bottom > -innerHeight * 0.25 && b.top < innerHeight * 2.5
           && (!p.checkVisibility || p.checkVisibility({visibilityProperty: true})));
      rects.set(p, r);
    }
    if (!r) continue;
    parts.push((prev && prev !== p && !prev.contains(p) && !p.contains(prev) ? '\n' : ' ') + s);
    size += s.length + 1; prev = p;
  }
  const sc = %s;
  const view = sc.clientHeight || innerHeight, top = sc.scrollTop || 0;
  const max = Math.max(1, sc.scrollHeight - view);
  const pct = Math.round(100 * Math.min(1, top / max));
  const position = sc.scrollHeight <= view * 1.05 ? 'the whole page fits on screen'
    : (top + view >= sc.scrollHeight - 4 ? 'bottom of the page' : pct + '%% down the page; scroll down for more');
  return JSON.stringify({url: location.href, title: document.title, position,
                         text: parts.join('').trim().slice(0, %d), elements: out});
})()
""" % (SELECTOR, MAX_TEXT, SCROLLER_JS, MAX_TEXT)

# The element numbered N in the latest read: by its data-vc attribute, or, when the page redrew itself since, by the
# description READ_JS kept (same tag and the same link target, or the same label / name / aria-label). Re-stamps it.
FIND_JS = r"""((n) => {
  let el = document.querySelector('[data-vc="' + n + '"]');
  if (el) return el;
  const f = (window.__vcReg || {})[n];
  if (!f) return null;
  const norm = s => (s || '').trim().replace(/\s+/g, ' ').slice(0, 80);
  for (const c of document.querySelectorAll('%s')) {
    if (c.tagName.toLowerCase() !== f.tag) continue;
    const r = c.getBoundingClientRect();
    if (r.width < 4 || r.height < 4) continue;
    const same = f.href ? (c.tagName === 'A' && c.href.slice(0, 90) === f.href)
      : (f.label && norm(c.innerText || c.value || c.placeholder || c.getAttribute('aria-label') || c.title) === f.label)
        || (f.name && c.getAttribute('name') === f.name) || (f.aria && c.getAttribute('aria-label') === f.aria);
    if (same) { c.setAttribute('data-vc', n); return c; }
  }
  return null;
})""" % SELECTOR

# Returned when an element can't be found even by its description: the page really changed (navigated or the element
# is gone). The text is for the model.
MISSING_HELP = "That element is no longer on the page (it changed since the last read). Use the element numbers from the page this tool just returned, or call browser_read."

# A cheap fingerprint of the page, read a few times in a row: when it stops changing, the page has finished drawing.
SETTLE_JS = "(() => document.querySelectorAll('a,button,input,[role=button]').length + ':' + (document.body ? document.body.innerText.length : 0))()"


def click_js(index: int) -> str:
    return """(() => { const el = %s(%d); if (!el) return 'MISSING';
      el.scrollIntoView({block: 'center'});
      if (el.tagName === 'A' && el.target === '_blank') el.target = '_self';   // never open extra tabs/windows
      el.click(); return 'OK'; })()""" % (FIND_JS, index)


def type_js(index: int, text: str, submit: bool) -> str:
    return """(() => {
      const el = %s(%d); if (!el) return 'MISSING';
      el.scrollIntoView({block: 'center'}); el.focus();
      const text = %s;
      if (el.isContentEditable) { document.execCommand('selectAll', false); document.execCommand('insertText', false, text); }
      else {
        const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
        Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, text);       // works with React/Vue controlled inputs
        el.dispatchEvent(new Event('input', {bubbles: true})); el.dispatchEvent(new Event('change', {bubbles: true}));
      }
      if (%s) {
        const key = t => new KeyboardEvent(t, {key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, cancelable: true});
        const handled = !el.dispatchEvent(key('keydown'));                         // a handler called preventDefault
        el.dispatchEvent(key('keypress')); el.dispatchEvent(key('keyup'));
        if (!handled && el.form && el.form.requestSubmit) setTimeout(() => { try { el.form.requestSubmit(); } catch (e) {} }, 120);
      }
      return 'OK'; })()""" % (FIND_JS, index, json.dumps(text), "true" if submit else "false")


FIND_SCROLLS = 8          # browser find: how many times to scroll on and look again for text a page builds lazily
SCROLL_POS_JS = f"(() => {{ const s = {SCROLLER_JS}; return String(s.scrollTop || 0) + '/' + s.scrollHeight; }})()"


def scroll_js(direction: str, amount: float) -> str:
    move = {"down": f"s.scrollBy(0, h * 0.85 * {amount})", "up": f"s.scrollBy(0, -h * 0.85 * {amount})",
            "top": "s.scrollTo(0, 0)", "bottom": "s.scrollTo(0, s.scrollHeight)"}.get(direction)
    if not move:
        return "'BAD_DIRECTION'"
    return f"(() => {{ const s = {SCROLLER_JS}; const h = Math.min(innerHeight, s.clientHeight || innerHeight); {move}; return 'OK'; }})()"


def find_js(text: str) -> str:
    """Scroll to where `text` appears on the page, like Cmd+F. Prefers a heading ("Ingredients", "Experience") over a
    mention in a menu or a sentence, and anything below the top bar over the bar itself. 'OK' or 'NOT_FOUND'."""
    return """(() => {
  const q = %s.toLowerCase().replace(/\\s+/g, ' ').trim();
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let best = null, bestScore = -1;
  while (true) {
    const t = walk.nextNode(); if (!t) break;
    const v = t.nodeValue.toLowerCase().replace(/\\s+/g, ' ');
    if (!v.includes(q)) continue;
    const el = t.parentElement; if (!el || /^(SCRIPT|STYLE|NOSCRIPT|OPTION)$/i.test(el.tagName)) continue;
    const r = el.getBoundingClientRect(); if (r.width === 0 || r.height === 0) continue;
    if (el.closest('nav,header,footer,[role=navigation],[role=banner]')) { if (bestScore < 0) { best = el; bestScore = 0; } continue; }
    let score = 1;
    if (el.closest('h1,h2,h3,h4,h5,h6,[role=heading],legend,th,dt,label,summary')) score += 4;
    if (v.trim() === q) score += 2;
    if (score > bestScore) { best = el; bestScore = score; }
    if (score >= 7) break;
  }
  if (!best) return 'NOT_FOUND';
  best.scrollIntoView({block: 'start'}); window.scrollBy(0, -80);
  return 'OK';
})()""" % json.dumps(text)


def press_js(key: str) -> str:
    return """(() => { const k = %s; const el = document.activeElement || document.body;
      if (k === 'PageDown') { window.scrollBy(0, innerHeight * 0.85); return 'OK'; }
      if (k === 'PageUp') { window.scrollBy(0, -innerHeight * 0.85); return 'OK'; }
      const codes = {Enter: 13, Escape: 27, Tab: 9, ArrowDown: 40, ArrowUp: 38, ArrowLeft: 37, ArrowRight: 39, Backspace: 8, ' ': 32};
      for (const t of ['keydown', 'keypress', 'keyup'])
        el.dispatchEvent(new KeyboardEvent(t, {key: k, code: k, keyCode: codes[k] || 0, which: codes[k] || 0, bubbles: true, cancelable: true}));
      return 'OK'; })()""" % json.dumps(key)


def media_js(action: str) -> str:
    """Control the page's main <video>/<audio>: play, pause, toggle, mute, unmute, forward, back, restart."""
    return """(async () => {
      const v = document.querySelector('video') || document.querySelector('audio'); if (!v) return 'NO_MEDIA';
      const a = %s;
      try {
        if (a === 'play') { await v.play(); }
        else if (a === 'pause') v.pause();
        else if (a === 'toggle') { v.paused ? await v.play() : v.pause(); }
        else if (a === 'mute') v.muted = true;
        else if (a === 'unmute') v.muted = false;
        else if (a === 'forward') v.currentTime = Math.min(v.duration || 1e9, v.currentTime + 10);
        else if (a === 'back') v.currentTime = Math.max(0, v.currentTime - 10);
        else if (a === 'restart') { v.currentTime = 0; await v.play(); }
        else if (a === 'status') { /* read-only */ }
        else return 'BAD_ACTION';
      } catch (e) {
        const btn = document.querySelector('.ytp-play-button, [aria-label*="Play" i], button[title*="Play" i]');
        if (btn) btn.click(); else return 'BLOCKED: ' + e.message;
      }
      return JSON.stringify({playing: !v.paused, muted: v.muted, at: Math.round(v.currentTime), of: Math.round(v.duration || 0)});
    })()""" % json.dumps(action)


_LONE_SURROGATE = re.compile(r"[\ud800-\udfff]")


def sanitize_text(s: str) -> str:
    """Replace lone surrogates (a broken/split emoji) with the Unicode replacement
    character so the text can always be encoded as UTF-8. A page's half emoji
    crashed litellm sending the request to vLLM (2026-12-23: "'utf-8' codec can't
    encode character '\\ud83d' ... surrogates not allowed"). Valid emoji are single
    code points and are left untouched."""
    return _LONE_SURROGATE.sub("\ufffd", s) if s else s


def format_page(raw: str) -> str:
    d = json.loads(raw)
    lines = [f"[{e['n']}] {e['tag']}{'(' + e['type'] + ')' if e['type'] else ''} {e['label']}"
             + (f" -> {e['href']}" if e['href'] else "") for e in d["elements"]]
    pos = f"\nPOSITION: {d['position']}" if d.get("position") else ""
    return sanitize_text(f"URL: {d['url']}\nTITLE: {d['title']}{pos}\n\nTEXT (what is on screen now):\n{d['text']}\n\nELEMENTS:\n" + "\n".join(lines))


class BrowserBackend(Protocol):
    last_url: str
    last_title: str
    async def goto(self, url: str) -> str: ...
    async def read(self) -> str: ...
    async def click(self, index: int) -> str: ...
    async def type(self, index: int, text: str, submit: bool) -> str: ...
    async def press(self, key: str) -> str: ...
    async def scroll(self, direction: str, amount: float) -> str: ...
    async def back(self) -> str: ...
    async def forward(self) -> str: ...
    async def media(self, action: str) -> str: ...
    def has_page(self) -> bool: ...
    async def screenshot(self) -> tuple[bytes, str] | None: ...
    async def close(self) -> None: ...


class PlaywrightBrowser:
    """A separate automated Chromium with its own saved profile (logins persist after you sign in once)."""

    def __init__(self, profile: Path, headless: bool = False, cdp_url: str | None = None) -> None:
        self.profile = profile
        self.headless = headless
        self.cdp_url = cdp_url
        self._pw = None
        self._browser = None
        self._ctx = None
        self._page = None
        self.last_url = ""
        self.last_title = ""

    async def page(self):
        if self._page is None or self._page.is_closed():
            if self._ctx is None:
                from playwright.async_api import async_playwright
                self._pw = await async_playwright().start()
                if self.cdp_url:
                    # Attach to an already-running browser over CDP (e.g. your signed-in
                    # Chrome on the Mac, reached via an SSH-tunneled debug port) instead of
                    # launching a throwaway one. Reuse its existing context; never kill it.
                    self._browser = await self._pw.chromium.connect_over_cdp(self.cdp_url)
                    self._ctx = (self._browser.contexts[0] if self._browser.contexts
                                 else await self._browser.new_context())
                else:
                    self.profile.mkdir(parents=True, exist_ok=True)
                    self._ctx = await self._pw.chromium.launch_persistent_context(
                        str(self.profile), headless=self.headless, viewport={"width": 1280, "height": 860})
            self._page = self._ctx.pages[0] if self._ctx.pages else await self._ctx.new_page()
        return self._page

    async def read(self) -> str:
        page = await self.page()
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=8000)
        except Exception:
            pass
        await self._settle(page)
        raw = await page.evaluate(READ_JS)
        d = json.loads(raw)
        self.last_url, self.last_title = sanitize_text(d["url"]), sanitize_text(d["title"])
        return format_page(raw)

    @staticmethod
    async def _settle(page, tries: int = 8) -> None:
        """Wait (at most ~2 s) until the page stops redrawing, so the numbers we hand out stay valid."""
        last = None
        for _ in range(tries):
            try:
                now = await page.evaluate(SETTLE_JS)
            except Exception:
                return
            if now == last:
                return
            last = now
            await page.wait_for_timeout(250)

    async def _find(self, page, index: int):
        handle = await page.evaluate_handle(f"{FIND_JS}({int(index)})")
        el = handle.as_element()
        if el is None:
            raise LookupError(MISSING_HELP)
        return el

    async def goto(self, url: str) -> str:
        page = await self.page()
        await page.goto(url if "://" in url else f"https://{url}", wait_until="domcontentloaded", timeout=30000)
        return await self.read()

    async def click(self, index: int) -> str:
        page = await self.page()
        el = await self._find(page, index)
        await el.click(timeout=8000)
        await page.wait_for_timeout(800)
        return await self.read()

    async def type(self, index: int, text: str, submit: bool) -> str:
        page = await self.page()
        el = await self._find(page, index)
        await el.fill(text)
        if submit:
            await el.press("Enter")
            await page.wait_for_timeout(1000)
        return await self.read()

    async def press(self, key: str) -> str:
        page = await self.page()
        await page.keyboard.press(key)
        await page.wait_for_timeout(500)
        return await self.read()

    async def scroll(self, direction: str, amount: float) -> str:
        page = await self.page()
        if (r := await page.evaluate(scroll_js(direction, amount))) != "OK":
            raise ValueError("direction must be down, up, top or bottom")
        await page.wait_for_timeout(500)
        return await self.read()

    async def find(self, text: str) -> str:
        page = await self.page()
        stuck = 0
        for _ in range(FIND_SCROLLS):                  # see ChromeBrowser.find: sections built only when scrolled to
            if await page.evaluate(find_js(text)) == "OK":
                await page.wait_for_timeout(400)
                return await self.read()
            before = await page.evaluate(SCROLL_POS_JS)
            await page.evaluate(scroll_js("down", 2))
            await page.wait_for_timeout(600)
            if await page.evaluate(SCROLL_POS_JS) == before:
                stuck += 1
                if stuck >= 2:
                    break
                await page.wait_for_timeout(800)
            else:
                stuck = 0
        raise LookupError(f"'{text}' is not on this page. Try a shorter or different word, or scroll.")

    async def back(self) -> str:
        await (await self.page()).go_back(wait_until="domcontentloaded", timeout=15000)
        return await self.read()

    async def forward(self) -> str:
        await (await self.page()).go_forward(wait_until="domcontentloaded", timeout=15000)
        return await self.read()

    def has_page(self) -> bool:
        return self._page is not None and not self._page.is_closed()

    async def media(self, action: str) -> str:
        return await (await self.page()).evaluate(media_js(action))

    async def screenshot(self) -> tuple[bytes, str] | None:
        return await (await self.page()).screenshot(type="png"), "image/png"

    async def close(self) -> None:
        if self.cdp_url:
            # Detach from the remote browser WITHOUT closing it — never kill the
            # user's Chrome or its tabs. Just tear down the local Playwright driver.
            if self._pw:
                await self._pw.stop()
            self._browser = None
            self._ctx = None
            self._page = None
            return
        if self._ctx:
            await self._ctx.close()
        if self._pw:
            await self._pw.stop()


Browser = PlaywrightBrowser          # backwards-compatible name


def _text(s: str, error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}], **({"is_error": True} if error else {})}


def build_browser_server(browser: BrowserBackend):
    """The browser_* tools the agent sees. Errors come back as tool errors (with advice), never as crashes."""

    async def safe(coro) -> dict[str, Any]:
        try:
            return _text(await coro)
        except Exception as e:
            log.warning("browser tool failed: %s", e)
            return _text(f"{e}", error=True)

    @tool("browser_goto", "Navigate the browser to a URL and return the page text and numbered elements.", {"url": str})
    async def goto(args): return await safe(browser.goto(args["url"]))

    @tool("browser_read", "Read the current page: text plus numbered clickable/typeable elements.", {})
    async def read(args): return await safe(browser.read())

    @tool("browser_click", "Click an element by its number from the last browser_read/goto. "
                           "Also pass `description` (what you are clicking, in words).", {"index": int, "description": str})
    async def click(args): return await safe(browser.click(int(args["index"])))

    @tool("browser_type", "Type text into an input by its number. Set submit=true to press Enter afterwards.",
          {"index": int, "text": str, "submit": bool, "description": str})
    async def type_(args): return await safe(browser.type(int(args["index"]), args["text"], bool(args.get("submit"))))

    @tool("browser_press", "Press a keyboard key in the page (e.g. Enter, Escape, PageDown).", {"key": str})
    async def press(args): return await safe(browser.press(args["key"]))

    @tool("browser_scroll", "Scroll the page. direction: 'down', 'up', 'top' or 'bottom'. amount: screens (default 1).",
          {"direction": str, "amount": float})
    async def scroll(args): return await safe(browser.scroll(args.get("direction", "down"), float(args.get("amount") or 1)))

    @tool("browser_back", "Go back to the previous page in the browser history.", {})
    async def back(args): return await safe(browser.back())

    @tool("browser_forward", "Go forward in the browser history.", {})
    async def forward(args): return await safe(browser.forward())

    @tool("browser_media", "Control the video/audio playing on the page. action: play, pause, toggle, mute, unmute, "
                           "forward (10s), back (10s), restart. Returns the playback state.", {"action": str})
    async def media(args):
        try:
            r = await browser.media(args["action"])
        except Exception as e:
            return _text(f"{e}", error=True)
        if r in ("NO_MEDIA", "BAD_ACTION") or r.startswith("BLOCKED"):
            return _text({"NO_MEDIA": "There is no video or audio on this page.",
                          "BAD_ACTION": "action must be play, pause, toggle, mute, unmute, forward, back or restart."}.get(r, r), error=True)
        return _text(r)

    def tab_tool(name: str, desc: str, schema: dict, method: str, arg: str | None):
        @tool(name, desc, schema)
        async def run(args):
            fn = getattr(browser, method, None)
            if fn is None:
                return _text("Tab control needs the Chrome DevTools connection; use keyboard shortcuts with screen_key instead "
                             "(cmd+1..9, ctrl+tab, cmd+t, cmd+w).", error=True)
            return await safe(fn(args.get(arg, "")) if arg else fn())
        return run

    tabs = tab_tool("browser_tabs", "List the open Chrome tabs (numbered). Use before switching to a tab.", {}, "tabs", None)
    switch = tab_tool("browser_switch_tab", "Switch to an already open tab and bring it to the front, like clicking it. "
                      "query: words from its title or site (e.g. 'linkedin profile') or its number from browser_tabs.", {"query": str}, "switch_tab", "query")
    new_tab = tab_tool("browser_new_tab", "Open a URL in a NEW tab (like cmd+T then typing the address) and switch to it.", {"url": str}, "new_tab", "url")
    close_tab = tab_tool("browser_close_tab", "Close a tab (like cmd+W). query: words from its title or its number; empty = the current tab.",
                         {"query": str}, "close_tab", "query")

    @tool("browser_screenshot", "Take a screenshot of the visible page to see layout, images or charts (not always available).", {})
    async def screenshot(args):
        import base64
        try:
            shot = await browser.screenshot()
        except Exception as e:
            return _text(f"{e}", error=True)
        if shot is None:
            return _text("Screenshots aren't available here; use browser_read to see the page.", error=True)
        data, mime = shot
        return {"content": [{"type": "image", "data": base64.b64encode(data).decode(), "mimeType": mime}]}

    return create_sdk_mcp_server("browser", tools=[goto, read, click, type_, press, scroll, back, forward, media, tabs, switch, new_tab, close_tab, screenshot])


def default_browser(config: Config | None = None, screen=None) -> BrowserBackend:
    """browser.backend: auto (default) | devtools | chrome | playwright.
    devtools = Google's chrome-devtools-mcp attached to your own Chrome (real clicks, built-in screenshots);
    chrome   = your Chrome via AppleScript + page JavaScript; playwright = a separate automated Chromium."""
    backend = config.get("browser.backend", "auto") if config else "auto"
    if backend in ("auto", "devtools"):
        from voicectl.agents import devtools
        if devtools.command():
            return devtools.DevToolsBrowser()
        if backend == "devtools":
            log.warning("browser.backend is 'devtools' but Node / chrome-devtools-mcp isn't installed; falling back to AppleScript")
    if backend in ("auto", "devtools", "chrome"):
        from voicectl.agents.chrome import ChromeBrowser
        return ChromeBrowser(config.get("browser.app", "Google Chrome") if config else "Google Chrome", screen)
    return PlaywrightBrowser(DATA_DIR / "browser_profile", bool(config.get("browser.headless", False)) if config else False)
