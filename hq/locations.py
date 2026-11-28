"""Is a job in the United States? Used to keep collected jobs US-only (see data/job_sources.md)."""

from __future__ import annotations

import re

US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts",
    "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana",
    "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico",
    "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
    "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}
_US_WORDS = re.compile(r"\b(united states|usa|u\.s\.a?\.?|america)\b", re.IGNORECASE)
_STATE_CODE = re.compile(r"(?:^|,\s*|\s)(" + "|".join(US_STATES) + r")(?:\s+\d{5})?(?:\s*,|\s|$)")  # case-sensitive
_STATE_NAME = re.compile(r"\b(" + "|".join(sorted(US_STATES.values(), key=len, reverse=True)) + r")\b",
                         re.IGNORECASE)
_ISO_CODE = re.compile(r",\s*([a-z]{2})\s*$")  # Sportradar-style lowercase country codes: "Vienna, at"
_NON_US = re.compile(
    r"\b(canada|united kingdom|england|scotland|ireland|germany|austria|denmark|norway|sweden|finland|"
    r"netherlands|belgium|france|spain|portugal|italy|switzerland|poland|czech|slovenia|slovakia|croatia|"
    r"serbia|bulgaria|romania|hungary|greece|turkey|estonia|latvia|lithuania|ukraine|israel|india|china|"
    r"japan|korea|singapore|philippines|australia|new zealand|brazil|argentina|uruguay|colombia|mexico|"
    r"south africa|uae|dubai|qatar|london|toronto|vancouver|montreal|sofia|ljubljana|vienna|madrid|"
    r"manila|tallinn|dublin|amsterdam|berlin|paris|sydney|melbourne)\b", re.IGNORECASE)


def _part_is_us(part: str) -> bool | None:
    """True/False for one location; None if it can't tell."""
    p = part.strip()
    if not p:
        return None
    if _US_WORDS.search(p) or re.search(r",\s*us\s*$", p):
        return True
    m = _ISO_CODE.search(p)
    if m and m.group(1) != "us":
        return False
    if _NON_US.search(p):
        return False
    if _STATE_CODE.search(p) or _STATE_NAME.search(p):
        return True
    return None


def is_us_job(location: str, description: str = "") -> bool:
    """Keep the job if any of its locations is in the US. If the location is unclear
    ("Remote", "Multiple MLB Markets", a city with no country), look for US signals in the posting."""
    verdicts = [_part_is_us(p) for p in re.split(r";|\|", location or "")]
    if any(v is True for v in verdicts):
        return True
    if any(v is False for v in verdicts):
        return False
    text = description or ""
    us = len(_US_WORDS.findall(text)) + len(_STATE_NAME.findall(text))
    non_us = len(_NON_US.findall(text))
    return us > 0 and us >= non_us
