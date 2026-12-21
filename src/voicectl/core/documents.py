"""Documents the user gives Prometheus (a resume, notes, a brief), read once and kept on this Mac.

How a file arrives: dropped on the widget, or picked with the widget's "Add document..." menu; the widget sends the
`document` command with the file's path (voicectl/api/protocol.py).

What happens:
  1. The text is extracted locally: PDF with pypdf, Word / RTF / HTML / ODT with macOS's built-in textutil, plain
     text as is. Nothing is uploaded anywhere; only the local model on the Spark reads it.
  2. The full text is saved under <data>/documents/<name>.txt with a small .json beside it (source, pages, kind,
     summary, when added).
  3. The local model writes a short summary. A resume's summary is also kept as the memory fact `resume_summary`,
     which every agent already gets in its instructions and the memory clean-up never drops.

The browser agent sees the list of documents with their summaries and can read a whole one with read_document.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from pathlib import Path

log = logging.getLogger("voicectl.documents")

PDF = {".pdf"}
IMAGES = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".tif", ".tiff", ".gif", ".bmp", ".webp"}
TEXTUTIL = {".docx", ".doc", ".rtf", ".rtfd", ".odt", ".html", ".htm", ".webarchive", ".wordml"}
OFFICE_XML = {".xlsx", ".pptx"}
PLAIN = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".tex", ".xml", ".yaml", ".yml", ".log", ".py", ".js",
         ".ts", ".swift", ".java", ".c", ".cpp", ".h", ".go", ".rs", ".rb", ".sh", ".sql", ".ini", ".toml"}
NO = {".mp3", ".m4a", ".wav", ".aiff", ".mp4", ".mov", ".m4v", ".avi", ".mkv", ".zip", ".dmg", ".app", ".pkg"}
MAX_CHARS = 60_000            # a document longer than this is kept, but only this much is used
MIN_PAGE_TEXT = 25            # a PDF page with less text than this is a picture: read it with text recognition

SUMMARY_PROMPT = """You are filing a document the user gave their assistant, so the assistant can use it later.
File name: {name}
Text (may be cut short):
{text}

