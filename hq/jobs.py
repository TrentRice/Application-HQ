"""Job postings: storage (data/jobs.db) and relevance scoring.

    python -m hq.jobs score          # score new jobs, and rescore all if your profile changed
    python -m hq.jobs score --all    # rescore everything

Scoring is local and free (no Claude): the posting is split into requirement lines,
each line is matched against every fact in your profile with the same embedding
model the resume uses, and the score reflects how well your experience covers the
posting's strongest requirements. Each job also stores which of your facts matched
each requirement, and which requirements had no good match (gaps).
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import sys
import time
from contextlib import closing

from .bullets import _NUMBER_WORDS
from .paths import JOBS_DB

STATUSES = ["new", "saved", "applied", "interviewing", "offer", "rejected", "not interested"]
ACTIVE_STATUSES = ["new", "saved", "applied", "interviewing", "offer"]
FOLLOW_UP_DAYS = 14  # applied this long ago with no update -> time to follow up

# Calibration: cosine similarity between a requirement line and its best-matching fact.
# Below MATCH_FLOOR a line counts as a gap; the score maps the mean of the best lines
# from SIM_LOW (no fit) to SIM_HIGH (excellent fit) onto 0-100.
SIM_LOW = 0.35
SIM_HIGH = 0.58
MATCH_FLOOR = 0.40
TOP_LINES = 10  # how many matched requirements to show
# The score averages the posting's strongest half of its requirements (between 5 and 15 lines), so
# a long posting doesn't score higher just because it has more lines that happen to match.
SCORE_SHARE, SCORE_MIN_LINES, SCORE_MAX_LINES = 0.5, 5, 15

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id            TEXT PRIMARY KEY,
    title         TEXT NOT NULL,
    company       TEXT NOT NULL,
    location      TEXT NOT NULL DEFAULT '',
    url           TEXT NOT NULL DEFAULT '',
    salary        TEXT NOT NULL DEFAULT '',
    level         TEXT NOT NULL DEFAULT '',
    level_reason  TEXT NOT NULL DEFAULT '',
    applied_at    REAL,
    notes         TEXT NOT NULL DEFAULT '',
    review        TEXT,
    reviewed_at   REAL,
    description   TEXT NOT NULL,
    source        TEXT NOT NULL DEFAULT 'manual',
    posted_at     TEXT NOT NULL DEFAULT '',
    added_at      REAL NOT NULL,
    status        TEXT NOT NULL DEFAULT 'new',
    score         INTEGER,
    score_detail  TEXT,
    scored_for    TEXT NOT NULL DEFAULT ''
);
"""


def connect() -> sqlite3.Connection:
    JOBS_DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(JOBS_DB)
    con.row_factory = sqlite3.Row
    con.executescript(_SCHEMA)
    # Add columns introduced after a database was created, and fill them in for existing jobs
    columns = {r[1] for r in con.execute("PRAGMA table_info(jobs)")}
    if "salary" not in columns:
        con.execute("ALTER TABLE jobs ADD COLUMN salary TEXT NOT NULL DEFAULT ''")
        for r in con.execute("SELECT id, description FROM jobs").fetchall():
            con.execute("UPDATE jobs SET salary = ? WHERE id = ?", (find_salary(r[1]), r[0]))
        con.commit()
    if "level" not in columns:
        con.execute("ALTER TABLE jobs ADD COLUMN level TEXT NOT NULL DEFAULT ''")
        con.execute("ALTER TABLE jobs ADD COLUMN level_reason TEXT NOT NULL DEFAULT ''")
        for r in con.execute("SELECT id, title, description FROM jobs").fetchall():
            con.execute("UPDATE jobs SET level = ?, level_reason = ? WHERE id = ?", (*find_level(r[1], r[2]), r[0]))
        con.commit()
    for name, ddl in (("applied_at", "REAL"), ("notes", "TEXT NOT NULL DEFAULT ''"), ("review", "TEXT"),
                      ("reviewed_at", "REAL")):
        if name not in columns:
            con.execute(f"ALTER TABLE jobs ADD COLUMN {name} {ddl}")
            con.commit()
    return con


def job_id(company: str, title: str, url: str) -> str:
    key = (url.strip() or f"{company.strip().lower()}|{title.strip().lower()}")
    return hashlib.sha1(key.encode()).hexdigest()[:12]


