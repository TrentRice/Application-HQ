"""The "Add to Application HQ" browser bookmark (a bookmarklet).

Clicking it on any job page reads what's on that page, like a copy-paste: the title,
the organization (when the page says), the link, and the text (or just your highlighted
selection). It opens Application HQ in a new tab with an "Add this job" form filled in,
so you can check it and save. Nothing is sent anywhere except your own computer
(localhost), and only when you click it.
"""

from __future__ import annotations

import re
from urllib.parse import quote, unquote, urlparse

MAX_TEXT = 12000  # keeps the address the bookmark opens well within browser limits

_JS = """
(() => {
  const q = (s) => { const e = document.querySelector(s); return e ? (e.content || e.innerText || "").trim() : ""; };
  const sel = String(window.getSelection() || "").trim();
  const title = q("h1") || q('meta[property="og:title"]') || document.title;
  const org = q(".job-details-jobs-unified-top-card__company-name") || q(".topcard__org-name-link")
    || q('[data-automation-id="company"]') || q('meta[property="og:site_name"]');
  const root = document.querySelector("main, article, [role=main]") || document.body;
  const text = (sel || root.innerText).replace(/\\n{3,}/g, "\\n\\n").slice(0, __MAX__);
  const p = new URLSearchParams({ add: "1", title: title.slice(0, 200), org: org.slice(0, 120),
    page: document.title.slice(0, 200), url: location.href, text: text });
  window.open("http://localhost:__PORT__/?" + p.toString(), "_blank");
})();
"""


def bookmarklet(port: int = 8501) -> str:
    js = _JS.replace("__MAX__", str(MAX_TEXT)).replace("__PORT__", str(port))
    js = re.sub(r"\s*\n\s*", "", js)  # one line
    return "javascript:" + quote(js, safe="(){}[];,:=>+!&|.\"'/*?#$@~-_")


_SITE_NAMES = {"", "linkedin", "teamwork online", "teamworkonline", "indeed", "glassdoor", "greenhouse",
               "lever", "workday", "job boards", "careers"}


def guess_org(org: str, page_title: str, url: str) -> str:
    """Best guess at the hiring organization; you can correct it in the form."""
    host = urlparse(url).netloc.lower()
    # TeamWork Online links name the team: /hockey-jobs/hockeyjobs/nhl-league-office/<job>
    if "teamworkonline.com" in host:
        parts = [p for p in urlparse(url).path.split("/") if p]
        if len(parts) >= 2:
            slug = parts[-2] if re.search(r"-\d+$", parts[-1]) else parts[-1]
            slug = re.sub(r"-jobs$", "", slug)
            return " ".join(w.upper() if len(w) <= 4 and w in {"nhl", "nfl", "mlb", "pwhl", "nba"} else w.capitalize()
                            for w in unquote(slug).split("-"))
    if org and org.strip().lower() not in _SITE_NAMES:
        return org.strip()
    # "Job Title - Organization | Site" or "Job Title at Organization"
    m = re.search(r"\bat\s+(.+?)(?:\s*[|·–-]\s*.*)?$", page_title)
    if m:
        return m.group(1).strip()
    pieces = [p.strip() for p in re.split(r"\s[|·–-]\s", page_title) if p.strip()]
    pieces = [p for p in pieces if p.lower() not in _SITE_NAMES]
    return pieces[1] if len(pieces) >= 2 else ""


def guess_title(title: str, org: str, page_title: str, url: str) -> str:
    """The job title, fixing pages whose main heading is the organization (e.g. TeamWork Online)."""
    t = re.sub(r"^job application for\s+", "", (title or "").strip(), flags=re.IGNORECASE)
    bad = {"", org.strip().lower(), *_SITE_NAMES}
    if t.lower() not in bad:
        return t
    for piece in re.split(r"\s[|·–-]\s", page_title or ""):
        piece = re.sub(r"^job application for\s+", "", piece.strip(), flags=re.IGNORECASE)
        if piece and piece.lower() not in bad and piece.lower() != (org or "").lower():
            return re.sub(r"\s+at\s+.+$", "", piece)
    # TeamWork-style links end in the job's slug: .../data-scientist-2
    last = [p for p in urlparse(url).path.split("/") if p][-1:] or [""]
    slug = re.sub(r"-\d+$", "", unquote(last[0]))
    return " ".join(w.capitalize() for w in slug.split("-")) if slug else t
