"""Google ADK-based browser agent implementation.

This module implements the browser agent using Google ADK + LiteLLM + vLLM + Qwen4-35B-A3B.
It provides the full AgentRunner interface expected by modes/prometheus.py.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

# Set LITELLM_MODE before importing litellm to prevent it from loading .env
# which would set TYPESAFE_API_KEY and break tests
os.environ.setdefault("LITELLM_MODE", "PRODUCTION")

from google.adk.agents import Agent
from google.adk.models.lite_llm import LiteLlm  # noqa: F401
from voicectl.agents import site_skills
from voicectl.core.documents import DocumentError, Documents, documents_dir
from voicectl.agents.qwen_toolcalls import QwenLiteLlm, strip_markup
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.tools import FunctionTool
from google.genai import types

from voicectl.agents.browser import BrowserBackend, default_browser, sanitize_text
from voicectl.agents.playbook import Plan, Step, StepExecutor, FallbackLadder, StepFailure
from voicectl.agents.risk import JevRisk
from voicectl.core.config import Config, ROOT
from voicectl.core.events import EventBus
from voicectl.core.learnings import LearningStore
from voicectl.core.memory import Memory

log = logging.getLogger("voicectl.agents.google_adk")


# The SAME event classes the Claude runner yields: the Prometheus voice mode tells them apart with isinstance against
# voicectl.agents.runner's classes. Separate copies here (same names, different classes) made the mode ignore every
# word Qwen said, so every answer showed and spoke as empty.
from voicectl.agents.runner import Finished, TextDelta, TextEnd, TextStart  # noqa: E402
from voicectl.agents.milestones import Milestones  # noqa: E402


RISKY_WORDS = re.compile(
    r"\b(apply|submit|send|buy|purchase|pay|order|delete|publish|checkout|transfer|place bet|donate|withdraw)\b",
    re.I
)
RESET_PHRASES = {"new session", "start over", "forget that", "reset", "reset session", "start a new session"}



def asks_something(text: str) -> bool:
    """A question in the last three sentences ("...your career? Or say 'go ahead'.") means the user's turn."""
    parts = [p.strip() for p in re.findall(r"[^.?!]*[.?!]+|[^.?!]+$", (text or "").strip()) if p.strip()]
    return any(p.endswith("?") for p in parts[-3:])

class PlanGenerationError(Exception):
    """The model did not return a usable plan. Raised instead of silently
    substituting a fallback plan."""


def _strip_code_fences(text: str) -> str:
    """Remove markdown ``` fences a model may wrap its JSON in."""
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL)
    if m:
        return m.group(1).strip()
    return text


BIG_REQUEST = re.compile(r"\b(deep[- ]dive|thorough(ly)?|in[- ]depth|exhaustive(ly)?|take your time|as many as|every single|"
                         r"comprehensive(ly)?|research)\b", re.I)
ACTION_LEVELS = ("single", "multi", "extended")       # the voice mode's complexity levels that mean "do something"
NO_TOOL_NUDGE = ("You have not used any tool for this request, so nothing has happened yet. Do it now with the browser "
                 "tools, then answer. Do not describe what you would do.")


_NOTHING = {"none", "na", "n a", "nothing", "no", "nil", "nope", "all done", "everything", "none at all", "no gaps"}


def clean_not_done(text: str) -> str:
    """The model sometimes fills not_done with "None." when nothing was missed. Keep only real gaps: drop empty or
    "none"-like text and any line that says nothing."""
    keep = []
    for line in (text or "").splitlines():
        bare = re.sub(r"[^a-z ]+", " ", line.lower().lstrip("-*\u2022 ")).strip()
        bare = re.sub(r"\s+", " ", bare)
        if bare and bare not in _NOTHING:
            keep.append(line.rstrip())
    return "\n".join(keep).strip()


def _note_title(text: str, limit: int = 80) -> str:
    """A note title in one line: collapse whitespace and cut at a word
    boundary, never mid-word (E2E 2026-12-21: the fallback was the raw
    request cut through a word at 80 chars)."""
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:.-")


def _is_aggregate_note(markdown: str) -> bool:
    """A note is for SAVING results: a list of 2+ items or a 2+ row comparison
    table. A single action, single answer or single result is spoken, never
    noted (2026-12-23: "play a song on YouTube" produced a sticky note)."""
    items = len(re.findall(r"^\s*(?:[-*+]|\d{1,2}[.)])\s", markdown, re.M))
    table = len(re.findall(r"^\s*\|.*\|\s*$", markdown, re.M))
    return items >= 2 or table >= 2