def add_job(*, title: str, company: str, description: str, url: str = "", location: str = "",
            salary: str = "", source: str = "manual", posted_at: str = "") -> tuple[str, bool]:
    """Returns (job id, True if newly added / False if it was already there)."""
    jid = job_id(company, title, url)
    with closing(connect()) as con, con:
        exists = con.execute("SELECT 1 FROM jobs WHERE id = ?", (jid,)).fetchone()
        if exists:
            return jid, False
        con.execute(
            "INSERT INTO jobs (id, title, company, location, url, salary, level, level_reason, description, "
            "source, posted_at, added_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (jid, title.strip(), company.strip(), location.strip(), url.strip(),
             salary.strip() or find_salary(description), *find_level(title, description),
             description.strip(), source, posted_at, time.time()),
        )
    return jid, True


def list_jobs() -> list[dict]:
    with closing(connect()) as con:
        rows = con.execute("SELECT * FROM jobs ORDER BY COALESCE(score, -1) DESC, added_at DESC").fetchall()
    jobs = []
    for r in rows:
        job = dict(r)
        job["score_detail"] = json.loads(job["score_detail"]) if job["score_detail"] else None
        job["review"] = json.loads(job["review"]) if job.get("review") else None
        jobs.append(job)
    return jobs


def get_job(jid: str) -> dict | None:
    return next((j for j in list_jobs() if j["id"] == jid), None)


def set_details(jid: str, title: str, company: str, location: str) -> None:
    """Correct a job's title, organization or location; the level is re-read from the new title."""
    job = get_job(jid)
    level, reason = find_level(title, job["description"]) if job else ("Unclear", "")
    with closing(connect()) as con, con:
        con.execute("UPDATE jobs SET title = ?, company = ?, location = ?, level = ?, level_reason = ? WHERE id = ?",
                    (title.strip(), company.strip(), location.strip(), level, reason, jid))


def set_description(jid: str, description: str) -> None:
    """Replace a job's description (e.g. a short preview with the full posting); it's rescored on the next
    scoring run, and its salary and level are re-read from the new text."""
    job = get_job(jid)
    if not job:
        return
    salary = job["salary"] or find_salary(description)
    level, reason = find_level(job["title"], description)
    with closing(connect()) as con, con:
        con.execute("UPDATE jobs SET description = ?, salary = ?, level = ?, level_reason = ?, score = NULL, "
                    "score_detail = NULL WHERE id = ?", (description.strip(), salary, level, reason, jid))


def set_salary(jid: str, salary: str) -> None:
    with closing(connect()) as con, con:
        con.execute("UPDATE jobs SET salary = ? WHERE id = ?", (salary.strip(), jid))


def set_status(jid: str, status: str) -> None:
    """Change status; marking a job applied (or further along) records the date you applied."""
    if status not in STATUSES:
        raise ValueError(f"unknown status {status!r}")
    with closing(connect()) as con, con:
        con.execute("UPDATE jobs SET status = ? WHERE id = ?", (status, jid))
        if status in ("applied", "interviewing", "offer", "rejected"):
            con.execute("UPDATE jobs SET applied_at = COALESCE(applied_at, ?) WHERE id = ?", (time.time(), jid))


def set_applied_date(jid: str, when: float | None) -> None:
    with closing(connect()) as con, con:
        con.execute("UPDATE jobs SET applied_at = ? WHERE id = ?", (when, jid))


def set_notes(jid: str, notes: str) -> None:
    with closing(connect()) as con, con:
        con.execute("UPDATE jobs SET notes = ? WHERE id = ?", (notes, jid))


def set_review(jid: str, review: dict) -> None:
    with closing(connect()) as con, con:
        con.execute("UPDATE jobs SET review = ?, reviewed_at = ? WHERE id = ?",
                    (json.dumps(review, ensure_ascii=False), time.time(), jid))


def follow_up_due(job: dict) -> bool:
    """Applied a while ago and still just "applied": worth a follow-up."""
    return (job["status"] == "applied" and job.get("applied_at") is not None
            and time.time() - job["applied_at"] > FOLLOW_UP_DAYS * 86400)


def delete_job(jid: str) -> None:
    with closing(connect()) as con, con:
        con.execute("DELETE FROM jobs WHERE id = ?", (jid,))


