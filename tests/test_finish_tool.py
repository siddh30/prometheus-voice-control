"""Hand-off item 1f: the finish tool.

The widget side (note window, the note event, the voice mode's automatic
note) was built by Claude in 93fe46d. This is the agent side the hand-off
requires:

1. finish(summary, title, details_markdown, not_done) publishes ONE note
   event: details_markdown, with not_done appended as a final "## Not
   done" section when given. The event must honour the contract in
   api/events.py.
2. summary becomes the turn's final text — and is spoken even if the
   model says nothing after the tool call (the item-1c class of bug).
   Trailing chatter after finish() is never spoken or shown.
3. note_published is set so modes/prometheus.py skips its automatic note
   (there is never a second one) and is reset at the start of every
   stream_turn.

The stream_turn tests use a fake runner that does what the real ADK runner
does when the model calls finish: run the REAL tool, then yield the
model's last message (B8: make the fake do what the real thing does).
"""

from __future__ import annotations

import pytest
from google.adk import Event
from google.genai import types

from test_tool_error_handling import FakeBrowser, make_agent, tool
from voicectl.agents.google_adk_agent import Finished, TextDelta
from voicectl.api.events import validate_event


def _event(text: str | None = None):
    parts = [types.Part(text=text)] if text is not None else []
    return Event(content=types.Content(role="model", parts=parts),
                 turn_complete=True)


def _runner_calling_finish(agent, summary, tail_text=None,
                           details_markdown="- [Role](https://x/job/1) ACME, NYC. Fits: X.\n"
                                            "- [Role](https://x/job/2) Beta, NYC. Fits: Y."):
    """Fake ADK runner: calls the real finish tool (with a list of results),
    then yields the model's last message (None -> an empty last event, the
    1c failure shape)."""
    finish = tool(agent, "finish")

    class Runner:
        async def run_async(self, **kwargs):
            await finish(summary=summary, details_markdown=details_markdown)
            yield _event(tail_text)
    return Runner()


def _patch_session(agent, runner):
    async def fake_ensure():
        return runner, "sid"
    agent._ensure_session = fake_ensure


async def _collect(agent, text):
    finals, deltas = [], []
    async for ev in agent.stream_turn(text):
        if isinstance(ev, Finished):
            finals.append(ev.text)
        elif isinstance(ev, TextDelta):
            deltas.append(ev.text)
    return finals, deltas


# ------------------------------------------------- the note event itself

@pytest.mark.asyncio
async def test_finish_publishes_one_note_event(tmp_path):
    """The hand-off's format: one list item per result, link first, and the
    gaps under a final '## Not done' section."""
    agent, events = make_agent(tmp_path, FakeBrowser())
    finish = tool(agent, "finish")
    out = await finish(
        summary="I found 13 matching roles.",
        title="LinkedIn jobs",
        details_markdown="- [AI Engineer - VP](https://www.linkedin.com/jobs/view/123) "
                         "Morgan Stanley, New York. Fits: agentic systems.\n"
                         "- [ML Scientist](https://www.linkedin.com/jobs/view/456) Apple, Cupertino. Fits: GenAI.",
        not_done="Couldn't set the location to New York; some results are in Seattle.",
    )
    notes = [d for t, d in events if t == "note"]
    assert len(notes) == 1, "finish must publish exactly one note event"
    md = notes[0]["markdown"]
    assert md.startswith("- [AI Engineer - VP](https://www.linkedin.com/jobs/view/123)")
    assert "## Not done\nCouldn't set the location to New York" in md
    assert notes[0]["title"] == "LinkedIn jobs"
    assert validate_event("note", notes[0]) is None, "the note must honour the event contract"
    assert agent.note_published is True, "the voice mode must skip its automatic note"
    assert "Note published" in out


@pytest.mark.asyncio
async def test_finish_without_not_done_has_no_section(tmp_path):
    agent, events = make_agent(tmp_path, FakeBrowser())
    finish = tool(agent, "finish")
    await finish(summary="Done.", details_markdown="- item one\n- item two")
    notes = [d for t, d in events if t == "note"]
    assert len(notes) == 1
    assert notes[0]["markdown"] == "- item one\n- item two"
    assert "Not done" not in notes[0]["markdown"]


@pytest.mark.asyncio
async def test_finish_title_falls_back_to_the_card_task(tmp_path):
    agent, events = make_agent(tmp_path, FakeBrowser())
    agent._card_task = "Find me jobs on LinkedIn"
    finish = tool(agent, "finish")
    await finish(summary="Done.", details_markdown="- item one\n- item two")
    notes = [d for t, d in events if t == "note"]
    assert notes[0]["title"] == "Find me jobs on LinkedIn"


