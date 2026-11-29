"""Which skills your job postings ask for, how often, and what those jobs pay.

Powers the Skills tab. Each posting is checked for a fixed list of skills (grouped into
categories); a skill counts once per posting however often it's mentioned. Salaries are
annualized (hourly x 2,080) and the median is shown only when enough postings list pay.
"""

from __future__ import annotations

import re
import statistics

# (name, regex). Matching is case-insensitive unless the pattern starts with (?-i).
SKILLS: dict[str, list[tuple[str, str]]] = {
    "Languages": [
        ("Python", r"\bpython\b"), ("R", r"(?-i:(?<![A-Za-z])R(?![A-Za-z+#&'’]))"), ("SQL", r"\bsql\b"),
        ("Java", r"\bjava\b(?!script)"), ("Scala", r"\bscala\b"), ("Julia", r"(?-i:\bJulia\b)"),
        ("C++", r"\bc\+\+"), ("JavaScript", r"\bjavascript\b"), ("SAS", r"(?-i:\bSAS\b)"),
        ("MATLAB", r"\bmatlab\b"),
    ],
    "Data platforms": [
        ("Spark", r"\b(py)?spark\b"), ("Databricks", r"\bdatabricks\b"), ("Snowflake", r"\bsnowflake\b"),
        ("BigQuery", r"\bbig ?query\b"), ("Redshift", r"\bredshift\b"), ("PostgreSQL", r"\bpostgres(ql)?\b"),
        ("MySQL", r"\bmysql\b"), ("dbt", r"\bdbt\b"), ("Airflow", r"\bairflow\b"), ("Hadoop", r"\bhadoop\b"),
        ("MongoDB", r"\bmongo(db)?\b"), ("ETL pipelines", r"\betl\b|\belt\b|data pipelines?"),
    ],
    "BI & visualization": [
        ("Tableau", r"\btableau\b"), ("Power BI", r"\bpower ?bi\b"), ("Looker", r"\blooker\b"),
        ("Excel", r"(?-i:\bExcel\b)(?!\s+(as|at|in|when|by)\b)|\bmicrosoft excel\b|\bms excel\b"),
        ("Shiny", r"\bshiny\b"), ("D3", r"\bd3(\.js)?\b"), ("Dashboards", r"\bdashboards?\b"),
    ],
    "Cloud & engineering": [
        ("AWS", r"\baws\b|amazon web services"), ("GCP", r"\bgcp\b|google cloud"), ("Azure", r"\bazure\b"),
        ("Docker", r"\bdocker\b"), ("Kubernetes", r"\bkubernetes\b"), ("Git", r"\bgit(hub|lab)?\b"),
        ("APIs", r"\bapis?\b"),
    ],
    "ML & statistics": [
        ("Machine learning", r"machine learning|\bml\b"), ("Deep learning", r"deep learning|neural net"),
        ("Statistical modeling", r"\bstatistic(s|al)\b"),
        ("Regression", r"\bregression"), ("Bayesian methods", r"\bbayes"), ("Stan", r"(?-i:\bStan\b)"),
        ("PyMC", r"\bpymc"), ("Hierarchical / mixed models", r"hierarchical model|mixed[- ]effects?|multilevel"),
        ("Time series", r"time[- ]series"), ("Forecasting", r"\bforecast"), ("Causal inference", r"causal"),
        ("A/B testing", r"a/b test|experiment(s|ation)\b"), ("Simulation", r"\bsimulat"),
        ("Optimization", r"\boptimi[sz]ation\b"), ("NLP", r"\bnlp\b|natural language"),
        ("Computer vision", r"computer vision"), ("scikit-learn", r"scikit|sklearn"),
        ("PyTorch", r"\bpytorch\b"), ("TensorFlow", r"\btensorflow\b"), ("XGBoost", r"\bxgboost\b|lightgbm"),
    ],
    "Sports data": [
        ("Player tracking data", r"tracking data|player tracking|optical tracking"), ("Statcast", r"\bstatcast\b"),
        ("TrackMan", r"\btrackman\b"), ("Hawk-Eye", r"\bhawk-?eye\b"), ("KinaTrax", r"\bkinatrax\b"),
        ("Biomechanics", r"\bbiomechanic"), ("Wearables / GPS", r"\bwearables?\b|\bgps\b|catapult"),
        ("Video analysis", r"video (analysis|scouting)|synergy"), ("Scouting", r"\bscouting\b"),
        ("Player evaluation & development", r"player (evaluation|valuation|development)"), ("Projections", r"\bprojection"),
    ],
    "Communication": [
        ("Communicating to non-technical audiences", r"non-?technical|technical and non"),
        ("Presenting", r"\bpresent(ing|ations?)\b"), ("Data storytelling / visualization", r"\bvisuali[sz]"),
        ("Stakeholder collaboration", r"stakeholder|cross-functional"),
    ],
}