# ---- Salary ----------------------------------------------------------------------------------

_CUR = r"(?:US\$|CA\$|C\$|CAD\s?\$?|USD\s?\$?|\$)"
_NUM = r"\d{1,3}(?:,\d{3})+(?:\.\d{2})?|\d+(?:\.\d+)?\s?[kK]\b|\d+(?:\.\d{2})?"
_PERIOD = (r"(?:\s*(?:/|per|an|a)\s*(?P<period>hour|hr|year|yr|annum|month|week)\b|"
           r"\s+(?P<period2>annually|hourly|yearly))?")
_RANGE = re.compile(
    rf"(?P<a>{_CUR}\s?(?:{_NUM}))\s*(?:-|–|—|to)\s*(?P<b>{_CUR}?\s?(?:{_NUM})){_PERIOD}", re.IGNORECASE)
_SINGLE = re.compile(rf"(?P<a>{_CUR}\s?(?:{_NUM})){_PERIOD}", re.IGNORECASE)
_PAY_WORDS = re.compile(r"salary|compensation|pay\b|pay range|base|wage|hourly|annual|per year|per hour",
                        re.IGNORECASE)
_PERIOD_SHORT = {"hour": "/hr", "hr": "/hr", "hourly": "/hr", "year": "/yr", "yr": "/yr", "annum": "/yr",
                 "annually": "/yr", "yearly": "/yr", "month": "/mo", "week": "/wk"}


def _money(text: str) -> str:
    text = re.sub(r"\s+", "", text)
    text = re.sub(r"^(USD|US\$)", "$", text, flags=re.IGNORECASE)
    text = re.sub(r"^(CAD\$?|CA\$|C\$)", "CA$", text, flags=re.IGNORECASE)
    return text if text[:1] in "$C" else "$" + text


def _amount(text: str) -> float:
    """'$85K' -> 85000, '$130.00' -> 130."""
    digits = re.sub(r"[^\d.kK]", "", text)
    mult = 1000 if digits[-1:].lower() == "k" else 1
    try:
        return float(digits.rstrip("kK")) * mult
    except ValueError:
        return 0


def find_salary(description: str) -> str:
    """The pay listed in a posting, e.g. "$70,000–$90,000/yr" or "$25–$30/hr"; "" if none.
    Single amounts only count when pay wording is nearby, so a "$5M budget" isn't mistaken for salary."""
    m = _RANGE.search(description)
    if m and not (m.group("period") or m.group("period2")) and _amount(m.group("b")) < 1000:
        m = None  # e.g. "$10 - $20 off" is not a salary
    if m:
        period = m.group("period") or m.group("period2")
        b = _money(m.group("b"))
        return f"{_money(m.group('a'))}–{b}{_PERIOD_SHORT.get((period or '').lower(), '')}"
    for m in _SINGLE.finditer(description):
        period = m.group("period") or m.group("period2")
        context = description[max(0, m.start() - 60): m.end() + 20]
        if period or (_PAY_WORDS.search(context) and _amount(m.group("a")) >= 1000):
            return f"{_money(m.group('a'))}{_PERIOD_SHORT.get((period or '').lower(), '')}"
    return ""


# ---- Experience level ------------------------------------------------------------------------

LEVELS = ["Intern", "Entry", "Mid", "Senior", "Lead/Manager", "Director+", "Unclear"]

_TITLE_LEVELS = [  # checked in order; the first match wins
    ("Intern", r"\bintern(ship)?\b|\bco-?op\b|\bfellow(ship)?\b|\bapprentice"),
    ("Director+", r"\bdirector\b|\bvice president\b|\bvp\b|\bhead of\b|\bchief\b|\bsvp\b|\bevp\b"),
    ("Lead/Manager", r"\bmanager\b|\blead\b|\bprincipal\b|\bstaff\b|\bsupervisor\b"),
    ("Senior", r"\bsenior\b|\bsr\.?\b|\b(iii|iv|3|4)\s*$|\bexpert\b"),
    ("Mid", r"\b(ii|2)\s*$|\bmid[- ]level\b|\bintermediate\b"),
    ("Entry", r"\bjunior\b|\bjr\.?\b|\bassociate\b|\bassistant\b|\bcoordinator\b|\bentry[- ]level\b|"
              r"\bgraduate\b|\b(i|1)\s*$|\btrainee\b"),
]
_ENTRY_WORDS = re.compile(r"early[- ]career|entry[- ]level|recent (college )?grad|new grad|no experience required|"
                          r"0\s*(-|–|to)\s*[12]\s*years?", re.IGNORECASE)