@pytest.mark.asyncio
async def test_finish_with_nothing_to_publish_does_not_publish_a_note(tmp_path):
    """No fake success (A7): with no details and no gaps there is no note,
    and the tool says so."""
    agent, events = make_agent(tmp_path, FakeBrowser())
    finish = tool(agent, "finish")
    out = await finish(summary="It is done.")
    assert not [d for t, d in events if t == "note"]
    assert agent.note_published is False
    assert "Nothing to publish" in out


@pytest.mark.asyncio
async def test_a_single_result_is_spoken_not_noted(tmp_path):
    """2026-12-23: "open YouTube and play a song" produced a sticky note.
    A single action or a single result is spoken, never noted."""
    agent, events = make_agent(tmp_path, FakeBrowser())
    out = await tool(agent, "finish")(
        summary="Playing It Depends by Chris Brown.",
        title="Playing It Depends",
        details_markdown="- [Chris Brown - It Depends](https://www.youtube.com/watch?v=x) 60M views, 4:34.",
    )
    assert not [d for t, d in events if t == "note"]
    assert agent.note_published is False
    assert "Nothing to publish" in out


@pytest.mark.asyncio
async def test_a_comparison_table_counts_as_aggregation(tmp_path):
    agent, events = make_agent(tmp_path, FakeBrowser())
    out = await tool(agent, "finish")(
        summary="Here are the best matches.",
        details_markdown="| Job | Company | Salary |\n|---|---|---|\n| AI Eng | OpenAI | $300K |\n| ML Sci | Apple | $280K |",
    )
    assert [d for t, d in events if t == "note"], "a table is a note"
    assert "Note published" in out


@pytest.mark.asyncio
async def test_updating_an_existing_note_allows_a_single_item(tmp_path):
    """Shrinking a note to one item is still an update of an existing note."""
    agent, events = make_agent(tmp_path, FakeBrowser())
    finish = tool(agent, "finish")
    await finish(summary="Two jobs.", details_markdown="- job A\n- job B")
    out = await finish(summary="One job now.", details_markdown="- job A",
                       update_previous_note=True)
    notes = [d for t, d in events if t == "note"]
    assert len(notes) == 2 and notes[1]["markdown"] == "- job A"
    assert "Note updated" in out


def test_is_aggregate_note_counts_list_items_and_table_rows():
    from voicectl.agents.google_adk_agent import _is_aggregate_note
    assert not _is_aggregate_note("- one item")
    assert not _is_aggregate_note("A single paragraph answer.")
    assert _is_aggregate_note("- one\n- two")
    assert _is_aggregate_note("1. first\n2. second")
    assert _is_aggregate_note("| a | b |\n|---|---|\n| c | d |")
    assert not _is_aggregate_note("## Heading only\nno list here")


# --------------------------------------- summary is the final text, spoken

@pytest.mark.asyncio
async def test_summary_is_the_final_text_and_is_spoken(tmp_path):
    """The summary overrides trailing chatter; the chatter is not spoken
    (the model repeating the note after finish is never wanted)."""
    agent, events = make_agent(tmp_path, FakeBrowser())
    summary = "I found 13 matching roles."
    _patch_session(agent, _runner_calling_finish(
        agent, summary, "Perfect! Here you go:"))

    finals, deltas = await _collect(agent, "find me jobs on LinkedIn")

    assert finals == [summary], f"the summary must be the final text, got {finals}"
    assert deltas == [summary], "the summary must be spoken, nothing else"
    assert any(t == "note" for t, _ in events)
    assert agent.note_published is True


@pytest.mark.asyncio
async def test_summary_is_spoken_even_if_the_model_says_nothing_after_finish(tmp_path):
    """The 1c failure shape: the last event has no text. The summary must
    still be spoken — the user is never left in silence after a finished
    task."""
    agent, events = make_agent(tmp_path, FakeBrowser())
    summary = "I found 13 matching roles."
    _patch_session(agent, _runner_calling_finish(agent, summary, None))

    finals, deltas = await _collect(agent, "find me jobs")

    assert finals == [summary]
    assert deltas == [summary], "an empty last event must not leave the user in silence"


@pytest.mark.asyncio
async def test_note_published_resets_at_the_start_of_each_turn(tmp_path):
    """A note from a previous turn must not suppress the next turn's
    answer (the hand-off's hook: reset at the start of stream_turn)."""
    agent, events = make_agent(tmp_path, FakeBrowser())

    _patch_session(agent, _runner_calling_finish(agent, "Done."))
    await _collect(agent, "find jobs")
    assert agent.note_published is True

    class PlainRunner:
        async def run_async(self, **kwargs):
            yield _event("Sure, opening it now.")
    _patch_session(agent, PlainRunner())
    finals, deltas = await _collect(agent, "open my profile")
    assert agent.note_published is False, \
        "a fresh turn must not inherit the previous turn's note flag"
    assert finals == ["Sure, opening it now."]