Answer with JSON only: {{"kind": "resume" or "other", "title": "a short title", "summary": "..."}}
For a resume, the summary is a compact profile in plain sentences: current title and employer, years of experience,
past roles with years, main skills and tools, industries, education, location, and seniority. For anything else, the
summary says what the document is and its key facts, in at most 120 words."""

Ask = Callable[[str, int], Awaitable[str]]


class DocumentError(ValueError):
    pass


@dataclass
class Document:
    name: str            # file stem used on disk and by read_document
    title: str
    kind: str            # "resume" | "other"
    summary: str
    source: str          # where it came from on the Mac
    pages: int
    chars: int
    added: float


def extract_text(path: Path) -> tuple[str, int]:
    """(text, pages). Raises DocumentError with a sentence the user can act on."""
    ext = path.suffix.lower()
    if not path.exists():
        raise DocumentError(f"I can't find {path.name}.")
    if ext in NO or path.is_dir() and ext not in {".rtfd", ".pages", ".numbers", ".key"}:
        raise DocumentError(f"I can't read {ext or 'folder'} files yet.")
    if ext in PDF:
        return _pdf(path)
    if ext in IMAGES:
        text = ocr_image(path)
        if not text.strip():
            raise DocumentError(f"I couldn't find any text in {path.name}.")
        return text, 1
    if ext in TEXTUTIL:
        return _textutil(path), 0
    if ext in OFFICE_XML:
        return _office_xml(path), 0
    if ext in PLAIN:
        return path.read_text(errors="replace"), 0
    return _quicklook(path), 0                 # Pages, Numbers, Keynote and anything else macOS can preview


# ---- PDF: its text layer, and text recognition for pages that are pictures (scans, exported slides) ----
def _pdf(path: Path) -> tuple[str, int]:
    from pypdf import PdfReader
    try:
        pages = [p.extract_text() or "" for p in PdfReader(str(path)).pages]
    except Exception as e:
        raise DocumentError(f"I couldn't open {path.name} as a PDF ({e}).")
    for n, t in enumerate(pages):
        if len(t.strip()) < MIN_PAGE_TEXT:
            try:
                pages[n] = ocr_pdf_page(path, n + 1)
            except Exception as e:
                log.info("text recognition failed on %s page %d: %s", path.name, n + 1, e)
    text = "\n\n".join(pages)
    if not text.strip():
        raise DocumentError(f"I couldn't find any text in {path.name}.")
    return text, len(pages)


# ---- text recognition in pictures: the OS does it (voicectl/platform; macOS Vision, on this Mac) ----
def ocr_image(path: Path) -> str:
    from voicectl import platform
    try:
        return platform.current().recognize_text(str(path))
    except ValueError as e:
        raise DocumentError(f"I couldn't open {path.name} as an image ({e}).")


def ocr_pdf_page(path: Path, number: int) -> str:
    from voicectl import platform
    return platform.current().recognize_text(str(path), page=number)


# ---- Word, RTF, HTML, ODT: macOS's textutil ----
def _textutil(path: Path) -> str:
    from voicectl import platform
    tool = shutil.which("textutil") or "/usr/bin/textutil"
    r = platform.current().run([tool, "-convert", "txt", "-stdout", str(path)], timeout=60)
    if r.returncode != 0:
        raise DocumentError(f"I couldn't read {path.name} ({r.stderr.strip()[:120]}).")
    return r.stdout


# ---- Excel and PowerPoint: zipped XML, read directly ----
def _office_xml(path: Path) -> str:
    import zipfile
    from xml.etree import ElementTree as ET
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise DocumentError(f"I couldn't open {path.name}.")
    texts = lambda xml: [n.text for n in ET.fromstring(xml).iter() if n.tag.rsplit("}", 1)[-1] == "t" and n.text]
    if path.suffix.lower() == ".pptx":
        slides = sorted((n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                        key=lambda n: int(re.findall(r"\d+", n)[-1]))
        return "\n\n".join(f"Slide {i}: " + " ".join(texts(z.read(n))) for i, n in enumerate(slides, 1))
    shared = texts(z.read("xl/sharedStrings.xml")) if "xl/sharedStrings.xml" in z.namelist() else []
    out = []
    for name in sorted(n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n)):
        out.append(f"Sheet {re.findall(r'\d+', name)[-1]}:")
        for row in ET.fromstring(z.read(name)).iter():
            if row.tag.rsplit("}", 1)[-1] != "row":
                continue
            cells = []
            for c in row:
                v = next((x.text for x in c if x.tag.rsplit("}", 1)[-1] in ("v", "is") and x.text is not None), None)
                if v is None:
                    v = " ".join(t for t in texts(ET.tostring(c)) if t)
                elif c.get("t") == "s" and v.isdigit() and int(v) < len(shared):
                    v = shared[int(v)]
                cells.append(v or "")
            if any(cells):
                out.append(", ".join(cells))
    return "\n".join(out)


# ---- Anything else macOS can preview (Pages, Numbers, Keynote, ...): Quick Look's preview ----
def _quicklook(path: Path) -> str:
    import tempfile
    from voicectl import platform
    with tempfile.TemporaryDirectory() as tmp:
        platform.current().run(["/usr/bin/qlmanage", "-p", "-o", tmp, str(path)], timeout=60)
        for f in sorted(Path(tmp).rglob("*")):
            ext = f.suffix.lower()
            try:
                if ext in {".html", ".htm"}:
                    return _textutil(f)
                if ext == ".pdf":
                    return _pdf(f)[0]
                if ext in IMAGES and f.stat().st_size > 20_000:
                    return ocr_image(f)
            except DocumentError:
                continue
    raise DocumentError(f"I can't read {path.suffix or 'that kind of'} files yet.")


def _slug(stem: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("_")[:80] or "document"


def _json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    try:
        return json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        return {}


class Documents:
    def __init__(self, directory: Path, memory=None, ask: Ask | None = None) -> None:
        self.dir = Path(directory)
        self.memory = memory
        self.ask = ask

    # ---- adding ----
    async def add(self, path: str | Path) -> Document:
        src = Path(path).expanduser()
        text, pages = await asyncio.to_thread(extract_text, src)
        text = re.sub(r"[ \t]+\n", "\n", text).strip()
        name = _slug(src.stem)
        info = {"kind": "other", "title": src.stem, "summary": ""}
        if self.ask:
            try:
                info.update({k: v for k, v in _json(await self.ask(
                    SUMMARY_PROMPT.format(name=src.name, text=text[:12_000]), 700)).items() if v})
            except Exception as e:
                log.warning("document summary unavailable for %s: %s", src.name, e)
        doc = Document(name=name, title=str(info["title"])[:80], kind="resume" if info["kind"] == "resume" else "other",
                       summary=str(info["summary"]).strip(), source=str(src), pages=pages, chars=len(text),
                       added=time.time())
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / f"{name}.txt").write_text(text)
        (self.dir / f"{name}.json").write_text(json.dumps(asdict(doc), indent=1))
        if doc.kind == "resume" and doc.summary and self.memory is not None:
            self.memory.remember("resume_summary", doc.summary)
        log.info("document added: %s (%s, %d pages, %d chars)", src.name, doc.kind, pages, len(text))
        return doc

    # ---- using ----
    def list(self) -> list[Document]:
        out = []
        for meta in sorted(self.dir.glob("*.json")):
            try:
                out.append(Document(**json.loads(meta.read_text())))
            except Exception:
                continue
        return out

    def read(self, name: str) -> str:
        """The whole text of a document, by name (or the newest resume for "resume")."""
        docs = self.list()
        want = name.lower().strip()
        doc = next((d for d in docs if d.name.lower() == want), None) \
            or next((d for d in docs if want in (d.name + " " + d.title).lower()), None) \
            or (max((d for d in docs if d.kind == "resume"), key=lambda d: d.added, default=None) if "resume" in want or "cv" in want else None)
        if not doc:
            names = ", ".join(d.name for d in docs) or "none yet"
            raise DocumentError(f"No document called '{name}'. Documents: {names}.")
        return (self.dir / f"{doc.name}.txt").read_text()[:MAX_CHARS]

    def remove(self, name: str) -> bool:
        gone = False
        for ext in (".txt", ".json"):
            p = self.dir / f"{name}{ext}"
            if p.exists():
                p.unlink()
                gone = True
        return gone

    def describe(self) -> str:
        """For the agent's instructions: what the user has given it."""
        docs = self.list()
        if not docs:
            return ""
        lines = [f"- {d.name} ({d.kind}{f', {d.pages} pages' if d.pages else ''}): {d.summary[:600] or d.title}" for d in docs]
        return ("Documents the user gave you (read one in full with read_document when you need details):\n"
                + "\n".join(lines))


def local_model_ask(config) -> Ask:
    """A short call to the agent's local model (the Qwen server on the Spark), for summaries."""
    async def ask(prompt: str, max_tokens: int) -> str:
        import litellm
        r = await litellm.acompletion(
            model=f"openai/{config.get('agent.adk.model', 'Qwen4-35B-A3B')}",
            messages=[{"role": "user", "content": prompt}],
            api_base=config.get("agent.adk.api_base", "http://localhost:8000/v1"),
            api_key=config.get("agent.adk.api_key", "not-needed"),
            temperature=0, max_tokens=max_tokens, reasoning_effort="none", timeout=60)
        return r.choices[0].message.content or ""
    return ask


def documents_dir(memory) -> Path:
    return Path(memory.path).parent / "documents"
