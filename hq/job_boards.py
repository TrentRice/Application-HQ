"""Find and read organizations' public job boards.

    python -m hq.job_boards discover          # find each organization's job board (one-time; re-run anytime)
    python -m hq.job_boards discover --redo   # re-check organizations already resolved

Only official public job-board APIs are used. These are published by the hiring
systems for exactly this purpose:
    Greenhouse       https://boards-api.greenhouse.io/v1/boards/{board}/jobs
    Lever            https://api.lever.co/v0/postings/{company}
    Ashby            https://api.ashbyhq.com/posting-api/job-board/{board}
    SmartRecruiters  https://api.smartrecruiters.com/v1/companies/{company}/postings
    Workable         https://apply.workable.com/api/v1/widget/accounts/{account}
    Recruitee        https://{company}.recruitee.com/api/offers/
    Teamtailor       https://{company}.teamtailor.com/jobs.rss
    Workday          a team's own Workday careers site, read only where its robots.txt allows
LinkedIn, WorkInSports and TeamWork Online are never contacted.

Results are saved in data/job_boards.json. You can edit that file by hand: set
"provider" and "board" for an organization discovery missed, list several under
"boards" (e.g. a team's baseball-operations and business boards), add a "label" to
show jobs under a different name, or set "provider": null to skip one. Entries with
"manual": true are never changed by discovery.
"""

from __future__ import annotations

import html
import json
import re
import sys
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

import requests

from .job_sources import load_sources
from .paths import DATA

BOARDS_FILE = DATA / "job_boards.json"
TIMEOUT = 10
HEADERS = {"User-Agent": "ApplicationHQ/1.0 (personal job search tool)"}

_session = requests.Session()
_session.headers.update(HEADERS)


def _get(url: str, **kw):
    """GET with polite retries when rate limited (429). Anything else (not found, a board name that
    doesn't exist, connection errors) returns right away so discovery stays fast."""
    for attempt in range(4):
        try:
            r = _session.get(url, timeout=TIMEOUT, **kw)
        except requests.RequestException:
            return None
        if r.status_code != 429:
            return r
        if attempt < 3:
            retry_after = r.headers.get("Retry-After", "") if r is not None else ""
            wait = int(retry_after) if retry_after.isdigit() and int(retry_after) > 0 else 3 * (attempt + 1)
            time.sleep(min(wait, 30))
    return r


# ---- Name handling ---------------------------------------------------------------------------

_STOP = {"the", "of", "and", "inc", "llc", "ltd", "league", "office", "includes", "co"}


def clean_name(name: str) -> str:
    """'Hudl (includes StatsBomb and Wyscout)' -> 'Hudl'; 'Major League Baseball (MLB) league office' ->
    'Major League Baseball'."""
    name = re.sub(r"\s*\(.*?\)\s*", " ", name)
    return re.sub(r"\s+league office\s*$", "", name.strip(), flags=re.IGNORECASE).strip()