_YEARS = re.compile(
    r"(?P<n>\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten)\s*\+?\s*"
    r"(?:(?:-|–|to)\s*\d{1,2}\s*)?\+?\s*(?:or more\s+)?years?(?:'|’)?\s+(?:of\s+)?"
    r"(?:\w+\s+){0,4}?(?:experience|work)", re.IGNORECASE)


def find_level(title: str, description: str) -> tuple[str, str]:
    """(level, reason) for a posting, e.g. ("Entry", "title says “Junior”")."""
    for level, pattern in _TITLE_LEVELS:
        m = re.search(pattern, title, re.IGNORECASE)
        if m:
            return level, f"title says “{m.group(0).strip()}”"
    years = []
    for m in _YEARS.finditer(description):
        n = m.group("n").lower()
        years.append(int(_NUMBER_WORDS.get(n, n)))
    if years:
        y = min(years)  # the minimum asked for is the best read on the level
        level = "Entry" if y <= 1 else "Mid" if y <= 4 else "Senior" if y <= 7 else "Lead/Manager"
        return level, f"asks for {y}+ years of experience"
    m = _ENTRY_WORDS.search(description)
    if m:
        return "Entry", f"description says “{m.group(0)}”"
    return "Unclear", "no title or experience clues"


# ---- Scoring ---------------------------------------------------------------------------------

_BOILERPLATE = re.compile(
    r"equal opportunity|eeo|reasonable accommodation|benefits|401\(k\)|paid time off|pto|"
    r"background check|e-verify|privacy|disability|veteran|salary range|pay range|compensation|"
    r"apply now|click here|all qualified applicants",
    re.IGNORECASE,
)
_REQUIREMENT_HINT = re.compile(
    # qualification wording only; words like "ability" or "strong" also appear in company-values text
    r"experience (with|in|using)|knowledge of|proficien|familiar(ity)? with|degree in|"
    r"understanding of|background in|expertise in|\(using|\b(python|r|sql|stan|pymc|tableau|spark)\b",
    re.IGNORECASE,
)


# Tools and methods worth flagging when a posting asks for them and your experience never mentions them.
TOOL_TERMS = [
    "Python", "SQL", "Stan", "PyMC", "Julia", "Scala", "Java", "C++", "JavaScript", "TypeScript",
    "Tableau", "Power BI", "Looker", "Excel", "Spark", "Hadoop", "Databricks", "Snowflake", "BigQuery",
    "Redshift", "dbt", "Airflow", "AWS", "GCP", "Azure", "Docker", "Kubernetes", "Git",
    "PostgreSQL", "MySQL", "MongoDB", "PyTorch", "TensorFlow", "scikit-learn", "XGBoost", "LightGBM",
    "Bayesian", "hierarchical model", "mixed model", "survival analysis", "causal inference",
    "A/B testing", "time series", "NLP", "computer vision", "reinforcement learning", "simulation",
    "optimization", "Statcast", "TrackMan", "Hawk-Eye", "Synergy", "Sportlogiq", "Catapult",
]


def missing_tools(description: str, profile) -> list[str]:
    """Tools/methods named in the posting that appear nowhere in your facts or skill pools."""
    mine = " ".join(
        [f.source + " " + " ".join(f.tools) + " " + s.stack for s, f in profile.all_facts()]
        + [" ".join(g.pool) for g in profile.skills]
    ).lower()
    out = []
    for term in TOOL_TERMS:
        pattern = r"(?<![A-Za-z])" + re.escape(term.lower()) + r"s?(?![A-Za-z])"
        if re.search(pattern, description.lower()) and not re.search(pattern, mine):
            out.append(term)
    return out


