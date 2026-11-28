"""Collect new jobs from your organizations' job boards into the Jobs list.

    python -m hq.collect              # check now
    python -m hq.collect --if-stale   # check only if the last check was over STALE_HOURS ago

For every organization with a known board in data/job_boards.json:
  1. read its current postings from the official public API,
  2. keep only titles that pass the title filter in data/job_sources.md,
  3. add new ones to data/jobs.db (jobs already in the list are skipped),
then score everything new. A summary is written to data/collect_status.json.
"""

from __future__ import annotations

import fcntl
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from . import adzuna, jobs
from .job_boards import DESCRIBERS, FETCHERS, boards_for, clean_name, load_boards
from .job_sources import load_sources, title_passes
from .locations import is_us_job
from .paths import DATA

STATUS_FILE = DATA / "collect_status.json"
LOCK_FILE = DATA / ".collect.lock"
STALE_HOURS = 20  # "daily": a little under 24h so a morning check doesn't drift later each day


def last_status() -> dict | None:
    return json.loads(STATUS_FILE.read_text(encoding="utf-8")) if STATUS_FILE.exists() else None


def is_stale() -> bool:
    last = last_status()
    return not last or time.time() - last.get("finished", 0) > STALE_HOURS * 3600


def is_running() -> bool:
    """True while another check holds the lock."""
    if not LOCK_FILE.exists():
        return False
    with open(LOCK_FILE, "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(f, fcntl.LOCK_UN)
    return False


def _collect_board(item):
    org, board = item
    try:
        postings = FETCHERS[board["provider"]](board["board"])
        return org, board, postings, ""
    except Exception as e:  # one broken board shouldn't stop the rest
        return org, board, [], str(e)


# Keyword searches reach beyond your organization list, so their results must show a sports
# connection somewhere in the title, company or description preview.
_SPORTS = re.compile(
    r"sport|baseball|hockey|football|basketball|soccer|athlet|mlb|nhl|nfl|nba|wnba|mls|pwhl|ncaa|league|"
    r"scouting|player|espn|fantasy|betting|sportsbook|wager|stadium|arena|coach|tennis|golf|racing|olympic",
    re.IGNORECASE)


def _sports_related(p: dict) -> bool:
    return bool(_SPORTS.search(" ".join((p["title"], p["company"], p["description"]))))


def _same_job_key(company: str, title: str) -> str:
    """'Pricing Analyst (m/f/d)' and 'Pricing Analyst' at the same organization are one job."""
    t = re.sub(r"\(.*?\)", " ", title.lower())
    return company.lower().strip() + "|" + re.sub(r"[^a-z0-9]+", " ", t).strip()


def collect() -> dict:
    sources = load_sources()
    wanted = {org for _, org in sources.organizations}
    boards = [(org, b) for org, entry in load_boards().items() if org in wanted for b in boards_for(entry)]

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_collect_board, boards))

    existing = jobs.list_jobs()
    known = {_same_job_key(j["company"], j["title"]) for j in existing}
    known |= {"title|" + _same_job_key("", j["title"]) for j in existing if j["source"] == "adzuna"
              and len(j["title"].split()) >= 4}
    summary = {"started": time.time(), "boards": len(boards), "seen": 0, "kept": 0, "added": 0,
               "outside_us": 0, "errors": {}, "per_org": {}}
    for org, board, postings, error in results:
        if error:
            summary["errors"][org] = error
            continue
        kept = [p for p in postings if title_passes(p["title"], sources)]
        company = board.get("label") or clean_name(org)
        added = 0
        for p in kept:
            key = _same_job_key(company, p["title"])
            if key in known:
                continue  # same job posted for several locations, or already in your list
            known.add(key)
            if not p["description"] and board["provider"] in DESCRIBERS:
                p["description"] = DESCRIBERS[board["provider"]](p)
            if not p["description"].strip():
                continue
            if sources.us_only and not is_us_job(p.get("location", ""), p["description"]):
                summary["outside_us"] += 1
                continue
            _, is_new = jobs.add_job(
                title=p["title"], company=company, description=p["description"], url=p["url"],
                location=p.get("location", ""), salary=p.get("salary", ""), source=board["provider"],
                posted_at=p.get("posted_at", ""),
            )
            added += is_new
        summary["seen"] += len(postings)
        summary["kept"] += len(kept)
        summary["added"] += added
        n = summary["per_org"].setdefault(company, {"seen": 0, "kept": 0, "added": 0})
        n["seen"] += len(postings); n["kept"] += len(kept); n["added"] += added

    # Keyword searches (Adzuna), when a key is set in .env
    creds = adzuna.credentials()
    summary["keyword_searches"] = 0
    if creds and sources.keywords:
        for keyword in sources.keywords:
            try:
                postings = adzuna.search(keyword, creds)
            except Exception as e:
                summary["errors"][f"search: {keyword}"] = str(e)
                continue
            summary["keyword_searches"] += 1
            kept = [p for p in postings if p["company"] and title_passes(p["title"], sources) and _sports_related(p)]
            added = 0
            for p in kept:
                key = _same_job_key(p["company"], p["title"])
                # the same posting is sometimes listed under two company names ("Disney Entertainment" and
                # "The Walt Disney Company"); a long identical title is treated as the same job
                title_key = "title|" + _same_job_key("", p["title"]) if len(p["title"].split()) >= 4 else None
                if key in known or (title_key and title_key in known) or not p["description"].strip():
                    continue
                known.add(key)
                if title_key:
                    known.add(title_key)
                _, is_new = jobs.add_job(title=p["title"], company=p["company"], description=p["description"],
                                         url=p["url"], location=p["location"], salary=p["salary"],
                                         source="adzuna", posted_at=p["posted_at"])
                added += is_new
            summary["seen"] += len(postings)
            summary["kept"] += len(kept)
            summary["added"] += added
            n = summary["per_org"].setdefault(f"search: {keyword}", {"seen": 0, "kept": 0, "added": 0})
            n["seen"] += len(postings); n["kept"] += len(kept); n["added"] += added

    summary["scored"] = jobs.score_jobs() if summary["added"] else 0

    # Retrain the line classifier if enough new labels have come in since last time
    from . import line_model
    try:
        if line_model.needs_training():
            summary["line_model"] = line_model.train().get("reason", "")
    except Exception as e:  # never let this stop the job check
        summary["errors"]["line classifier"] = str(e)
    summary["finished"] = time.time()
    STATUS_FILE.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return summary


def describe(summary: dict) -> str:
    searches = summary.get("keyword_searches", 0)
    text = (f"Checked {summary['boards']} job boards" + (f" and {searches} keyword searches" if searches else "")
            + f": {summary['seen']} postings, {summary['kept']} passed the "
            f"title filter, {summary.get('outside_us', 0)} skipped as outside the US, "
            f"{summary['added']} new added to your list.")
    if summary["errors"]:
        text += f" {len(summary['errors'])} board(s) couldn't be read: " + ", ".join(summary["errors"])
    return text


if __name__ == "__main__":
    if "--if-stale" in sys.argv and not is_stale():
        print("Checked recently; skipping.")
        sys.exit(0)
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    lock = open(LOCK_FILE, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # never run two checks at once
    except BlockingIOError:
        print("A check is already running.")
        sys.exit(0)
    result = collect()
    print(describe(result))
    for org, n in sorted(result["per_org"].items(), key=lambda kv: -kv[1]["kept"]):
        if n["kept"]:
            print(f"  {org:34} {n['kept']:3} kept of {n['seen']:3}  ({n['added']} new)")
