"""The checklist card: the plan of a request as 2 to 4 sub-tasks (outcomes made of several browser actions), ticked off as they are reached.

Why: the card used to show either the plan tool's mechanical steps ("Type 'q'", "Click 'Google Search'") or every
browser action, scrolls and reads included. The user wants the plan, not the clicks, and wants it to update as each goal
is done, without slowing the agent down.

How: two small, separate model calls that run beside the agent and never block it.
  * plan:  at the start of a request, the goals (one call, ~1 s; the card appears when it is ready).
  * track: after browser actions, which goals are now done (at most one call in flight; newer steps simply wait for
           the next call). The agent's own model calls run in parallel on the same server.
At the end of the turn one last track call sees the final answer, then anything still open is marked skipped, so the
card never shows work in progress for a request that has finished.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable

log = logging.getLogger("voicectl.milestones")

PLAN_PROMPT = """Break this request to a browser assistant into the 2 to 4 SUB-TASKS a person would tick off, in order.
A sub-task is an outcome that takes several browser actions to reach, not an action: "Get to your LinkedIn profile",
"Find the roles that fit you", "Shortlist and summarise them". Never a single click, page load, search, filter, scroll,
read or typed word: searching and filtering for the same results are ONE sub-task ("Find the roles that fit you"), and so
is opening a site and getting to the right page on it. Each sub-task: at most 6 words, starts with a verb, says what is
achieved. Plan the most direct route (straight to the page that answers the request). When the request depends on the
user's own information on a site (their profile, orders, inbox, history), the first sub-task gets to and reads that
page. The last sub-task delivers what was asked for. If the request is one quick action, return just 1.
Example for "find me jobs that fit my LinkedIn profile": ["Read your LinkedIn profile", "Find the roles that fit you",
"Shortlist and summarise them"].
Request: {request}
Answer with a JSON array of strings only."""

TRACK_PROMPT = """A browser assistant is working on: {request}
Sub-tasks, in order:
{goals}
What it has done so far (oldest first):
{steps}
Which sub-task is the agent working on right now, judging from the most recent steps? Answer with its number, or 0 when unclear.
Then list the sub-tasks that are OFFICIALLY done. A sub-task is done only when its OUTCOME has been reached AND the
agent has moved on to a later sub-task (its number is smaller than "current"). A step that merely relates to a
sub-task never completes it, and that is not the first related one: a first visit to a page, a first read, a first
search, a scroll, collecting from it. "Read X" is done only once X has been read AND the agent has moved on.
Answer with JSON only: {{"current": number, "done": [sub-task numbers]}}"""

FINAL_TRACK_PROMPT = """A browser assistant finished working on: {request}
Sub-tasks, in order:
{goals}
What it did (oldest first):
{steps}
Its final answer to the user:
{final}
The turn is over. For each sub-task, was its outcome achieved? Mark a sub-task done when the steps or the final
answer show it was achieved: clicking a result to open, play, view or download it achieves an "open / play / find"
sub-task; a final answer that says it is now playing / now showing / done / here are the results achieves the
sub-task it describes. Only leave a sub-task out when it genuinely was not achieved — the answer says it could not
be done, or there is no evidence of it anywhere in the steps or the answer.
Answer with JSON only: {{"done": [sub-task numbers]}}"""

Ask = Callable[[str, int], Awaitable[str]]          # (prompt, max_tokens) -> model text


def _json(text: str):
    m = re.search(r"(\[.*\]|\{.*\})", text, re.S)
    return json.loads(m.group(1)) if m else None


class Milestones:
    MAX_STEPS = 12

    def __init__(self, ask: Ask, publish: Callable[[list[dict], str], None],
                 where: Callable[[], str] | None = None) -> None:
        self.ask = ask
        self.publish = publish
        self.where = where                    # the page the browser is on now; becomes the checkpoint of a finished goal
        self.reset()

    def reset(self) -> None:
        self.request = ""
        self.items: list[dict] = []
        self.steps: list[str] = []
        self._planning: asyncio.Task | None = None
        self._tracking: asyncio.Task | None = None
        self._dirty = False
        self.checkpoint: dict | None = None   # {"goal", "url"}: the page where the latest goal was reached

    # ---- the turn ----
    def start(self, request: str) -> None:
        """A new request: plan its goals in the background."""
        self.reset()
        self.request = request
        self._planning = asyncio.create_task(self._plan())

    def on_step(self, text: str, ok: bool) -> None:
        """A browser action finished. Re-check the goals in the background (coalesced: one call at a time)."""
        self.steps.append(f"{'done' if ok else 'FAILED'}: {text}")
        del self.steps[:-self.MAX_STEPS]
        if not self.items:
            return
        if self._tracking and not self._tracking.done():
            self._dirty = True
            return
        self._tracking = asyncio.create_task(self._track_loop())

    async def goals(self, timeout: float) -> list[str]:
        """The planned goals, waiting up to `timeout` seconds for the plan. [] when there is none (yet)."""
        if self._planning and not self._planning.done():
            try:
                await asyncio.wait_for(asyncio.shield(self._planning), timeout)
            except Exception:
                return []
        return [i["text"] for i in self.items]

    async def finish(self, final_answer: str) -> None:
        """The turn ended: one last check with the answer, then nothing is left looking in progress."""
        if self._planning and not self._planning.done():
            try:
                await asyncio.wait_for(self._planning, 4)
            except Exception:
                return
        if not self.items:
            return
        if self._tracking and not self._tracking.done():
            try:
                await asyncio.wait_for(self._tracking, 4)
            except Exception:
                pass
        if any(i["status"] != "done" for i in self.items):
            try:
                await asyncio.wait_for(self._track(final_answer), 6)
            except Exception as e:
                log.info("final checklist check skipped: %s", e)
        for i in self.items:
            if i["status"] != "done":
                i["status"] = "skipped"
        self._publish()

    # ---- model calls ----
    async def _plan(self) -> None:
        try:
            goals = _json(await self.ask(PLAN_PROMPT.format(request=self.request), 120))
        except Exception as e:
            log.info("checklist plan unavailable: %s", e)
            return
        goals = [str(g).strip().rstrip(".") for g in (goals or []) if str(g).strip()][:4]
        if len(goals) < 2:                             # a single quick action needs no card
            return
        self.items = [{"text": g[:60], "status": "pending"} for g in goals]
        self._advance()
        self._publish()
        if self.steps:                                 # actions already happened while we were planning
            self._tracking = asyncio.create_task(self._track_loop())

    async def _track_loop(self) -> None:
        while True:
            self._dirty = False
            try:
                await self._track()
            except Exception as e:
                log.info("checklist update skipped: %s", e)
            if not self._dirty:
                return

    async def _track(self, final_answer: str = "") -> None:
        goals = "\n".join(f"{n}. {i['text']}" for n, i in enumerate(self.items, 1))
        url = self.where() if self.where else ""        # taken before the model call, so it is the page the steps ended on
        steps = "\n".join(self.steps) or "(nothing yet)"
        if final_answer:
            # The turn is over: judge what was ACHIEVED from the steps + the answer. Clicking a
            # result to play/open/view it and "now playing" answers credit the sub-task they reach
            # (2026-12-23: a completed "play the song" struck through its last item because the
            # strict mid-run prompt under-judged it).
            out = _json(await self.ask(FINAL_TRACK_PROMPT.format(request=self.request, goals=goals,
                                                                 steps=steps, final=final_answer[:1200]), 60)) or {}
            done = {int(n) for n in (out.get("done") or []) if str(n).isdigit()}
        else:
            # Mid-run: strict — a tick needs proof the agent MOVED ON to a later sub-task
            # (2026-12-23: "Read your profile" ticked after a single read while still working through it).
            out = _json(await self.ask(TRACK_PROMPT.format(request=self.request, goals=goals,
                                                           steps=steps), 60)) or {}
            try:
                current = int(out.get("current", 0))
            except (TypeError, ValueError):
                current = 0
            if not 0 <= current <= len(self.items):
                current = 0
            done = {n for n in (int(x) for x in (out.get("done") or []) if str(x).isdigit())
                    if n < current}
        changed = False
        newly = []
        for n, item in enumerate(self.items, 1):
            if n in done and item["status"] != "done":
                item["status"] = "done"
                changed = True
                newly.append(n)
        if newly and url.startswith("http"):
            self.checkpoint = {"goal": self.items[max(newly) - 1]["text"], "url": url}
        # Goals are in order. If a later goal is done, an earlier one that never got done was bypassed (for example
        # "Read your profile" when the resume was already known): show it as skipped, not as work still in progress.
        if done:
            last = max(done)
            for n, item in enumerate(self.items, 1):
                if n < last and item["status"] in ("pending", "in_progress"):
                    item["status"] = "skipped"
                    changed = True
        if changed:
            self._advance()
            self._publish()

    # ---- card ----
    def _advance(self) -> None:
        """Exactly one goal is in progress: the first one that is neither done nor skipped."""
        current = next((i for i in self.items if i["status"] not in ("done", "skipped")), None)
        for i in self.items:
            if i["status"] == "in_progress" and i is not current:
                i["status"] = "pending"
        if current is not None:
            current["status"] = "in_progress"

    def _publish(self) -> None:
        if self.items:
            self.publish([dict(i) for i in self.items], self.request)
