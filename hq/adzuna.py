"""Keyword searches through Adzuna's official job search API (US jobs).

Runs each keyword search in data/job_sources.md (all words must appear somewhere in
the posting), over the last 30 days. Needs ADZUNA_APP_ID and ADZUNA_APP_KEY in .env (free key from
developer.adzuna.com); without them, keyword searches are skipped.

Adzuna returns a short preview of each description, so scores for these jobs are
rougher; the link opens the full posting (where the "Add to Application HQ"
button can capture the complete text). Salaries are used only when the employer
listed them, not Adzuna's own estimates.
"""

from __future__ import annotations

import os

import requests
from dotenv import load_dotenv

from .job_boards import _text
from .paths import ROOT

API = "https://api.adzuna.com/v1/api/jobs/us/search/{page}"
PAGES = 2  # up to 100 results per keyword
MAX_DAYS_OLD = 30


def credentials() -> tuple[str, str] | None:
    load_dotenv(ROOT / ".env")
    app_id, key = os.environ.get("ADZUNA_APP_ID", "").strip(), os.environ.get("ADZUNA_APP_KEY", "").strip()
    return (app_id, key) if app_id and key else None


def _salary(job: dict) -> str:
    if str(job.get("salary_is_predicted", "0")) == "1":
        return ""  # Adzuna's estimate, not what the employer posted
    lo, hi = job.get("salary_min"), job.get("salary_max")
    if not lo:
        return ""
    fmt = lambda v: f"${v:,.0f}" if v >= 1000 else f"${v:,.2f}"
    return fmt(lo) if not hi or hi == lo else f"{fmt(lo)}–{fmt(hi)}"


def search(keyword: str, creds: tuple[str, str]) -> list[dict]:
    app_id, key = creds
    out = []
    for page in range(1, PAGES + 1):
        r = requests.get(API.format(page=page), timeout=20, params={
            "app_id": app_id, "app_key": key, "what": keyword, "results_per_page": 50,
            "max_days_old": MAX_DAYS_OLD, "content-type": "application/json"})
        if r.status_code != 200:
            raise RuntimeError(f"Adzuna search {keyword!r} returned {r.status_code}")
        results = r.json().get("results", [])
        for j in results:
            out.append({
                "title": _text(j.get("title", "")),
                "company": (j.get("company") or {}).get("display_name", "").strip(),
                "location": (j.get("location") or {}).get("display_name", ""),
                "url": j.get("redirect_url", ""),
                "posted_at": (j.get("created") or "")[:10],
                "salary": _salary(j),
                "description": _text(j.get("description", "")),
            })
        if len(results) < 50:
            break
    return out