CATEGORIES = list(SKILLS)
_COMPILED = [(cat, name, re.compile(rx, re.IGNORECASE)) for cat, items in SKILLS.items() for name, rx in items]

JOB_TYPES = ["Full-time", "Internship", "Fellowship", "Seasonal", "Part-time", "Contract"]
_TITLE_TYPES = [
    ("Internship", r"\bintern(ship)?s?\b|\bco-?op\b"), ("Fellowship", r"\bfellow(ship)?\b"),
    ("Seasonal", r"\bseasonal\b|\btemporary\b|\b20\d\d season\b"), ("Part-time", r"part[- ]time"),
    ("Contract", r"\bcontract(or)?\b|\bfreelance\b"),
]
_BODY_TYPES = [
    ("Internship", r"\bthis (is an? )?internship\b|employment type:?\s*intern"),
    ("Seasonal", r"\bseasonal (position|role|employee|employment)\b|employment type:?\s*(seasonal|temporary)"),
    ("Part-time", r"\bpart[- ]time (position|role|employee|employment)\b|employment type:?\s*part"),
    ("Contract", r"\bcontract (position|role)\b|employment type:?\s*contract"),
]


def job_type(title: str, description: str) -> str:
    """Best guess from the title, then from explicit wording in the posting; otherwise full-time."""
    for kind, rx in _TITLE_TYPES:
        if re.search(rx, title, re.IGNORECASE):
            return kind
    for kind, rx in _BODY_TYPES:
        if re.search(rx, description, re.IGNORECASE):
            return kind
    return "Full-time"


def skills_in(text: str) -> set[str]:
    return {name for _, name, rx in _COMPILED if rx.search(text)}


def annual_salary(salary: str) -> float | None:
    """Midpoint of a salary string as a yearly figure ("$22–$25/hr" -> 47,840). None if unreadable."""
    if not salary:
        return None
    nums = []
    for m in re.finditer(r"(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*([kK])?", salary):
        v = float(m.group(1).replace(",", ""))
        nums.append(v * 1000 if m.group(2) else v)
    nums = [n for n in nums if n >= 5]
    if not nums:
        return None
    mid = sum(nums[:2]) / len(nums[:2])
    hourly = "/hr" in salary or "hour" in salary.lower() or mid < 200
    if hourly:
        mid *= 2080
    return mid if 15_000 <= mid <= 1_000_000 else None


def your_skills(profile) -> set[str]:
    """Skills that appear anywhere in your bullets, project stacks or skill pools."""
    text = " ".join([f.source + " " + " ".join(f.tools) + " " + s.stack for s, f in profile.all_facts()]
                    + [" ".join(g.pool) for g in profile.skills])
    return skills_in(text)


def summarize(job_list: list[dict], mine: set[str], min_salaries: int = 3) -> tuple[dict, list[dict]]:
    """Headline numbers and one row per skill (share of postings, count, median annual salary)."""
    found = [skills_in(j["title"] + "\n" + j["description"]) for j in job_list]
    pay = [annual_salary(j["salary"]) for j in job_list]
    listed = [p for p in pay if p]
    head = {
        "postings": len(job_list),
        "avg_skills": statistics.mean(len(f) for f in found) if found else 0.0,
        "median_salary": statistics.median(listed) if listed else None,
        "with_salary": len(listed),
    }
    rows = []
    for cat, name, _ in _COMPILED:
        idx = [i for i, f in enumerate(found) if name in f]
        if not idx:
            continue
        sal = [pay[i] for i in idx if pay[i]]
        rows.append({
            "Skill": name, "Category": cat, "Share": len(idx) / len(job_list), "Jobs": len(idx),
            "Median salary": statistics.median(sal) if len(sal) >= min_salaries else None,
            "Salaries listed": len(sal), "In your bullets": name in mine,
        })
    rows.sort(key=lambda r: (-r["Jobs"], r["Skill"]))
    return head, rows