def requirement_lines(description: str) -> list[str]:
    """Break a posting into candidate requirement lines (bullets and sentences)."""
    text = description.replace("\r", "\n")
    pieces: list[str] = []
    for line in text.split("\n"):
        line = line.strip(" \t•·-*–●▪◦")
        if not line:
            continue
        # long paragraphs: split into sentences
        parts = re.split(r"(?<=[.!?])\s+(?=[A-Z])", line) if len(line.split()) > 40 else [line]
        pieces += [p.strip() for p in parts]
    out, seen = [], set()
    for p in pieces:
        words = len(p.split())
        if words < 4 or words > 60 or _BOILERPLATE.search(p) or p.lower() in seen:
            continue
        seen.add(p.lower())
        out.append(p)
    return out[:80]


# ---- Lines that aren't requirements -------------------------------------------------------------
# Company values, mission statements, locations and intro lines aren't skills, so they're left out
# of the score, the matched count and the gap lists. Conditions (schedule, travel, work
# authorization) are also left out of the score but flagged, since some of them may matter to you.

_CULTURE_EXAMPLES = [
    "Our core values are integrity, teamwork, respect and excellence.",
    "We want people who like to have fun, stay positive and enjoy the process.",
    "Our vision is to become the best organization in professional sports.",
    "Our mission is to inspire fans and strengthen our community.",
    "Ability to thrive in a fast-paced, collaborative environment.",
    "We lead with curiosity and humility and seek growth from every experience.",
    "Deep alignment with the organization's values and vision.",
    "We do the right thing, act with honesty and accountability, and treat everyone with respect.",
    "We embrace challenges, prepare relentlessly and love to compete.",
    "Join a passionate team and be part of something bigger than yourself.",
    "Self-starter with a positive attitude, high energy and strong work ethic.",
    "We are committed to diversity, equity and inclusion in our workplace.",
]
_CONDITION_EXAMPLES = [
    "Availability to work nights, weekends and holidays as needed.",
    "Must be authorized to work in the United States without sponsorship.",
    "Ability to travel up to 25% of the time.",
    "Valid driver's license and reliable transportation required.",
    "This is a full-time, on-site position.",
    "Must be able to lift up to 25 pounds and stand for extended periods.",
]
_REQUIREMENT_EXAMPLES = [
    "Experience building statistical and machine learning models in Python or R.",
    "Proficiency with SQL and building data pipelines.",
    "Bachelor's or Master's degree in statistics, data science or a related field.",
    "Communicate technical findings to coaches, executives and non-technical stakeholders.",
    "Build forecasts and projections of player performance.",
    "Experience with model evaluation, cross-validation and probabilistic forecasting.",
    "Strong project management skills and ability to manage multiple priorities.",
    "Make decisions under uncertainty using data and probability.",
    "Develop dashboards and reports in Tableau or Power BI.",
    "Knowledge of baseball, hockey or football analytics.",
]
_LOCATION = re.compile(
    r"\b\d{5}(-\d{4})?\b|^[A-Z][A-Za-z .'-]+,\s*[A-Z]{2}\b.*\b(USA|United States|Canada)\b", re.IGNORECASE)
_MARGIN = 0.05  # how much closer to the culture/condition examples a line must be than to the requirement ones
_FLOOR = 0.35

_example_cache: dict = {}


def _examples():
    import numpy as np

    from .index import _embedder

    if not _example_cache:
        for name, texts in (("culture", _CULTURE_EXAMPLES), ("condition", _CONDITION_EXAMPLES),
                            ("requirement", _REQUIREMENT_EXAMPLES)):
            e = np.asarray(_embedder().encode(texts), dtype="float32")
            _example_cache[name] = e / (np.linalg.norm(e, axis=1, keepdims=True) + 1e-9)
    return _example_cache


def classify_lines(lines: list[str], emb) -> list[str]:
    """For each line: "" (a requirement), or why it isn't counted:
    "location", "intro", "company values", or "condition"."""
    ex = _examples()
    culture = (emb @ ex["culture"].T).max(axis=1)
    condition = (emb @ ex["condition"].T).max(axis=1)
    requirement = (emb @ ex["requirement"].T).max(axis=1)
    out = []
    for i, line in enumerate(lines):
        if _LOCATION.search(line):
            out.append("location")
        elif line.rstrip().endswith(":"):
            out.append("intro")
        elif condition[i] >= culture[i] and condition[i] > requirement[i] + _MARGIN and condition[i] > _FLOOR:
            out.append("condition")
        elif culture[i] > requirement[i] + _MARGIN and culture[i] > _FLOOR:
            out.append("company values")
        else:
            out.append("")
    return out