def name_tokens(name: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", clean_name(name).lower().replace("é", "e"))
    return {w for w in words if w not in _STOP and len(w) > 1}


def candidate_slugs(name: str) -> list[str]:
    base = clean_name(name).lower().replace("é", "e").replace("&", "and")
    words = re.findall(r"[a-z0-9]+", base)
    slugs = ["".join(words), "-".join(words), "".join(words) + "sports"]
    if len(words) >= 2:
        slugs += ["".join(words[1:]), "-".join(words[1:]), words[-1]]  # "redsox", "sox"? -> last word kept below
    # Abbreviation in parentheses, e.g. "Pro Football Focus (PFF)"
    for abbr in re.findall(r"\(([A-Za-z]{2,6})\)", name):
        slugs.append(abbr.lower())
    out = []
    for s in slugs:
        if s and s not in out and len(s) >= 3:
            out.append(s)
    return out


def _matches_org(board_name: str, org: str) -> bool:
    """Does a job board's display name plausibly belong to this organization?"""
    have, want = name_tokens(board_name), name_tokens(org)
    if not have or not want:
        return False
    # every distinctive word of the shorter name must appear in the other
    small, big = (have, want) if len(have) <= len(want) else (want, have)
    return small <= big


# ---- Providers -------------------------------------------------------------------------------


def probe_greenhouse(slug: str, org: str):
    r = _get(f"https://boards-api.greenhouse.io/v1/boards/{slug}")
    if r is None or r.status_code != 200:
        return None
    name = r.json().get("name", "")
    return {"provider": "greenhouse", "board": slug, "board_name": name} if _matches_org(name, org) else None


def probe_lever(slug: str, org: str):
    r = _get(f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json", "limit": 1})
    if r is None or r.status_code != 200:
        return None
    # Lever doesn't return a company name; only trust slugs built from the full name
    full = "".join(re.findall(r"[a-z0-9]+", clean_name(org).lower().replace("&", "and")))
    if slug.replace("-", "") != full:
        return None
    return {"provider": "lever", "board": slug, "board_name": clean_name(org)}


def probe_ashby(slug: str, org: str):
    r = _get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
    if r is None or r.status_code != 200:
        return None
    full = "".join(re.findall(r"[a-z0-9]+", clean_name(org).lower().replace("&", "and")))
    if slug.replace("-", "") != full:
        return None
    return {"provider": "ashby", "board": slug, "board_name": clean_name(org)}


def probe_smartrecruiters(slug: str, org: str):
    r = _get(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings", params={"limit": 1})
    if r is None or r.status_code != 200:
        return None
    data = r.json()
    content = data.get("content") or []
    if not content:
        return None
    name = (content[0].get("company") or {}).get("name", "")
    return {"provider": "smartrecruiters", "board": slug, "board_name": name} if _matches_org(name, org) else None


def probe_workable(slug: str, org: str):
    r = _get(f"https://apply.workable.com/api/v1/widget/accounts/{slug}")
    if r is None or r.status_code != 200:
        return None
    data = r.json()
    # Empty accounts are often placeholders registered by someone else, so require real postings
    if not data.get("jobs") or not _matches_org(data.get("name", ""), org):
        return None
    return {"provider": "workable", "board": slug, "board_name": data.get("name", "")}


def probe_recruitee(slug: str, org: str):
    r = _get(f"https://{slug}.recruitee.com/api/offers/")
    if r is None or r.status_code != 200 or "json" not in r.headers.get("content-type", ""):
        return None
    offers = r.json().get("offers") or []
    name = offers[0].get("company_name", "") if offers else ""
    return {"provider": "recruitee", "board": slug, "board_name": name} if _matches_org(name, org) else None


def probe_teamtailor(slug: str, org: str):
    r = _get(f"https://{slug}.teamtailor.com/jobs.rss")
    if r is None or r.status_code != 200 or "rss" not in r.headers.get("content-type", ""):
        return None
    try:
        name = ET.fromstring(r.content).findtext("channel/title") or ""
    except ET.ParseError:
        return None
    return {"provider": "teamtailor", "board": slug, "board_name": name} if _matches_org(name, org) else None


# Workable rate-limits bulk lookups hard, so it isn't part of automatic discovery. Workable boards
# are added to data/job_boards.json by hand (or with `python -m hq.job_boards add`); collecting
# from a known Workable board is a single request and works fine.
PROBES = [probe_greenhouse, probe_lever, probe_ashby, probe_smartrecruiters, probe_recruitee, probe_teamtailor]


def discover_one(org: str) -> dict:
    for slug in candidate_slugs(org):
        for probe in PROBES:
            hit = probe(slug, org)
            if hit:
                return hit
    return {"provider": None, "reason": "no public job board found (may use TeamWork Online, Workday or "
                                        "its own site); cover with job alerts or 'Add a job'"}


def boards_for(entry: dict) -> list[dict]:
    """All job boards for one organization (some teams have separate departments' boards)."""
    if entry.get("boards"):
        return entry["boards"]
    return [entry] if entry.get("provider") else []


def load_boards() -> dict:
    return json.loads(BOARDS_FILE.read_text(encoding="utf-8")) if BOARDS_FILE.exists() else {}


def save_boards(boards: dict) -> None:
    BOARDS_FILE.write_text(json.dumps(dict(sorted(boards.items())), indent=2, ensure_ascii=False) + "\n",
                           encoding="utf-8")


def discover(redo: bool = False) -> dict:
    sources = load_sources()
    boards = load_boards()
    todo = [org for _, org in sources.organizations
            if (redo or not boards_for(boards.get(org, {}))) and not boards.get(org, {}).get("manual")]
    print(f"Checking {len(todo)} organization(s)...", flush=True)
    with ThreadPoolExecutor(max_workers=4) as pool:  # gentle on the hiring systems' servers
        for org, result in zip(todo, pool.map(discover_one, todo)):
            if boards.get(org, {}).get("manual"):
                continue  # never overwrite an entry you edited by hand
            boards[org] = result
    save_boards(boards)
    return boards


# ---- Reading jobs from a board -----------------------------------------------------------------


def _text(html_text: str) -> str:
    """Job descriptions arrive as HTML; turn them into readable plain text."""
    t = html.unescape(html_text or "")
    t = re.sub(r"<\s*(br|/p|/li|/h\d|/div)\s*/?>", "\n", t, flags=re.IGNORECASE)
    t = re.sub(r"<\s*li[^>]*>", "\n- ", t, flags=re.IGNORECASE)
    t = re.sub(r"<[^>]+>", "", t)
    t = html.unescape(t)
    t = re.sub(r"[ \t]+", " ", t)
    return re.sub(r"\n\s*\n+", "\n\n", t).strip()


def fetch_greenhouse(board: str) -> list[dict]:
    r = _get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs", params={"content": "true"})
    if r is None or r.status_code != 200:
        raise RuntimeError(f"Greenhouse board {board!r} returned {getattr(r, 'status_code', 'no response')}")
    out = []
    for j in r.json().get("jobs", []):
        out.append({"title": j.get("title", ""), "url": j.get("absolute_url", ""),
                    "location": (j.get("location") or {}).get("name", ""),
                    "posted_at": (j.get("updated_at") or "")[:10], "description": _text(j.get("content", ""))})
    return out


def fetch_lever(board: str) -> list[dict]:
    r = _get(f"https://api.lever.co/v0/postings/{board}", params={"mode": "json"})
    if r is None or r.status_code != 200:
        raise RuntimeError(f"Lever board {board!r} returned {getattr(r, 'status_code', 'no response')}")
    out = []
    for j in r.json():
        parts = [j.get("descriptionPlain", "")]
        for lst in j.get("lists", []):
            parts.append(lst.get("text", "") + "\n" + _text(lst.get("content", "")))
        parts.append(j.get("additionalPlain", ""))
        created = j.get("createdAt")
        out.append({"title": j.get("text", ""), "url": j.get("hostedUrl", ""),
                    "location": (j.get("categories") or {}).get("location", ""),
                    "posted_at": time.strftime("%Y-%m-%d", time.gmtime(created / 1000)) if created else "",
                    "description": "\n\n".join(p for p in parts if p).strip()})
    return out


def fetch_ashby(board: str) -> list[dict]:
    r = _get(f"https://api.ashbyhq.com/posting-api/job-board/{board}", params={"includeCompensation": "true"})
    if r is None or r.status_code != 200:
        raise RuntimeError(f"Ashby board {board!r} returned {getattr(r, 'status_code', 'no response')}")
    out = []
    for j in r.json().get("jobs", []):
        comp = ((j.get("compensation") or {}).get("compensationTierSummary") or "").split("•")[0].strip()
        out.append({"title": j.get("title", ""), "url": j.get("jobUrl", ""), "location": j.get("location", ""),
                    "posted_at": (j.get("publishedAt") or "")[:10],
                    "description": (j.get("descriptionPlain") or _text(j.get("descriptionHtml", ""))),
                    "salary": comp})
    return out


def fetch_smartrecruiters(board: str) -> list[dict]:
    out, offset = [], 0
    while True:
        r = _get(f"https://api.smartrecruiters.com/v1/companies/{board}/postings",
                 params={"limit": 100, "offset": offset})
        if r is None or r.status_code != 200:
            raise RuntimeError(f"SmartRecruiters {board!r} returned {getattr(r, 'status_code', 'no response')}")
        data = r.json()
        for j in data.get("content", []):
            loc = j.get("location") or {}
            out.append({"title": j.get("name", ""), "id": j.get("id"), "ref": j.get("ref", ""),
                        "url": f"https://jobs.smartrecruiters.com/{board}/{j.get('id')}",
                        "location": ", ".join(x for x in (loc.get("city"), loc.get("region"), loc.get("country")) if x),
                        "posted_at": (j.get("releasedDate") or "")[:10], "description": ""})
        offset += 100
        if offset >= data.get("totalFound", 0):
            break
    return out


def smartrecruiters_description(job: dict) -> str:
    """SmartRecruiters lists postings without descriptions; fetch one when it's needed."""
    r = _get(job["ref"]) if job.get("ref") else None
    if r is None or r.status_code != 200:
        return ""
    sections = ((r.json().get("jobAd") or {}).get("sections") or {})
    return "\n\n".join(_text((sections.get(k) or {}).get("text", ""))
                       for k in ("companyDescription", "jobDescription", "qualifications", "additionalInformation"))


def fetch_workable(board: str) -> list[dict]:
    r = _get(f"https://apply.workable.com/api/v1/widget/accounts/{board}", params={"details": "true"})
    if r is None or r.status_code != 200:
        raise RuntimeError(f"Workable account {board!r} returned {getattr(r, 'status_code', 'no response')}")
    out = []
    for j in r.json().get("jobs", []):
        loc = ", ".join(x for x in (j.get("city"), j.get("state"), j.get("country")) if x)
        out.append({"title": j.get("title", ""), "url": j.get("url") or j.get("shortlink", ""), "location": loc,
                    "posted_at": (j.get("published_on") or j.get("created_at") or "")[:10],
                    "description": _text(j.get("description", ""))})
    return out


def fetch_recruitee(board: str) -> list[dict]:
    r = _get(f"https://{board}.recruitee.com/api/offers/")
    if r is None or r.status_code != 200:
        raise RuntimeError(f"Recruitee {board!r} returned {getattr(r, 'status_code', 'no response')}")
    out = []
    for j in r.json().get("offers", []):
        desc = _text(j.get("description", "")) + "\n\n" + _text(j.get("requirements", ""))
        out.append({"title": j.get("title", ""), "url": j.get("careers_url", ""), "location": j.get("location", ""),
                    "posted_at": (j.get("published_at") or "")[:10], "description": desc.strip()})
    return out


def fetch_teamtailor(board: str) -> list[dict]:
    r = _get(f"https://{board}.teamtailor.com/jobs.rss")
    if r is None or r.status_code != 200:
        raise RuntimeError(f"Teamtailor {board!r} returned {getattr(r, 'status_code', 'no response')}")
    root = ET.fromstring(r.content)
    ns = {"tt": "https://teamtailor.com/locations"}
    out = []
    for item in root.iter("item"):
        locs = [el.findtext("tt:city", default="", namespaces=ns) for el in item.findall("tt:locations/tt:location", ns)]
        pub = item.findtext("pubDate") or ""
        try:
            posted = time.strftime("%Y-%m-%d", time.strptime(pub[:25].strip(), "%a, %d %b %Y %H:%M:%S"))
        except ValueError:
            posted = ""
        out.append({"title": item.findtext("title") or "", "url": item.findtext("link") or "",
                    "location": ", ".join(l for l in locs if l), "posted_at": posted,
                    "description": _text(item.findtext("description") or "")})
    return out


def _workday_parts(board: str) -> tuple[str, str, str]:
    """'sterlingmets.wd5.myworkdayjobs.com/Mets' -> (host, tenant, site)."""
    host, site = board.split("/", 1)
    return host, host.split(".")[0], site


def _workday_allowed(host: str, site: str) -> bool:
    r = _get(f"https://{host}/robots.txt")
    if r is None or r.status_code != 200:
        return True
    disallowed = [line.split(":", 1)[1].strip().strip("/").lower()
                  for line in r.text.splitlines() if line.lower().startswith("disallow")]
    return site.lower() not in disallowed and "" not in disallowed


def fetch_workday(board: str) -> list[dict]:
    """List a Workday careers site's postings. Descriptions are fetched later, only for jobs that pass
    your title filter (see workday_description), to keep requests to a minimum."""
    host, tenant, site = _workday_parts(board)
    if not _workday_allowed(host, site):
        raise RuntimeError(f"{board}: robots.txt doesn't allow automated reading")
    out, offset = [], 0
    while offset < 400:
        try:
            r = _session.post(f"https://{host}/wday/cxs/{tenant}/{site}/jobs", timeout=TIMEOUT,
                              json={"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": ""})
        except requests.RequestException as e:
            raise RuntimeError(f"Workday {board}: {e}")
        if r.status_code != 200:
            raise RuntimeError(f"Workday {board} returned {r.status_code}")
        data = r.json()
        for j in data.get("jobPostings", []):
            path = j.get("externalPath", "")
            out.append({"title": j.get("title", ""), "location": j.get("locationsText", ""), "posted_at": "",
                        "url": f"https://{host}/en-US/{site}{path}", "description": "",
                        "detail": f"https://{host}/wday/cxs/{tenant}/{site}{path}"})
        offset += 20
        if offset >= data.get("total", 0):
            break
    return out


def workday_description(job: dict) -> str:
    r = _get(job["detail"]) if job.get("detail") else None
    if r is None or r.status_code != 200:
        return ""
    info = r.json().get("jobPostingInfo") or {}
    if info.get("location") and not job.get("location"):
        job["location"] = info["location"]
    job["posted_at"] = (info.get("startDate") or "")[:10]
    return _text(info.get("jobDescription", ""))


FETCHERS = {"greenhouse": fetch_greenhouse, "lever": fetch_lever, "ashby": fetch_ashby,
            "smartrecruiters": fetch_smartrecruiters, "workable": fetch_workable, "recruitee": fetch_recruitee,
            "teamtailor": fetch_teamtailor, "workday": fetch_workday}

# Providers whose listings arrive without descriptions; fetched only for jobs that pass the title filter
DESCRIBERS = {"smartrecruiters": smartrecruiters_description, "workday": workday_description}


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "discover":
        boards = discover(redo="--redo" in sys.argv)
        found = {o: boards_for(b) for o, b in boards.items() if boards_for(b)}
        print(f"Found job boards for {len(found)} of {len(boards)} organizations:")
        for org, bl in sorted(found.items()):
            for b in bl:
                print(f"  {org:45} {b['provider']:15} {b['board']}  ({b.get('board_name', '')})")
    else:
        print(__doc__)
