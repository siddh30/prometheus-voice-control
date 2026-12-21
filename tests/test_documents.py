"""Documents the user gives Prometheus (core/documents.py): every kind of file is read on the Mac, filed, and offered
to the agent."""

import json
import subprocess
import sys
import zipfile

import pytest

from voicectl.core.documents import DocumentError, Documents, extract_text
from voicectl.core.memory import Memory


def test_plain_text_csv_and_office_files(tmp_path):
    (tmp_path / "t.csv").write_text("name,role\nAda,engineer\n")
    assert "Ada,engineer" in extract_text(tmp_path / "t.csv")[0]
    with zipfile.ZipFile(tmp_path / "s.xlsx", "w") as z:
        z.writestr("xl/sharedStrings.xml", '<sst xmlns="x"><si><t>Name</t></si></sst>')
        z.writestr("xl/worksheets/sheet1.xml", '<w xmlns="x"><sheetData><row><c t="s"><v>0</v></c><c><v>42</v></c></row></sheetData></w>')
    assert "Name, 42" in extract_text(tmp_path / "s.xlsx")[0]
    with zipfile.ZipFile(tmp_path / "p.pptx", "w") as z:
        z.writestr("ppt/slides/slide1.xml", '<s xmlns:a="a"><a:t>Intro</a:t></s>')
    assert "Slide 1: Intro" in extract_text(tmp_path / "p.pptx")[0]


@pytest.mark.skipif(sys.platform != "darwin", reason="textutil and Vision are macOS")
def test_word_and_images_on_macos(tmp_path):
    (tmp_path / "n.html").write_text("<h1>Quarterly</h1><p>Revenue grew.</p>")
    subprocess.run(["textutil", "-convert", "docx", "-output", str(tmp_path / "n.docx"), str(tmp_path / "n.html")], check=True)
    assert "Revenue grew" in extract_text(tmp_path / "n.docx")[0]
    # an image with text: render the HTML to a PDF page, then the page to a PNG with a transparent background
    pdf = tmp_path / "n.pdf"
    subprocess.run(["textutil", "-convert", "rtf", "-output", str(tmp_path / "n.rtf"), str(tmp_path / "n.html")], check=True)
    subprocess.run(["/usr/sbin/cupsfilter", str(tmp_path / "n.rtf")], stdout=open(pdf, "wb"), stderr=subprocess.DEVNULL)
    if pdf.stat().st_size > 0:
        subprocess.run(["sips", "-s", "format", "png", "--out", str(tmp_path / "n.png"), str(pdf)], capture_output=True)
        if (tmp_path / "n.png").exists():
            assert "Revenue" in extract_text(tmp_path / "n.png")[0]


def test_unreadable_files_say_why(tmp_path):
    with pytest.raises(DocumentError, match="can't find"):
        extract_text(tmp_path / "missing.pdf")
    (tmp_path / "a.mp3").write_bytes(b"x")
    with pytest.raises(DocumentError, match="can't read"):
        extract_text(tmp_path / "a.mp3")


@pytest.mark.asyncio
async def test_a_resume_is_filed_summarised_and_remembered(tmp_path):
    (tmp_path / "My Resume.md").write_text("Ada Lovelace\nVP, Applied AI, 10 years. Python, agents. New York.")
    memory = Memory(tmp_path / "m.db")

    async def ask(prompt, max_tokens):
        assert "Ada Lovelace" in prompt
        return json.dumps({"kind": "resume", "title": "Ada's resume", "summary": "VP Applied AI, 10 years, New York."})

    docs = Documents(tmp_path / "documents", memory, ask)
    doc = await docs.add(tmp_path / "My Resume.md")
    assert doc.kind == "resume" and doc.name == "My_Resume"
    assert memory.facts()["resume_summary"] == "VP Applied AI, 10 years, New York."
    assert "Python, agents" in docs.read("resume")                  # by kind
    assert "Python, agents" in docs.read("My_Resume")               # by name
    assert "My_Resume (resume)" in docs.describe()
    with pytest.raises(DocumentError, match="No document"):
        docs.read("tax return")


@pytest.mark.asyncio
async def test_the_agent_sees_documents_and_can_read_them(tmp_path):
    from test_tool_error_handling import FakeBrowser, make_agent
    agent, _ = make_agent(tmp_path, FakeBrowser())
    (tmp_path / "notes.txt").write_text("Project Atlas launches in March.")
    await agent.documents.add(tmp_path / "notes.txt")
    assert "Documents the user gave you" in agent._qwen_instruction()
    adk_agent = await agent._create_agent()
    read = next(t.func for t in adk_agent.tools if t.func.__name__ == "read_document")
    assert "Atlas" in await read("notes")
