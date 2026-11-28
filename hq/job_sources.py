"""Reads data/job_sources.md: which organizations to check, keyword searches, and the title filter."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .paths import DATA

SOURCES_FILE = DATA / "job_sources.md"


@dataclass
class Sources:
    organizations: list[tuple[str, str]] = field(default_factory=list)  # (section, name)
    keywords: list[str] = field(default_factory=list)
    keep: list[str] = field(default_factory=list)
    drop: list[str] = field(default_factory=list)
    always_drop: list[str] = field(default_factory=list)
    us_only: bool = False


def load_sources() -> Sources:
    if not SOURCES_FILE.exists():
        raise SystemExit("data/job_sources.md not found.")
    out = Sources()
    section = subsection = ""
    for raw in SOURCES_FILE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("### "):
            subsection = line[4:].strip().lower()
            continue
        if line.startswith("## "):
            section, subsection = line[3:].strip(), ""
            continue
        if section == "Title filter" and line.startswith("- "):
            word = line[2:].strip().lower()
            if word:
                {"keep": out.keep, "always drop": out.always_drop}.get(subsection, out.drop).append(word)
            continue
        m = re.match(r"- \[(x|X)\]\s+(.+)", line)
        if not m:
            continue
        name = m.group(2).strip()
        if section == "Location":
            out.us_only = out.us_only or "united states" in name.lower()
            continue
        if section == "Keyword searches":
            out.keywords.append(name)
        else:
            out.organizations.append((section, name))
    return out


def title_passes(title: str, sources: Sources) -> bool:
    """Keep a collected job only if its title has a keep word and no drop word.
    Titles with "data" or "machine learning" are always kept (e.g. "Software Engineer, Data")."""
    t = title.lower()

    def has(word: str) -> bool:
        return re.search(r"(?<![a-z])" + re.escape(word) + r"s?(?![a-z])", t) is not None

    if any(has(w) for w in sources.always_drop):
        return False
    if re.search(r"\bdata\b|machine learning", t):
        return True

    return any(has(w) for w in sources.keep) and not any(has(w) for w in sources.drop)
