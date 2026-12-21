"""Site skills: per-website shortcuts for the browser agent, added only where they apply (prompts/sites/README.md).

The main instructions stay general so the agent works on any website; what is true of one site (its search URL, where
the profile lives) is kept in that site's file and given to the agent when the request names the site, or the first
time it lands on that site in a session."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from voicectl.core.config import ROOT

SITES_DIR = ROOT / "prompts" / "sites"


@dataclass(frozen=True)
class SiteSkill:
    name: str
    domains: tuple[str, ...]
    words: tuple[str, ...]
    body: str
    needs: tuple[str, ...] = ()       # facts (or "resume") the request should not start without
    ask: str = ""                     # the question the app asks when any of them is missing

    def text(self) -> str:
        about = self.domains[0] if self.domains else f"{self.name} requests"
        return f"Site notes for {about}:\n{self.body}"


def _parse(path: Path) -> SiteSkill | None:
    raw = path.read_text()
    m = re.match(r"---\n(.*?)\n---\n(.*)", raw, re.S)
    if not m:
        return None
    meta = dict(line.split(":", 1) for line in m.group(1).splitlines() if ":" in line)
    split = lambda k: tuple(x.strip().lower() for x in meta.get(k, "").split(",") if x.strip())
    return SiteSkill(path.stem, split("domains"), split("words"), m.group(2).strip(), split("needs"),
                     meta.get("ask", "").strip())


def load(directory: Path = SITES_DIR) -> list[SiteSkill]:
    return [s for p in sorted(directory.glob("*.md")) if p.name != "README.md" and (s := _parse(p))]


def for_request(text: str, skills: list[SiteSkill]) -> list[SiteSkill]:
    """Skills whose site the request names ("open LinkedIn", "check my inbox")."""
    low = text.lower()
    return [s for s in skills if any(re.search(rf"\b{re.escape(w)}\b", low) for w in s.words)]


def for_url(url: str, skills: list[SiteSkill]) -> SiteSkill | None:
    host = re.sub(r"^https?://", "", url or "").split("/")[0].lower()
    hits = [(len(d), s) for s in skills for d in s.domains if host == d or host.endswith("." + d)]
    return max(hits, key=lambda h: h[0])[1] if hits else None        # mail.google.com is Gmail, not Google