# ------------------------------------------------- "Not done" only when something was not done

@pytest.mark.asyncio
@pytest.mark.parametrize("filler", ["None.", "none", "- None", "N/A", "Nothing.", "  "])
async def test_finish_drops_a_none_like_not_done(tmp_path, filler):
    """The model wrote not_done="None." and the note showed a '## Not done / None.' section."""
    agent, events = make_agent(tmp_path, FakeBrowser())
    await tool(agent, "finish")(summary="Done.", details_markdown="- item one\n- item two", not_done=filler)
    md = [d for t, d in events if t == "note"][0]["markdown"]
    assert "Not done" not in md and md == "- item one\n- item two"


@pytest.mark.asyncio
async def test_finish_keeps_real_gaps_and_drops_the_none_line(tmp_path):
    agent, events = make_agent(tmp_path, FakeBrowser())
    await tool(agent, "finish")(summary="Done.", details_markdown="- item one\n- item two",
                                not_done="None\nCouldn't open the second page.")
    md = [d for t, d in events if t == "note"][0]["markdown"]
    assert md.endswith("## Not done\nCouldn't open the second page.")


# ------------------------------------------------- same task updates the note, a new task opens a new one

@pytest.mark.asyncio
async def test_update_previous_note_reuses_its_id_and_title(tmp_path):
    agent, events = make_agent(tmp_path, FakeBrowser())
    finish = tool(agent, "finish")
    await finish(summary="Found 2.", title="Shortlisted jobs", details_markdown="- job A\n- job B")
    await finish(summary="Added contacts.", details_markdown="- job A (contact: X)\n- job B (contact: Y)",
                 update_previous_note=True)
    notes = [d for t, d in events if t == "note"]
    assert len(notes) == 2
    assert notes[0]["id"] == notes[1]["id"], "the follow-up must update the same note"
    assert notes[1]["title"] == "Shortlisted jobs"
    assert "contact: X" in notes[1]["markdown"]
    assert all(validate_event("note", n) is None for n in notes)


@pytest.mark.asyncio
async def test_a_different_task_gets_a_new_note_id(tmp_path):
    agent, events = make_agent(tmp_path, FakeBrowser())
    finish = tool(agent, "finish")
    await finish(summary="Jobs.", title="Jobs", details_markdown="- job A\n- job A2")
    await finish(summary="Recipes.", title="Recipes", details_markdown="- soup A\n- soup B")
    a, b = [d for t, d in events if t == "note"]
    assert a["id"] != b["id"]


@pytest.mark.asyncio
async def test_update_flag_without_a_previous_note_is_just_a_new_note(tmp_path):
    agent, events = make_agent(tmp_path, FakeBrowser())
    await tool(agent, "finish")(summary="Jobs.", title="Jobs", details_markdown="- job A\n- job A2", update_previous_note=True)
    notes = [d for t, d in events if t == "note"]
    assert len(notes) == 1 and notes[0]["id"]


def test_the_previous_note_is_shown_to_the_model_so_it_can_extend_it(tmp_path):
    agent, _ = make_agent(tmp_path, FakeBrowser())
    assert "still on the user's screen" not in agent._qwen_instruction()
    agent._last_note = {"id": "n1", "title": "Shortlisted jobs", "markdown": "- job A"}
    text = agent._qwen_instruction()
    assert "still on the user's screen" in text and "Shortlisted jobs" in text and "- job A" in text
    assert "update_previous_note=true" in text


def test_note_title_cuts_at_a_word_boundary_never_mid_word(tmp_path):
    """E2E (2026-12-21): the fallback title was the raw request cut through a
    word at 80 chars. The cut must land between words."""
    from voicectl.agents.google_adk_agent import _note_title
    long_task = ("I am looking for Python jobs. The job board is at "
                 "http://localhost:8765 - find me three Python jobs and tell "
                 "me about each one, with a link to each job page.")
    title = _note_title(long_task)
    assert len(title) <= 80
    assert not title.endswith(("-", " "))
    assert long_task.startswith(title) and long_task[len(title)] == " "  # cut landed between words
    assert _note_title("  Find   me\njobs ") == "Find me jobs"
    assert _note_title("Short") == "Short"


def test_the_prompt_tells_the_model_to_pass_a_note_title():
    from voicectl.core.config import ROOT
    text = (ROOT / "prompts/qwen_agent_prompt.txt").read_text()
    assert "title = a short label for the note" in text