class PrometheusBrowserAgent:
    """Browser agent using Google ADK and native browser backends.

    This agent uses the local Qwen model via LiteLLM and integrates with
    the project's browser backends (DevTools, Chrome, or Playwright)
    for browser automation.
    """

    # Stop the turn after this many browser actions fail in a row, so a model
    # stuck on a dead element gets a clear spoken message instead of looping
    # to the event limit.
    MAX_CONSECUTIVE_FAILURES = 3
    MAX_RECOVERIES = 2          # times one request may go back to its last checkpoint and try another way

    # A plan longer than this is over-planning (hand-off item 3: a "go to a
    # site" request produced a 14-step card with Checkout and delivery-address
    # steps). The cap is announced to the user, never silent (A6).
    MAX_PLAN_STEPS = 8

    def __init__(
        self,
        config: Config,
        bus: EventBus,
        memory: Memory,
        browser: BrowserBackend | None = None,
        learnings: LearningStore | None = None,
    ):
        self.config = config
        self.bus = bus
        self.memory = memory
        self.learnings = learnings or LearningStore.beside(memory)
        self.browser = browser or default_browser(config)

        self.checklist: list[dict[str, str]] = []
        self.complexity = ""
        self.plan_summary = ""
        self._in_plan = False
        self._card_task = ""
        self._last_failure: tuple[str, str] | None = None
        self.milestones = Milestones(self._ask_small, self._publish_milestones,
                                     where=lambda: getattr(self.browser, "last_url", "") or "")
        self._recoveries = 0                    # checkpoint retries used by the current request (at most MAX_RECOVERIES)
        self.played_media = False
        self._block_ids = 0
        self.risk = JevRisk(config.get("agent.risk.threshold", 0.6)) if JevRisk.available() and config.get("agent.risk.enabled", True) else None

        self._runner: Runner | None = None
        self._session_id: str | None = None
        self._session_row: int | None = None
        self._recap_session: int | None = None
        self._approval: asyncio.Future[bool] | None = None
        self._current_task: asyncio.Task | None = None  # Track in-flight turn for cancellation
        self._denied_actions: set[str] = set()  # Remember denied actions for the current turn
        self._approved_actions: set[str] = set()  # Remember approved actions for the current turn
        self._consecutive_failures: int = 0  # Failed browser actions in a row (loop guard)
        self._last_action: str | None = None   # the previous action and its page (see _same_as_last)
        self._last_page: str | None = None
        self._repeats = 0
        self._seen: dict[str, int] = {}       # actions taken this request -> times (see _same_as_last)
        self._steps_used = 0
        self._browser_started_at: float | None = None
        self._big_request = False
        self._asked_user = False              # the last answer was a question to the user (see stream_turn)
        self._pending_question = ""           # a question the app asked before running the agent (_question_first)
        self._asked_skills: set[str] = set()  # skills whose questions were asked this session
        self.documents = Documents(documents_dir(memory), memory)   # files the user gave Prometheus (core/documents.py)
        self.site_skills = site_skills.load()     # prompts/sites/*.md, added only where they apply
        self._skills_given: set[str] = set()       # per session: each site's notes are given once
        self._current_plan: Plan | None = None  # Current plan being executed
        self.timeline = None
        self.mode_name = "agent"
        self.task = ""
        self.last_step = ""
        self.last_plan: list[str] = []
        # Hand-off 1f: the finish tool publishes the sticky note itself and
        # sets note_published so modes/prometheus.py skips its automatic
        # note (there is never a second one). Both reset at the start of
        # every stream_turn.
        self.note_published = False
        self._finish_summary = ""
        # The newest note on screen ({id, title, markdown}). Kept across turns so a follow-up on the same task can
        # update it in place instead of opening a second note.
        self._last_note: dict[str, str] | None = None
        self._dead_ends: list[tuple[str, str, str]] = []

        self._setup_litellm()

    def _llm_endpoint(self) -> tuple[str, str]:
        """vLLM endpoint from config; defaults to the local server.

        Keeps api_base/api_key out of the code so they can be pointed
        somewhere else via agent.adk.api_base / agent.adk.api_key.
        """
        return (
            self.config.get("agent.adk.api_base", "http://localhost:8000/v1"),
            self.config.get("agent.adk.api_key", "not-needed"),
        )

    def _setup_litellm(self) -> None:
        """Configure LiteLLM to use the local vLLM endpoint."""
        import litellm

        model_name = self.config.get("agent.adk.model", "Qwen4-35B-A3B")
        api_base, api_key = self._llm_endpoint()
        litellm.model_list = [
            {
                "model_name": model_name,
                "litellm_params": {
                    "model": f"openai/{model_name}",
                    "api_base": api_base,
                    "api_key": api_key,
                    "temperature": 0,
                    "max_tokens": 4096,
                },
            }
        ]
        log.info("LiteLLM configured for model: %s", model_name)

    @property
    def pending_approval(self) -> bool:
        return self._approval is not None and not self._approval.done()

    def status(self) -> str:
        page = f" Browser is on: {self.browser.last_title or self.browser.last_url}." if self.browser.last_url else ""
        if self.task:
            step = f" Latest step: {self.last_step}." if self.last_step else ""
            if self.checklist:
                done = sum(1 for i in self.checklist if i["status"] == "done")
                step += f" Checklist: {done} of {len(self.checklist)} done."
            return f"Working on: {self.task}.{step}{page}"
        return f"Idle.{page}"

    def respond_approval(self, approved: bool) -> None:
        if self._approval and not self._approval.done():
            self._approval.set_result(bool(approved))

    def _fail_step(self, step_text: str, exc: Exception) -> str:
        """Publish a failed step and return the error as the tool's result.

        Returning instead of raising is deliberate: Google ADK treats an
        exception raised inside a tool as fatal for the node, so the model
        never sees the error and the whole turn dies. Handing the failure back
        as the tool result lets the model re-read the page and retry. The
        failed step is still published to the card and counted for the
        consecutive-failure loop guard.
        """
        log.warning("Step failed: %s: %s", step_text, exc)
        self.last_step = step_text
        self._last_failure = (step_text, str(exc))
        self._consecutive_failures += 1
        self._step(step_text, "failed")
        if "SETUP NEEDED" in str(exc):
            # Chrome/macOS setup the user must do by hand. The Chrome backend's text asks the model to call
            # chrome_setup, which this agent does not have, so hand the model the user's steps instead.
            return f"Failed: {self._say_failure(step_text, str(exc))} Tell the user exactly this in one sentence. You cannot change this setting yourself, so do not offer to."
        return f"Failed: {exc}"

    # ---- checklist card ----
    MAX_CARD_ITEMS = 12

    @staticmethod
    def _site(url: str) -> str:
        """https://www.simplyrecipes.com/recipes/x -> simplyrecipes.com (what a person would call the page)."""
        return re.sub(r"^https?://(www\.)?", "", url.strip()).split("/")[0] or url

    @staticmethod
    def _with_find_hint(text: str, page: str) -> str:
        """After a find, say which clickable element holds the text, so the model acts on it instead of finding again
        (2026-12-21: it found a job title three times, never clicked or opened it, and gave up)."""
        head, sep, tail = page.partition("\nELEMENTS:\n")
        if not sep:
            return page
        want = " ".join(text.lower().split())
        hits = [ln for ln in tail.splitlines() if want in " ".join(ln.lower().split())][:3]
        if hits:
            return ("The text is in these clickable elements. Click the index, or for a link use browser_goto on it. "
                    "Do not find it again:\n" + "\n".join(hits) + "\n\n" + page)
        return ("The text is on the page but is not in the clickable ELEMENTS list. Do not find it again: scroll a little "
                "so its link appears, or open the page you need another way.\n\n" + page)

    def _same_as_last(self, action: str, page: str) -> str:
        """Tell the model when it repeats the action it just took and the page came back the same: on 2026-12-20 it
        ran the same find three times in a row. Scrolls are exempt (scrolling again moves on)."""
        # Counted over the whole request, not only back to back: on 2026-12-21 it alternated two finds (A, B, A, B).
        self._seen[action] = self._seen.get(action, 0) + 1
        repeat = self._seen[action] > 1
        self._repeats = self._seen[action] - 1
        self._last_action, self._last_page = action, page
        if self._repeats >= 2:
            # Ignored the note below and did it a third time (2026-12-20: the same find, three times).
            raise RuntimeError("You have now done exactly this three times. Stop repeating it: use what the page "
                               "already shows, try a different action, or give the final answer.")
        page = self._with_site_notes(page)
        if repeat:
            return ("Note: you already did exactly this earlier in this request. Do not repeat it: "
                    "use what you already have, try something different, or give the final answer.\n\n" + page)
        return page

    def _question_first(self, text: str) -> str:
        """What to ask before starting, when a skill for this request needs things only the user knows (jobs: dream
        companies, career goals, a resume). Asked once per session per skill.
        Nothing saved yet: the skill's own question. Some or all saved: show what is saved and ask whether it still
        holds, so the user confirms or changes it instead of giving the same answers again."""
        facts = self.memory.facts()
        resumes = sorted((d for d in self.documents.list() if d.kind == "resume"), key=lambda d: d.added)
        for k in site_skills.for_request(text, self.site_skills):
            if not k.ask or k.name in self._asked_skills:
                continue
            self._asked_skills.add(k.name)
            known, missing = [], []
            for need in k.needs:
                if need == "resume":
                    if resumes:
                        known.append(f"your resume ({resumes[-1].title}, added "
                                     f"{time.strftime('%-d %b', time.localtime(resumes[-1].added))})")
                    elif facts.get("resume_summary"):
                        known.append("your resume")
                    else:
                        missing.append("resume")
                elif facts.get(need):
                    known.append(f"{need.replace('_', ' ')}: {facts[need]}")
                else:
                    missing.append(need)
            if not known:
                return k.ask
            have = "; ".join(known)
            if not missing:
                return (f"Same as before? I have {have}. Say \"yes\" to go ahead, or tell me what changed "
                        f"(add a new resume with the paperclip to replace it).")
            ask_for = ", ".join("a resume (add it with the paperclip)" if m == "resume" else m.replace("_", " ") for m in missing)
            return (f"From before, I have {have}. Is that still right? And could you tell me {ask_for}? "
                    f"Or say \"go ahead\" to use what I have.")
        return ""

    def _with_site_notes(self, page: str) -> str:
        """The first time the agent lands on a site with a skill file this session, its notes follow the page."""
        skill = site_skills.for_url(getattr(self.browser, "last_url", ""), self.site_skills)
        if not skill or skill.name in self._skills_given:
            return page
        self._skills_given.add(skill.name)
        return f"{page}\n\n{skill.text()}"

    def _skills_for_request(self, text: str) -> str:
        """Notes for the sites the request names, given up front so the first step can already use them."""
        new = [k for k in site_skills.for_request(text, self.site_skills) if k.name not in self._skills_given]
        self._skills_given.update(k.name for k in new)
        return "\n\n".join(k.text() for k in new)

    @staticmethod
    def _place(url: str) -> str:
        """Where a goto lands, as a person would say it: the site plus the first part of the path, so two visits to
        one site read differently ("linkedin.com/in/me", "linkedin.com/jobs/search"), and a search shows its words."""
        site = PrometheusBrowserAgent._site(url)
        rest = re.sub(r"^https?://", "", url.strip())
        path = ("/" + rest.split("/", 1)[1] if "/" in rest else "").split("#")[0]
        path, _, query = path.partition("?")
        words = re.search(r"(?:^|&)(?:q|query|keywords|search_query|k|term)=([^&]+)", query)
        if words:
            from urllib.parse import unquote_plus
            return f"search:{site}:{unquote_plus(words.group(1))[:40]}"
        segs = [x for x in path.split("/") if len(x) > 1 and not x.isdigit()]   # skip codes like /u/0/
        if len(segs) > 2:
            segs = [segs[0], "…", segs[-1]]               # /in/name/details/experience -> in/…/experience
        if segs and len("/".join(segs)) <= 40 and not re.search(r"\d{5,}", "/".join(segs)):
            return f"{site}/{'/'.join(segs)}"
        return site

    @staticmethod
    def _card_label(step_text: str) -> str:
        """How a direct tool step reads on the checklist card ("" = not shown)."""
        verb, _, rest = step_text.partition(": ")
        if verb == "goto":
            place = PrometheusBrowserAgent._place(rest)
            if place.startswith("search:"):
                _, site, words = place.split(":", 2)
                return f"Search {site} for '{words}'"
            return f"Go to {place}"
        if verb == "find":
            return f"Find '{rest[:40]}' on the page"
        if verb == "click":
            what = re.sub(r"^(click|tap|press)\s+(on\s+)?(the\s+)?", "", rest.strip(), flags=re.I)
            return f"Click {what[:60]}"
        if verb == "type":
            return f"Type '{rest[:40]}'"
        if verb == "scroll":
            return f"Scroll {rest}"
        if step_text in ("go back", "go forward"):
            return step_text.capitalize()
        return ""                                      # read page / screenshot: housekeeping, not shown

    def _publish_checklist(self) -> None:
        # Snapshot copies: the bus keeps data by reference and items change in place.
        self.bus.publish("checklist", items=[dict(i) for i in self.checklist],
                         summary=self.plan_summary or (f"Working on: {self._card_task or self.task}" if (self._card_task or self.task) else ""))

    def _step(self, step_text: str, status: str) -> None:
        """Publish a browser action (in_progress | done | failed) for the widget's "now doing" line, and let the
        checklist tracker know.

        The checklist card shows the plan's goals (agents/milestones.py), never individual actions. The "now doing"
        line shows real actions in plain words ("Go to linkedin.com", "Click Jobs"); reads, scrolls and screenshots
        are housekeeping and are not shown, unless they fail."""
        label = self._card_label(step_text)
        if status == "failed":
            self.bus.publish("step", text=label or step_text, done=False, failed=True)
        elif label and not step_text.startswith("scroll"):
            self.bus.publish("step", text=label, done=status == "done")
        if status != "in_progress" and not self._in_plan:
            # The tracker needs the detail ("goto: https://www.linkedin.com/jobs/search/?keywords=VP+AI&location=New+York",
            # the page it landed on), not just "Go to linkedin.com", to tell which goal a step finished.
            page = f" -> now on: {self.browser.last_title[:80]}" if status == "done" and getattr(self.browser, "last_title", "") else ""
            self.milestones.on_step(f"{step_text[:160]}{page}", status == "done")

    def _close_plan(self) -> None:
        """A plan stopped early: its unfinished items are skipped, not left looking like work in progress."""
        changed = False
        for item in self.checklist:
            if item["status"] in ("pending", "in_progress"):
                item["status"] = "skipped"
                changed = True
        if changed:
            self._publish_checklist()

    @staticmethod
    def _say_failure(step_text: str, error: str) -> str:
        """A failed step in words for the user (the tool error itself is written for the model)."""
        if "Allow JavaScript from Apple Events" in error:
            return ("Chrome needs one setting first: in Chrome, open View, then Developer, and turn on "
                    "'Allow JavaScript from Apple Events'. Then ask me again.")
        if "Privacy & Security > Automation" in error:
            return ("macOS hasn't let me control Chrome yet: in System Settings, Privacy & Security, Automation, "
                    "switch on Google Chrome under Voice Control. Then ask me again.")
        what = PrometheusBrowserAgent._card_label(step_text) or step_text
        return f"I couldn't {what[0].lower() + what[1:]}: {error.split(';')[0].rstrip('.')}."

    def _failure_cap_reached(self) -> bool:
        """True when browser actions have failed too many times in a row."""
        return self._consecutive_failures >= self.MAX_CONSECUTIVE_FAILURES

    def _create_tools(self) -> list[FunctionTool]:
        """Create ADK FunctionTools for browser actions."""

        async def plan(goal: str) -> str:
            """Generate a step-by-step plan for the task and execute it."""
            self.bus.publish("state", state="thinking")

            # Create a plan by calling the model. If the model output cannot
            # be parsed, fail loudly: no checklist, no browser calls.
            try:
                plan_result = await self._generate_plan(goal)
            except Exception as e:
                log.error("Plan generation failed: %s", e)
                self.bus.publish("error", message=f"Could not create a plan: {e}")
                return f"I could not create a plan for that task: {e}"

            # Emit checklist event with the plan items
            self._emit_checklist(plan_result)

            # Create approval callback that checks risky actions
            async def check_step_approval(step) -> bool:
                """Check if a step requires approval and ask the user."""
                # Build a description for the approval prompt. A type step
                # with submit must say "submit" so RISKY_WORDS catches it.
                if step.action.lower() == "click":
                    description = f"Click '{step.target}'"
                elif step.action.lower() == "type":
                    description = f"Type '{step.value[:50]}' into '{step.target}'"
                    if step.submit:
                        description += " and submit"
                else:
                    description = f"{step.action}: {step.target or step.value}"

                # One key per distinct step: denying one risky action must
                # not silence a different risky action in the same turn.
                action_key = f"plan:{step.action}:{step.target}:{step.value}:{step.submit}"

                # Use the existing _check_approval method
                return await self._check_approval(
                    f"plan_{step.action}",
                    {"description": description, "action_key": action_key},
                )

            # Execute the plan. The fallback ladder re-reads and re-finds
            # failed steps; every click or type it performs goes through the
            # same approval callback.
            ladder = FallbackLadder(self.browser,
                                    approval_callback=check_step_approval)

            def update_checklist_status(index: int, status: str) -> None:
                """Keep the checklist card in sync as each step runs."""
                if 0 <= index < len(self.checklist):
                    self.checklist[index]["status"] = status
                    self.bus.publish("checklist",
                                     items=[dict(item) for item in self.checklist],
                                     summary=self.plan_summary)

            executor = StepExecutor(self.browser, self.bus,
                                    approval_callback=check_step_approval,
                                    ladder=ladder)
            # A non-optional step failure is raised by StepExecutor.run. Catch
            # it here and return a message: letting it escape would make ADK
            # treat the whole turn as fatal (hand-off item 1a/1).
            # The widget's state stays as it is: only stream_turn goes idle, at the end of the turn. The model
            # usually carries on after a plan, so idle here showed "idle" during real work (hand-off item 1d).
            self._in_plan = True
            try:
                step_results = await executor.run(plan_result,
                                                  status_callback=update_checklist_status)
            except StepFailure as e:
                log.error("Plan step failed: %s", e)
                self.bus.publish("error", message=f"Plan step failed: {e}")
                return (f"Failed: {e}. I can re-read the page or try a "
                        f"different approach.")
            except Exception as e:
                log.error("Plan execution error: %s", e)
                self.bus.publish("error", message=f"Plan execution error: {e}")
                return f"Failed: {e}"
            finally:
                self._in_plan = False
                self._close_plan()

            # Build summary
            summary_lines = []
            for i, result in enumerate(step_results):
                if result.ok:
                    summary_lines.append(f"✓ Step {i+1}: {result.step.action}")
                else:
                    summary_lines.append(f"✗ Step {i+1}: {result.step.action} - {result.detail}")

            return "\n".join(summary_lines)

        async def browser_goto(url: str) -> str:
            """Navigate to a URL and return page text."""
            step_text = f"goto: {url}"
            self._step(step_text, "in_progress")
            self.bus.publish("state", state="acting")
            try:
                result = self._same_as_last(f"goto {url}", await self.browser.goto(url))
                self._consecutive_failures = 0
                self._step(step_text, "done")
                return result
            except Exception as e:
                return self._fail_step(step_text, e)

        async def browser_read() -> str:
            """Read current page text and elements."""
            step_text = "read page"
            self._step(step_text, "in_progress")
            try:
                result = await self.browser.read()
                self._consecutive_failures = 0
                self._step(step_text, "done")
                return result
            except Exception as e:
                return self._fail_step(step_text, e)

        async def browser_click(index: int, description: str) -> str:
            """Click an element by index. Checks for risky actions and asks for approval if needed."""
            step_text = f"click: {description}"
            self._step(step_text, "in_progress")
            self.bus.publish("state", state="acting")
            # Check if this is a risky click. Pass the index so the approval
            # key is element-specific: denying/approving one element must not
            # auto-decide a different element later in the same turn.
            if not await self._check_approval("browser_click", {"description": description, "index": index}):
                self._step(step_text, "failed")
                return f"Action not approved: {description}"
            try:
                result = self._same_as_last(f"click {index} {getattr(self.browser, 'last_url', '')}", await self.browser.click(index))
                self._consecutive_failures = 0
                self._step(step_text, "done")
                return result
            except Exception as e:
                return self._fail_step(step_text, e)

        async def browser_type(index: int, text: str, submit: bool = False) -> str:
            """Type text into an input. Checks for risky actions and asks for approval if needed."""
            step_text = f"type: {text[:50]}"
            self._step(step_text, "in_progress")
            self.bus.publish("state", state="acting")
            # Check if this is a risky type action (especially if submit=True)
            blob = f"{text} {'submit' if submit else ''}"
            if not await self._check_approval("browser_type", {"text": blob}):
                self._step(step_text, "failed")
                return f"Action not approved: type {text[:50]}"
            try:
                result = await self.browser.type(index, text, submit)
                self._consecutive_failures = 0
                self._step(step_text, "done")
                return result
            except Exception as e:
                return self._fail_step(step_text, e)

        async def browser_scroll(direction: str, amount: float = 1.0) -> str:
            """Scroll the page."""
            step_text = f"scroll: {direction}"
            self._step(step_text, "in_progress")
            try:
                result = await self.browser.scroll(direction, amount)
                self._consecutive_failures = 0
                self._step(step_text, "done")
                return result
            except Exception as e:
                return self._fail_step(step_text, e)

        async def browser_find(text: str) -> str:
            """Jump to where a word or short phrase appears on the current page (like Cmd+F), e.g. "Ingredients",
            "Experience", "Price". Much faster than scrolling on long pages. Returns the page from that point."""
            step_text = f"find: {text}"
            self._step(step_text, "in_progress")
            try:
                if not hasattr(self.browser, "find"):
                    raise LookupError("Find is not available in this browser; scroll instead.")
                result = self._same_as_last(f"find {text} {getattr(self.browser, 'last_url', '')}", await self.browser.find(text))
                self._consecutive_failures = 0
                self._step(step_text, "done")
                return self._with_find_hint(text, result)
            except Exception as e:
                return self._fail_step(step_text, e)

        async def remember(key: str, value: str) -> str:
            """Save something the user told you about themselves so you never ask again (for example key
            "dream_companies", value "Google, OpenAI"). Use short snake_case keys."""
            key = re.sub(r"[^a-z0-9_]+", "_", key.lower()).strip("_")[:40]
            if not key or not value.strip():
                return "Failed: key and value are both needed."
            self.memory.remember(key, value.strip()[:500])
            return f"Saved {key}."

        async def read_document(name: str) -> str:
            """Read the full text of a document the user gave you (their resume, notes, a brief), by the name listed
            under "Documents the user gave you", or "resume"."""
            try:
                return self.documents.read(name)
            except DocumentError as e:
                return f"Failed: {e}"

        async def browser_back() -> str:
            """Go back in history."""
            step_text = "go back"
            self._step(step_text, "in_progress")
            try:
                result = await self.browser.back()
                self._consecutive_failures = 0
                self._step(step_text, "done")
                return result
            except Exception as e:
                return self._fail_step(step_text, e)

        async def browser_forward() -> str:
            """Go forward in history."""
            step_text = "go forward"
            self._step(step_text, "in_progress")
            try:
                result = await self.browser.forward()
                self._consecutive_failures = 0
                self._step(step_text, "done")
                return result
            except Exception as e:
                return self._fail_step(step_text, e)

        async def browser_screenshot() -> bytes:
            """Take a screenshot."""
            step_text = "screenshot"
            self._step(step_text, "in_progress")
            try:
                result = await self.browser.screenshot()
                self._consecutive_failures = 0
                self._step(step_text, "done")
                return result[0] if result else b""
            except Exception as e:
                # Returns bytes, so unlike the text tools it cannot return a
                # "Failed:" string; mark the step failed and count it instead.
                log.warning("Step failed: %s: %s", step_text, e)
                self.last_step = step_text
                self._consecutive_failures += 1
                self._step(step_text, "failed")
                return b""

        async def finish(summary: str, title: str = "", details_markdown: str = "", not_done: str = "",
                         update_previous_note: bool = False) -> str:
            """Publish the finished task's results as a sticky note. Call this ONCE at the end of a task that produced
            a LIST of results to save (top 5/10 matches, a comparison, recipes, products) — a note is a list of 2+
            items or a table. Plain chat answers, single actions and single results do not use it: answer in one
            sentence. Set update_previous_note=true only when this request is a small change or addition to the SAME
            task as your previous note (add details, remove or reorder items); then details_markdown must be the
            COMPLETE updated note. Leave not_done empty unless something asked for was not achieved."""
            self._finish_summary = summary.strip()
            markdown = details_markdown.strip()
            # A note is for saving results: 2+ items or a table. Updating an existing note is always allowed.
            updating = bool(update_previous_note and self._last_note)
            if not markdown or (not updating and not _is_aggregate_note(markdown)):
                # Nothing worth saving on a note: the summary alone is the answer.
                return ("Nothing to publish on a note. End the turn and say "
                        "the summary to the user.")
            gaps = clean_not_done(not_done)
            if gaps:
                section = "## Not done\n" + gaps
                markdown = f"{markdown}\n\n{section}" if markdown else section
            previous = self._last_note if update_previous_note else None
            note_title = _note_title(title.strip() or (previous or {}).get("title")
                                     or self._card_task or self.task or "Result")
            note_id = previous["id"] if previous else uuid.uuid4().hex
            self._last_note = {"id": note_id, "title": note_title, "markdown": markdown}
            self.bus.publish("note", title=note_title, markdown=markdown, id=note_id)
            self.note_published = True
            return ("Note updated. End the turn now; do not repeat the note's content." if previous else
                    "Note published. End the turn now; do not repeat the "
                    "note's content.")

        return [
            FunctionTool(func=plan),
            FunctionTool(func=browser_goto),
            FunctionTool(func=browser_read),
            FunctionTool(func=browser_click),
            FunctionTool(func=browser_type),
            FunctionTool(func=browser_scroll),
            FunctionTool(func=browser_find),
            FunctionTool(func=read_document),
            FunctionTool(func=remember),
            FunctionTool(func=browser_back),
            FunctionTool(func=browser_forward),
            FunctionTool(func=browser_screenshot),
            FunctionTool(func=finish),
        ]

    async def _create_agent(self) -> Agent:
        """Create the ADK agent with browser tools."""
        model_name = self.config.get("agent.adk.model", "Qwen4-35B-A3B")
        api_base, api_key = self._llm_endpoint()
        llm_model = QwenLiteLlm(
            model=f"openai/{model_name}",
            api_base=api_base,
            api_key=api_key,
            temperature=0,
            max_tokens=4096,
            # Disable thinking/reasoning to prevent leakage into final answer
            reasoning_effort="none",
        )

        tools = self._create_tools()

        agent = Agent(
            name="prometheus_browser_agent",
            model=llm_model,
            description="Browser automation agent using local Qwen model",
            # A callable, so it is rebuilt each turn (fresh facts) and ADK does not treat {braces} in it as
            # session-state placeholders. It used to be a fixed 4-line string that never reached prompts/.
            instruction=lambda _ctx: self._qwen_instruction(),
            # The plan tool writes a rigid step list before seeing any page ("Type into 'q'", "Click 'Google
            # Search'") and its steps failed on real sites; the model browses step by step instead. Opt back in
            # with agent.adk.plan_tool: true.
            tools=[t for t in tools if t.func.__name__ != "plan" or self.config.get("agent.adk.plan_tool", False)],
            before_tool_callback=self._budget_gate,
            after_tool_callback=self._budget_note,
        )

        return agent

    # ---- step + time budget: a request may not wander on and on ----
    # On 2026-12-21 "get all the relevant positions for my profile" opened ten job postings one by one until the
    # 50-event hard stop. On 2026-12-23 a LinkedIn job-match run was cut off mid-task at the old 15-step default
    # and the note came back incomplete. Per request, whichever runs out first forces the answer: small = 25
    # browser steps / 5 minutes, big = 40 steps / 10 minutes (agent.adk.max_steps / max_browser_seconds and the
    # *_large keys). The model is told when 3 steps or 1 minute are left.
    def _max_steps(self) -> int:
        if self._big_request:
            return int(self.config.get("agent.adk.max_steps_large", 40) or 40)
        return int(self.config.get("agent.adk.max_steps", 25) or 25)

    def _max_browser_seconds(self) -> int:
        if self._big_request:
            return int(self.config.get("agent.adk.max_browser_seconds_large", 600) or 600)
        return int(self.config.get("agent.adk.max_browser_seconds", 300) or 300)

    @staticmethod
    def _is_big_request(text: str, complexity: str) -> bool:
        """The user asks for a large job in so many words ("deep dive", "be thorough", "find 20 jobs"), or the
        router rated it extended. Everything else stays small: the user says they will ask when they want more."""
        if complexity == "extended" or BIG_REQUEST.search(text):
            return True
        return any(int(n) > 5 for n in re.findall(r"\b(\d{1,3})\b", text))

    def _budget_scope(self, answering: bool, text: str) -> str:
        """The request the budget is judged on. A "yes" answer must not shrink
        the original request ("find me 20 jobs") back to the small budget."""
        return f"{self._card_task} {text}" if answering and self._card_task else text

    def _budget_gate(self, tool, args, tool_context):
        if not tool.name.startswith("browser_"):
            return None
        if self._browser_started_at is None:
            self._browser_started_at = time.monotonic()
        elapsed = time.monotonic() - self._browser_started_at
        if elapsed > self._max_browser_seconds():
            log.info("browser-time budget (%d s) used up; asking for the answer",
                     self._max_browser_seconds())
            return {"result": ("Not done: this request has used up its browser time. Do not call any more browser "
                               "tools. Give the final answer now from what you already have (with finish when you "
                               "have results), and list what you did not get to as not done.")}
        self._steps_used += 1
        if self._steps_used > self._max_steps():
            log.info("step budget (%d) used up; asking for the answer", self._max_steps())
            return {"result": (f"Not done: the step limit for one request ({self._max_steps()} browser steps) is used "
                               "up. Do not call any more browser tools. Give the final answer now from what you already "
                               "have (with finish when you have results), and list what you did not get to as not done.")}
        return None

    def _budget_note(self, tool, args, tool_context, tool_response):
        if not tool.name.startswith("browser_") or not isinstance(tool_response, dict):
            return None
        notes = ""
        left = self._max_steps() - self._steps_used
        if 0 < left <= 3:
            notes += (f"(Only {left} browser step{'s' if left > 1 else ''} left "
                      f"for this request: finish up.)")
        if self._browser_started_at is not None:
            secs_left = self._max_browser_seconds() - (time.monotonic() - self._browser_started_at)
            if 0 < secs_left <= 60:
                notes += f" (About {int(secs_left)}s of browser time left.)"
        if notes:
            r = dict(tool_response)
            r["result"] = f"{r.get('result', '')}\n\n{notes}"
            return r
        return None

    async def _ensure_session(self) -> tuple[Runner, str]:
        """Ensure we have an active runner and session."""
        if self._runner is None:
            agent = await self._create_agent()
            session_service = InMemorySessionService()
            self._runner = Runner(
                app_name="prometheus",
                agent=agent,
                session_service=session_service,
            )

        if self._session_id is None:
            self._session_id = f"session_{int(time.time())}"
            await self._runner.session_service.create_session(
                app_name="prometheus",
                user_id="user",
                session_id=self._session_id,
            )

        return self._runner, self._session_id

    async def end_session(self) -> None:
        """End the current session."""
        last = self.memory.latest_session()
        self._recap_session = last["id"] if last else None
        self.memory.end_sessions()
        self._runner = None
        self._session_id = None
        self._session_row = None
        self._skills_given.clear()
        self._asked_skills.clear()
        self._dead_ends.clear()
        self._last_note = None

    def _recap(self) -> str:
        """A compact memory of the previous conversation."""
        n = int(self.config.get("agent.recap_turns", 12))
        if n <= 0:
            return ""
        lines = [f"- You asked: {u[:200]} | I said: {a[:300]}" for u, a in self.memory.recent_turns(n)]
        return "\n".join(lines)

    async def _generate_plan(self, goal: str) -> Plan:
        """Generate a step-by-step plan for the goal using the model."""
        # Build a prompt asking the model to create a plan. The "expect" field
        # is checked as an exact substring of the page text, so the model must
        # use a short literal (or ""), never a page description (hand-off item
        # 1: a descriptive expect can never match and failed every step).
        prompt = f"""Create a step-by-step plan for this task: {goal}

Return a JSON object with:
{{
  "goal": "the goal",
  "steps": [
    {{"action": "goto", "value": "URL", "expect": "LITERAL or empty"}},
    {{"action": "click", "target": "element text", "expect": "LITERAL or empty"}},
    {{"action": "type", "target": "element text", "value": "text to type", "expect": "LITERAL or empty"}},
    {{"action": "scroll", "value": "down or up", "expect": ""}},
    {{"action": "read", "expect": ""}}
  ]
}}

RULES for "target" — the element to click or type into:
- Use the element's VISIBLE TEXT exactly as it appears in the page's ELEMENTS list: its label, placeholder or button text (for example "Search", "Jobs", "Sign in").
- NEVER use a name attribute, an id or a CSS selector. "q", "#searchInput" and "input[name=q]" are never valid targets and will fail the step.
- If you cannot know the visible text, do not guess: plan a "read" step instead.

RULES for scope:
- Plan ONLY the steps the user asked for. A request to "go to a site" or "find recipes" never includes checkout, add-to-cart, payment or delivery-address steps.
- An ordering or purchase plan stops at the first step that needs the user's approval: that step is the LAST step. Never plan confirmation, payment or address steps after it.
- At most 8 steps. If the task needs more, plan the first phase only.

RULES for "expect" — it is checked as an EXACT, case-insensitive SUBSTRING of the page text:
- Use ONE OR TWO WORDS that literally appear on the page. For goto, the site name (e.g. "Google").
- NEVER describe the page. A sentence like "Google search page with a search bar" never appears verbatim on a page and will fail the step.
- If you cannot know the exact text, use an empty string "".

Only return the JSON, no explanation."""

        # Call the model to generate the plan. Thinking is disabled (like the
        # main call) so reasoning text cannot leak into the JSON.
        import litellm
        api_base, api_key = self._llm_endpoint()
        response = await litellm.acompletion(
            model=f"openai/{self.config.get('agent.adk.model', 'Qwen4-35B-A3B')}",
            messages=[{"role": "user", "content": prompt}],
            api_base=api_base,
            api_key=api_key,
            temperature=0,
            reasoning_effort="none",
        )

        # Parse the response into a Plan object. On any parsing problem, fail
        # loudly with PlanGenerationError; never substitute a silent fallback
        # plan (a broken plan must not look like a completed task).
        import json
        content = response.choices[0].message.content if response.choices else None
        if not content:
            raise PlanGenerationError("Empty response from model")
        text = _strip_code_fences(content)
        try:
            plan_data = json.loads(text)
        except json.JSONDecodeError as e:
            raise PlanGenerationError(
                f"Model did not return valid JSON: {e}") from e
        if not isinstance(plan_data, dict) or "steps" not in plan_data:
            raise PlanGenerationError(
                f"Model response is not a plan object: {text[:100]!r}")
        plan = Plan(goal=plan_data.get("goal", goal))
        for step_data in plan_data["steps"]:
            if not isinstance(step_data, dict) or "action" not in step_data:
                raise PlanGenerationError(
                    f"Plan step missing 'action': {step_data!r}")
            plan.add(
                action=step_data["action"],
                target=step_data.get("target", ""),
                value=step_data.get("value", ""),
                expect=step_data.get("expect", ""),
                submit=step_data.get("submit", False),
                optional=step_data.get("optional", False),
            )
        # Over-planning guard (hand-off item 3): a 14-step card for "go to a
        # site" is never what the user asked for. Keep the first phase, and
        # say so instead of truncating silently.
        if len(plan.steps) > self.MAX_PLAN_STEPS:
            log.warning("Model planned %d steps for %r; capping at %d",
                        len(plan.steps), goal, self.MAX_PLAN_STEPS)
            plan.steps = plan.steps[:self.MAX_PLAN_STEPS]
            self.bus.publish(
                "notice",
                text=f"That task needed more steps than I planned, so I'll do "
                     f"the first {self.MAX_PLAN_STEPS} and check back with you.")
        return plan

    def _emit_checklist(self, plan: Plan) -> None:
        """Emit a checklist event from a Plan object."""
        if not plan.steps:
            return
        
        items = []
        for step in plan.steps:
            # Build description for the step
            if step.action == "goto":
                desc = f"Go to {self._site(step.value)}"
            elif step.action == "click":
                desc = f"Click '{step.target}'"
            elif step.action == "type":
                desc = f"Type '{step.value[:30]}' into '{step.target}'"
            elif step.action == "scroll":
                desc = f"Scroll {step.value}"
            else:
                desc = step.action
            
            items.append({
                "text": desc,
                "status": "pending"
            })
        
        self.checklist = items
        self.plan_summary = f"Plan for: {plan.goal}"
        # Publish a snapshot: the bus stores data by reference, and later
        # per-step updates mutate self.checklist in place, so every event
        # must get its own copies or old events would show new statuses.
        self.bus.publish("checklist",
                         items=[dict(item) for item in items],
                         summary=self.plan_summary)

    async def _ask_small(self, prompt: str, max_tokens: int) -> str:
        """One short call to the same local model, for the checklist (runs beside the agent's own calls)."""
        import litellm
        api_base, api_key = self._llm_endpoint()
        r = await litellm.acompletion(
            model=f"openai/{self.config.get('agent.adk.model', 'Qwen4-35B-A3B')}",
            messages=[{"role": "user", "content": prompt}], api_base=api_base, api_key=api_key,
            temperature=0, max_tokens=max_tokens, reasoning_effort="none", timeout=20)
        return r.choices[0].message.content or ""

    def _publish_milestones(self, items: list[dict], request: str) -> None:
        self.checklist = items
        self.bus.publish("checklist", items=items, summary=f"Working on: {self._card_task or request}")   # the user's words, not the planner's

    def _qwen_instruction(self) -> str:
        """The Qwen agent's instructions: how to browse with these tools, site tips, the answer format, and what we
        know about the user."""
        base = (ROOT / "prompts" / "qwen_agent_prompt.txt").read_text()
        try:
            facts = "\n".join(f"- {k}: {v}" for k, v in self.memory.facts().items())
        except Exception:
            facts = ""
        about = f"\n\nWhat you know about the user\n{facts}" if facts else ""
        try:
            docs = self.documents.describe()
        except Exception:
            docs = ""
        note = self._last_note
        prev = (f"\n\nYour previous note (still on the user's screen): \"{note['title']}\"\n{note['markdown'][:6000]}\n"
                "If the new request is a small change or addition to this same task, call finish with "
                "update_previous_note=true and details_markdown = the COMPLETE updated note (keep what is still right, "
                "add or change only what was asked). If it is a different task, leave update_previous_note false.") if note else ""
        return base + about + (f"\n\n{docs}" if docs else "") + prev

    def _system_prompt(self) -> str:
        base = (ROOT / "prompts" / "agent_prompt.txt").read_text()
        paths = ", ".join(self.config.get("agent.context_paths", []))
        facts = "\n".join(f"- {k}: {v}" for k, v in self.memory.facts().items()) or "(none yet)"
        recap = self._recap()
        earlier = (
            f"\n\n<EarlierConversation>\nThis is what you and the user were doing before this fresh start. "
            f"Use it if they refer back to it (\"what were we doing\", \"continue\"); do not recite it unprompted.\n"
            f"{recap}\n</EarlierConversation>"
        ) if recap else ""
        return f"{base}\n\nLocal context folders: {paths}\n\n<Facts>\n{facts}\n</Facts>{earlier}"

    async def _check_approval(self, tool_name: str, tool_input: dict[str, Any]) -> bool:
        """Check if a tool action requires approval."""
        if not self.config.get("agent.require_approval", True):
            return True

        blob = f"{tool_input.get('description', '')} {tool_input.get('text', '')}"

        if not RISKY_WORDS.search(blob):
            return True

        # Key on an explicit action_key when provided (each plan step builds
        # one), else on tool name + element index (what is actually clicked
        # or typed into). Distinct actions get distinct keys, so denying one
        # cannot silence a different one in the same turn.
        explicit_key = tool_input.get("action_key")
        action_key = explicit_key \
            or f"{tool_name}:index_{tool_input.get('index', 'unknown')}"

        # A denied action is remembered for the whole turn and never retried.
        if action_key in self._denied_actions:
            log.info("Action already denied in this turn: %s", action_key)
            return False

        # An approved action is only remembered when the caller supplied an
        # explicit key (the plan tool / fallback ladder). Index-based keys from
        # the individual browser_click/browser_type tools are NOT cached for
        # approval: an index can name a different element after a re-read or
        # navigation, and auto-approving that would bypass the gate.
        if explicit_key and action_key in self._approved_actions:
            log.info("Action already approved in this turn: %s", action_key)
            return True

        # Create approval future
        self._approval = asyncio.get_running_loop().create_future()
        self.bus.publish("approval", text=f"{tool_name}: {blob[:100]}?")

        try:
            approved = await asyncio.wait_for(
                self._approval,
                self.config.get("agent.approval_timeout_s", 120)
            )
        except asyncio.TimeoutError:
            approved = False
        finally:
            self._approval = None

        # Remember the decision for this turn
        if approved:
            if explicit_key:
                self._approved_actions.add(action_key)
                log.info("Approved action recorded: %s", action_key)
        else:
            self._denied_actions.add(action_key)
            log.info("Denied action recorded: %s", action_key)

        return approved

    def _strip_reasoning(self, text: str) -> str:
        """Remove reasoning/thinking text that may have leaked from the model.
        
        Looks for common reasoning patterns and removes them.
        """
        # Patterns that indicate reasoning text
        reasoning_patterns = [
            r"The user is asking",
            r"I need to",
            r"Let me",
            r"I should",
            r"First, I",
            r"Actually,",
            r"Wait,",
            r"On second thought",
        ]
        
        # Remove lines that start with reasoning patterns
        lines = text.split('\n')
        cleaned_lines = []
        skip_until_period = False
        
        for line in lines:
            line_lower = line.lower().strip()
            
            # Check if this line starts with a reasoning pattern
            is_reasoning = any(
                line_lower.startswith(pattern.lower()) 
                for pattern in reasoning_patterns
            )
            
            if is_reasoning:
                # Skip this line and subsequent lines until we hit a clear break
                skip_until_period = True
                continue
            
            # If we're skipping, look for a clear break (new paragraph or answer start)
            if skip_until_period:
                # Break on: empty line, or line that doesn't look like reasoning continuation
                if not line.strip() or not line_lower.startswith(('the ', 'i ', 'let ', 'first', 'actually', 'wait')):
                    skip_until_period = False
                    # Fall through to include this line
                else:
                    continue
            
            cleaned_lines.append(line)
        
        result = '\n'.join(cleaned_lines).strip()
        
        # If everything was stripped, return original (safer to show something)
        return result if result else text

    async def run_turn(self, text: str, context: str = "") -> str:
        """Run a turn to completion and return the final text."""
        final = ""
        async for ev in self.stream_turn(text, context):
            if isinstance(ev, Finished):
                final = ev.text
        return final

    async def _plan_for(self, complexity: str) -> list[str]:
        """For a multi-step request, the checklist's goals, so the agent works to the same plan the user is watching.
        The planner is one short call (~1 s); after 3 s the agent starts without it rather than keep the user waiting."""
        if complexity not in ("multi", "extended") or not self.milestones.request:
            return []
        return await self.milestones.goals(timeout=3.0)

    @staticmethod
    def _qwen_hints(hints: str, complexity: str, goals: list[str]) -> str:
        """The voice mode's <TaskComplexity> hint is written for the Claude agent (narrate, call checklist_set). This
        agent has no checklist tool (the card is planned and ticked beside it, agents/milestones.py), and narrating
        before each step made Qwen repeat itself until it broke, so the hint is replaced with the plan itself."""
        if "<TaskComplexity" not in (hints or ""):
            return hints
        if goals:
            plan = "\n".join(f"{n}. {g}" for n, g in enumerate(goals, 1))
            return ("Plan (the user sees these goals as a checklist that ticks off as you reach them; work through them "
                    "in order, by the most direct route, and do not stop until the last one is done):\n" + plan)
        if complexity == "none":
            return "Plain conversation: answer in a sentence or two, no browsing."
        return ""

    async def stream_turn(
        self,
        text: str,
        context: str = "",
        hints: str = "",
        complexity: str = "",
        publish_result: bool = True,
        _retried: bool = False,
        _retry_prompt: str = "",
    ) -> AsyncIterator[TextStart | TextDelta | TextEnd | Finished]:
        """One user request. Yields the model's words as they stream."""
        text = sanitize_text(text)          # a pasted/spoken half emoji must never reach the LLM as a lone surrogate
        if text.lower().strip(" .!?") in RESET_PHRASES:
            await self.end_session()
            self.bus.publish("result", text="Started a fresh session.")
            yield Finished("Started a fresh session.")
            return

        self.task = text
        self.complexity = complexity
        
        # A fresh card per request: the previous request's plan or steps must not linger. A short follow-up
        # ("yes", "go ahead", "the second one") continues the same request, so it keeps the card and its title.
        answering = self._asked_user and bool(self._card_task)       # the reply to a question the agent asked
        self._asked_user = False
        question = "" if (answering or _retried or complexity not in ACTION_LEVELS) else self._question_first(text)
        if question:
            # The request needs things only the user knows (jobs: dream companies, goals, a resume). The app asks
            # straight away, before any browsing; the reply comes back here as `answering` with the request kept.
            self._card_task, self.checklist, self.plan_summary = text, [], ""
            self._pending_question = question
            self._asked_user = True
            self._block_ids += 1
            yield TextStart(self._block_ids)
            yield TextDelta(self._block_ids, question)
            yield TextEnd(self._block_ids)
            if publish_result:
                self.bus.publish("result", text=question)
            self.bus.publish("state", state="idle", mode=self.mode_name)
            yield Finished(question)
            return
        if answering and not _retried:
            # "Google and OpenAI; I want to lead AI teams" answers the agent's question: same request, same card title,
            # and the plan is made for the request with the answer in mind.
            self.milestones.start(f"{self._card_task} (the user added: {text})")
        elif not _retried and (len(text.split()) > 3 or not self._card_task):
            self.checklist = []
            self.plan_summary = ""
            self._card_task = text
            if complexity in ("single", "multi", "extended"):   # set by the voice mode for every real request
                self.milestones.start(text)            # the goals, planned in the background
        self._in_plan = False
        self._last_failure = None
        # Hand-off 1f: a note from a previous turn must not suppress this
        # turn's answer; finish() sets note_published again when it runs.
        self.note_published = False
        self._finish_summary = ""
        
        # Clear approval memory for new turn
        self._denied_actions.clear()
        self._approved_actions.clear()
        self._consecutive_failures = 0
        self._last_action = self._last_page = None
        self._repeats = 0
        self._seen = {}
        if not _retried:
            self._recoveries = 0
        if not _retried and (answering or len(text.split()) > 3 or not self._card_task):
            self._steps_used = 0                       # a follow-up ("yes", "go on") keeps the same budget
            self._browser_started_at = None
            # Classify the WHOLE request: answering "yes" to "find me 20 jobs"
            # must not shrink it back to the small budget (2026-12-23: a
            # LinkedIn job match got the small budget from "Yes, same as before.").
            self._big_request = self._is_big_request(self._budget_scope(answering, text), complexity)

        # Create a task to track this turn for cancellation
        self._current_task = asyncio.current_task()
        final = ""        # always defined, so the finally block can finalize the checklist even on a crash

        try:
            runner, session_id = await self._ensure_session()
            self.bus.publish("state", state="thinking", mode=self.mode_name)

            # Build prompt with context and hints
            prompt = text
            if context:
                prompt = f"{context}\n\nTask: {text}"
            hints = self._qwen_hints(hints, complexity, await self._plan_for(complexity)) if not _retried else ""
            if hints:
                prompt = f"{hints}\n\n{prompt}"
            notes = self._skills_for_request(text) if not _retried else ""
            if notes:
                prompt = f"{prompt}\n\n{notes}"
            if answering and self._pending_question:
                # The agent never saw the request (the app asked first): give it both.
                prompt = (f"{self._card_task}\n\nBefore starting, the user was asked: {self._pending_question}\n"
                          f"Their answer: {text}\nSave what they told you with remember, then do the request.")
                if hints:                                  # the plan, already made for the request plus the answer
                    prompt = f"{hints}\n\n{prompt}"
                notes = self._skills_for_request(self._card_task)
                if notes:
                    prompt = f"{prompt}\n\n{notes}"
                self._pending_question = ""
            if _retried:
                prompt = _retry_prompt or NO_TOOL_NUDGE

            user_message = types.Content(role="user", parts=[types.Part(text=prompt)])

            # Run the agent
            events = []
            tools_used = 0
            held_back = False
            step_count = 0
            failure_stop = False  # set when the consecutive-failure cap trips
            async for event in runner.run_async(
                user_id="user",
                session_id=session_id,
                new_message=user_message,
            ):
                # Check if we've been cancelled
                if self._current_task and self._current_task.cancelled():
                    log.info("Turn cancelled by interrupt()")
                    break

                events.append(event)
                parts = (event.content.parts if event.content else None) or []
                if any(p.function_call for p in parts):
                    tools_used += 1
                elif (not tools_used and not _retried and complexity in ACTION_LEVELS
                      and any(p.text and p.text.strip() for p in parts)
                      and not any(p.text and "?" in p.text for p in parts)):   # asking the user first is fine
                    # An action request answered without a single tool call: Qwen sometimes says "I've opened your
                    # profile" without opening anything (2026-12-20). Hold that answer back and nudge it once.
                    held_back = True
                    break

                # Yield text deltas
                if event.content and event.content.parts:
                    for part in event.content.parts:
                        if part.text and not getattr(part, "thought", None) and strip_markup(part.text):
                            if self._finish_summary:
                                # The model is talking after calling
                                # finish(): the summary is the answer
                                # (hand-off 1f); repeating the note's
                                # content is never wanted.
                                continue
                            self._block_ids += 1
                            yield TextStart(self._block_ids)
                            yield TextDelta(self._block_ids, strip_markup(part.text))
                            yield TextEnd(self._block_ids)

                # Check for completion
                if event.turn_complete:
                    break

                # Safety limit
                if len(events) > 50:
                    log.warning("Agent exceeded 50 events, stopping")
                    self.bus.publish("notice", text="Step limit reached, stopping turn")
                    break

                # Loop guard: stop after too many failed browser actions in a
                # row so a model stuck on a dead element gets a clear spoken
                # message instead of burning the whole event limit (item 1a).
                if self._failure_cap_reached():
                    log.warning("Agent failed %d actions in a row, stopping",
                                self._consecutive_failures)
                    failure_stop = True
                    break

            if failure_stop and self._recoveries < self.MAX_RECOVERIES:
                # Do not give up at the first dead end: go back to the page where the last finished goal was reached
                # and let the model take a different route to the next one (same session, same checklist, same budget).
                cp = self.milestones.checkpoint
                if cp and cp["url"].startswith("http"):
                    failed = self.last_step or "the last step"
                    try:
                        await self.browser.goto(cp["url"])
                    except Exception as e:
                        log.warning("could not go back to the checkpoint %s: %s", cp["url"], e)
                    else:
                        self._recoveries += 1
                        log.warning("retrying from the checkpoint '%s' (%s), recovery %d", cp["goal"], cp["url"], self._recoveries)
                        self.bus.publish("notice", text=f"That didn't work. Going back to \"{cp['goal']}\" and trying another way.")
                        msg = (f"Continue the same task. Your last approach failed repeatedly at: {failed}. You are back at the "
                               f"page where \"{cp['goal']}\" was done: {cp['url']}. Do NOT repeat that step. Reach the next goal "
                               "a different way (for example open an item by its link from ELEMENTS with browser_goto, change the "
                               "search URL, or scroll to load more). If nothing works, say plainly what you could not do.")
                        async for ev in self.stream_turn(text, context, "", complexity, publish_result, _retried=True, _retry_prompt=msg):
                            yield ev
                        return

            if held_back:
                log.warning("action request answered without using a tool; nudging once")
                async for ev in self.stream_turn(text, context, "", complexity, publish_result, _retried=True):
                    yield ev
                return

            final = ""
            if failure_stop:
                # The turn ended because browser actions kept failing. Say what
                # failed so the user hears something useful (hand-off item 1a),
                # instead of silence or a generic error.
                what = self.last_step or "the last step"
                final = (f"I kept failing at {what}, so I stopped. "
                         f"Say 'new session' to try something else.")
                self.bus.publish("notice", text=final)
            elif self._finish_summary:
                # The model called finish(summary=...): the summary IS the
                # answer (hand-off 1f). Trailing chatter or an empty last
                # event must not replace it.
                final = self._finish_summary
            elif events:
                last_event = events[-1]
                if last_event.content and last_event.content.parts:
                    for part in last_event.content.parts:
                        if part.text:
                            final += part.text
                if not final.strip():
                    # Qwen's last message can be empty (only a tool call, or only reasoning). Fall back to the
                    # last thing it said this turn, so the user is not left with no answer (hand-off item 1c).
                    log.info("final event had no text (parts: %s); using the last text of the turn",
                             [("text" if p.text else "call" if p.function_call else "other")
                              for p in (last_event.content.parts if last_event.content else []) or []])
                    for ev in reversed(events):
                        texts = [p.text for p in ((ev.content.parts if ev.content else None) or []) if p.text]
                        if any(t.strip() for t in texts):
                            final = "".join(texts)
                            break
                if not final.strip() and self._last_failure:
                    final = self._say_failure(*self._last_failure)
                if not final.strip() and self.browser.last_url:
                    final = f"I stopped on {self.browser.last_title or self.browser.last_url}."
            if not final.strip():
                # Still nothing to say: log what the turn produced (WARNING so it always reaches daemon.log).
                log.warning("turn ended with no answer: %d event(s), last parts %s, errors %s", len(events),
                            [("text" if p.text else "call" if p.function_call else "resp" if p.function_response else "other")
                             for p in ((events[-1].content.parts if events and events[-1].content else None) or [])],
                            [e.error_message for e in events if getattr(e, "error_message", None)])
                final = self._say_failure(*self._last_failure) if self._last_failure else \
                    "Sorry, I didn't get an answer from the model that time. Please ask again."

            # Strip any leaked reasoning text, and any tool-call markup Qwen wrote as text
            final = strip_markup(self._strip_reasoning(final))

            if self._finish_summary and not failure_stop:
                # finish() was called: the summary is what the user hears
                # and sees (hand-off 1f). Speak it as its own block so the
                # outcome is never lost to an empty last event (the item-1c
                # class of bug).
                self._block_ids += 1
                yield TextStart(self._block_ids)
                yield TextDelta(self._block_ids, final)
                yield TextEnd(self._block_ids)

            self._asked_user = asks_something(final) and not failure_stop
            if publish_result:
                self.bus.publish("result", text=final)

            # Return to idle state after result
            self.bus.publish("state", state="idle", mode=self.mode_name)

            yield Finished(final)

        except Exception as e:
            log.error("Error in stream_turn: %s", e)
            error_msg = f"Error: {str(e)}"
            final = error_msg
            self.bus.publish("error", message=error_msg)
            self.bus.publish("result", text=error_msg)
            self.bus.publish("state", state="idle", mode=self.mode_name)
            yield Finished(error_msg)
        finally:
            # Finalize the checklist even if the turn crashed, so items never sit stuck "pending"
            # (2026-12-23: a crashed "play the song" left its last item pending). finish() ticks
            # whatever the steps achieved and skips the rest, without delaying the answer.
            if self.milestones.request:
                asyncio.create_task(self.milestones.finish(final))
            self.task = ""
            self._current_task = None

    async def warm_up(self) -> None:
        """Start the agent now so the first task isn't slow."""
        try:
            await self._ensure_session()
        except Exception as e:
            log.warning("agent warm-up failed: %s", e)

    async def interrupt(self) -> None:
        """Stop the in-flight turn."""
        # Cancel the current task if one is running
        if self._current_task and not self._current_task.done():
            self._current_task.cancel()
            log.info("Cancelled in-flight turn")

        # Also resolve any pending approval with False
        if self._approval and not self._approval.done():
            self._approval.set_result(False)

    async def close(self) -> None:
        """Clean up resources."""
        await self.browser.close()