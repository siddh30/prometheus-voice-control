"""Long or list-shaped answers become a sticky note; the voice says only the opening (Claude, 2026-12-20).

Evidence: "find relevant roles for me" ended with a 13-item Markdown list that was read aloud for about 2 minutes and
shown with raw ## and ** on the card."""

from __future__ import annotations

import asyncio

import pytest

from voicectl.agents.runner import Finished, TextDelta, TextEnd, TextStart
from voicectl.api.events import validate_event
from voicectl.core.config import Config
from voicectl.core.events import EventBus
from voicectl.modes.base import ModeContext
from voicectl.modes.prometheus import PrometheusMode, _Voice, note_for, spoken_summary

JOBS = ("Perfect! I found 13 roles that fit your profile. Here are the best.\n\n"
        "## Agentic AI\n"
        "1. [Agentic Engineer - VP](https://www.linkedin.com/jobs/view/1) Goldman Sachs\n"
        "2. [Head of Agentic Engineering](https://www.linkedin.com/jobs/view/2) S&P Global\n"
        "3. [Applied AI/ML Lead](https://www.linkedin.com/jobs/view/3) JPMorganChase\n")


def test_what_becomes_a_note():
    assert note_for(JOBS)
    assert not note_for("Your LinkedIn profile is open.")
    assert not note_for("Two options:\n- A\n- B")                     # a short list is still a spoken reply
    assert note_for("word " * 200)                                    # long prose
    assert spoken_summary(JOBS) == "I found 13 roles that fit your profile. Here are the best."    # no "Perfect!"
    assert validate_event("note", {"title": "Roles", "markdown": JOBS}) is None


class FakeSpeaker:
    voice_on = True

    def __init__(self):
        self.said: list[str] = []

    async def speak_many(self, chunks, clean=True, show=False):
        async for c in chunks:
            self.said.append(c)

    async def speak(self, text):
        self.said.append(text)

    def stop(self):
        pass


@pytest.mark.asyncio
async def test_the_voice_stops_where_the_list_starts_even_mid_chunk():
    ctx = ModeContext(Config({"tts": {"enabled": True}}), EventBus(), None)
    ctx.speaker = FakeSpeaker()
    v = _Voice(ctx)
    v.start(1)
    for piece in ["Perfect! I found 13 roles. Here are", " the best.\n\n## Age", "ntic AI\n1. [Agentic", " Engineer](u)\n"]:
        v.delta(1, piece)
    v.end(1)
    await v.drain(note=v.details)
    said = " ".join(ctx.speaker.said)
    assert "13 roles" in said and "the best." in said
    assert "Agentic" not in said and "##" not in said
    assert "details on a note" in said


class FakeRunner:
    pending_approval = False
    note_published = False
    _card_task = "Find relevant roles for me based on my LinkedIn profile"
    timeline = None
    played_media = False
    memory = None

    def __init__(self, answer):
        self.answer = answer

    async def stream_turn(self, text, context="", hints="", complexity="", publish_result=True):
        yield TextStart(1)
        for i in range(0, len(self.answer), 17):                     # stream it in odd-sized chunks
            yield TextDelta(1, self.answer[i:i + 17])
        yield TextEnd(1)
        yield Finished(self.answer)

    async def interrupt(self):
        pass


async def run_turn(answer):
    bus = EventBus()
    seen = []
    real = bus.publish
    bus.publish = lambda t, **d: (seen.append((t, d)), real(t, **d))[1]
    ctx = ModeContext(Config({"tts": {"enabled": False}, "wake_word": {"enabled": False}}), bus, None)
    ctx.shared["agent_runner"] = FakeRunner(answer)
    mode = PrometheusMode(ctx)
    mode._check_music = lambda **k: asyncio.sleep(0)
    await mode._agent_turn("find relevant roles for me")
    return seen


@pytest.mark.asyncio
async def test_a_list_answer_is_sent_as_a_note_and_the_card_keeps_the_summary():
    seen = await run_turn(JOBS)
    notes = [d for t, d in seen if t == "note"]
    assert len(notes) == 1
    assert notes[0]["markdown"] == JOBS and notes[0]["title"].startswith("Find relevant roles")
    assert [d for t, d in seen if t == "result"][-1]["text"] == "I found 13 roles that fit your profile. Here are the best. Details are on the note."


@pytest.mark.asyncio
async def test_a_short_answer_is_not_a_note():
    seen = await run_turn("Your LinkedIn profile is open.")
    assert not [d for t, d in seen if t == "note"]
    assert [d for t, d in seen if t == "result"][-1]["text"] == "Your LinkedIn profile is open."


def test_a_heading_glued_to_a_sentence_is_split_off():
    from voicectl.modes.prometheus import tidy_answer
    glued = "I found 5 roles. Let me get details.## Best roles\n- [A](u) x\n- [B](u) y\n- [C](u) z"
    t = tidy_answer(glued)
    assert "details.\n\n## Best roles" in t
    assert spoken_summary(t) == "I found 5 roles."