def _fact_matrix(profile):
    import numpy as np

    from .index import COLLECTION, _db, ensure_current

    ensure_current(profile)
    got = _db().get_collection(COLLECTION).get(include=["embeddings"])
    ids = got["ids"]
    m = np.asarray(got["embeddings"], dtype="float32")
    m /= np.linalg.norm(m, axis=1, keepdims=True) + 1e-9
    return ids, m


def score_description(description: str, profile, fact_ids, fact_matrix) -> tuple[int, dict]:
    import numpy as np

    from .index import _embedder

    lines = requirement_lines(description)
    if not lines:
        return 0, {"matches": [], "gaps": [], "note": "No requirement lines found in the description."}
    emb = np.asarray(_embedder().encode(lines), dtype="float32")
    emb /= np.linalg.norm(emb, axis=1, keepdims=True) + 1e-9
    kinds = classify_lines(lines, emb)
    excluded = [{"requirement": l, "reason": k} for l, k in zip(lines, kinds) if k]
    keep = [i for i, k in enumerate(kinds) if not k]
    if not keep:
        return 0, {"matches": [], "gaps": [], "excluded": excluded,
                   "note": "No requirement lines found in the description."}
    lines = [lines[i] for i in keep]
    emb = emb[keep]

    sims = emb @ fact_matrix.T  # lines x facts
    best_idx = sims.argmax(axis=1)
    best = sims.max(axis=1)

    order = np.argsort(-best)
    k = min(SCORE_MAX_LINES, max(SCORE_MIN_LINES, int(np.ceil(SCORE_SHARE * len(lines)))))
    raw = float(best[order[:k]].mean())
    score = int(round(100 * min(1.0, max(0.0, (raw - SIM_LOW) / (SIM_HIGH - SIM_LOW)))))

    facts = {f.id: (s, f) for s, f in profile.all_facts()}

    def fact_label(fid: str) -> str:
        sec, fact = facts[fid]
        return f"{sec.title}{' · ' + sec.org if sec.org else ''}: {fact.source or fact.what}"

    matches = [
        {"requirement": lines[i], "similarity": round(float(best[i]), 3), "fact": fact_label(fact_ids[best_idx[i]])}
        for i in order[:TOP_LINES] if best[i] >= MATCH_FLOOR
    ]
    # Gaps: requirement-sounding lines your experience doesn't cover well
    gaps = [
        {"requirement": lines[i], "similarity": round(float(best[i]), 3)}
        for i in np.argsort(best) if best[i] < MATCH_FLOOR and _REQUIREMENT_HINT.search(lines[i])
    ][:6]
    covered = int((best >= MATCH_FLOOR).sum())
    # Every counted line, in the posting's order, with its closest fact: powers the full breakdown in the app
    all_lines = [
        {"requirement": lines[i], "similarity": round(float(best[i]), 3),
         "matched": bool(best[i] >= MATCH_FLOOR), "fact": fact_label(fact_ids[best_idx[i]])}
        for i in range(len(lines))
    ]
    return score, {"matches": matches, "gaps": gaps, "missing_tools": missing_tools(description, profile),
                   "requirements": len(lines), "covered": covered, "raw": round(raw, 3), "lines": all_lines,
                   "excluded": excluded}


def score_jobs(rescore_all: bool = False) -> int:
    from .profile import load_profile

    profile = load_profile()
    fingerprint = profile.fingerprint()
    with closing(connect()) as con:
        if rescore_all:
            rows = con.execute("SELECT id, description FROM jobs").fetchall()
        else:
            rows = con.execute(
                "SELECT id, description FROM jobs WHERE score IS NULL OR scored_for != ?", (fingerprint,)
            ).fetchall()
    if not rows:
        return 0
    fact_ids, matrix = _fact_matrix(profile)
    with closing(connect()) as con, con:
        for r in rows:
            score, detail = score_description(r["description"], profile, fact_ids, matrix)
            con.execute(
                "UPDATE jobs SET score = ?, score_detail = ?, scored_for = ? WHERE id = ?",
                (score, json.dumps(detail, ensure_ascii=False), fingerprint, r["id"]),
            )
    return len(rows)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "score":
        n = score_jobs(rescore_all="--all" in sys.argv)
        print(f"Scored {n} job(s).")
    else:
        print(__doc__)
