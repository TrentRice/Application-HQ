"""Claude's read on how well a job fits you.

    python -m hq.review <job id>

Claude reads the posting and your whole bullet bank and returns a verdict, the
reasons, what you already meet, real gaps, and which experiences to lead with.
The review is saved with the job (one request on your Claude plan per review), and
the Tailor button passes the "lead with" list to the resume writer.
"""

from __future__ import annotations

import sys
from typing import Literal

from pydantic import BaseModel

from . import jobs
from .llm import generate
from .profile import load_profile

Verdict = Literal["strong fit", "worth applying", "stretch", "skip"]


class FitReview(BaseModel):
    verdict: Verdict
    summary: str  # 2-3 sentences: the honest bottom line
    strengths: list[str]  # requirements you clearly meet, each tied to specific experience
    gaps: list[str]  # real gaps (skills, experience level, domain), not company-values text
    lead_with: list[str]  # 2-4 of your experiences/projects to emphasize, by name
    application_tip: str  # one concrete thing to do or say in the application


def _experience_text(profile) -> str:
    parts = []
    for section in profile.sections():
        head = f"## {section.title}" + (f" · {section.org}" if section.org else "") + f" ({section.dates})"
        parts.append(head)
        parts += [f"- {f.source or (f.action + ' ' + f.what)}" for f in section.facts]
    return "\n".join(parts)


def review_job(jid: str) -> dict:
    job = jobs.get_job(jid)
    if not job:
        raise SystemExit(f"No job with id {jid}")
    profile = load_profile()
    h = profile.header
    education = "; ".join(f"{e.degree}, {e.school} ({e.date})" for e in profile.education)
    prompt = f"""You are a candid career advisor for sports analytics and data science roles.
Judge how well this candidate fits this job. Be honest: a "stretch" or "skip" is more useful than false
encouragement. Base everything only on the experience below; never assume skills that aren't there.

CANDIDATE: {h.name}, {h.title}. Education: {education}.

CANDIDATE EXPERIENCE (their own bullet points):
{_experience_text(profile)}

JOB: {job['title']} at {job['company']} ({job['location'] or 'location not listed'}), level: {job['level']}.
{job['description']}

Return:
- verdict: "strong fit" (meets nearly everything, apply now), "worth applying" (meets the core, some gaps),
  "stretch" (missing important requirements or seniority), or "skip" (wrong field or far too senior).
  Weigh seniority honestly: the candidate is early-career (about 2 years of full-time analyst work plus
  co-ops, with a master's in progress).
- summary: 2-3 sentences with the bottom line.
- strengths: 3-5 requirements they clearly meet, each naming the specific experience that proves it.
- gaps: real gaps only (missing tools, methods, domain knowledge, years of experience). Ignore company
  values, culture and location text. Empty list if none.
- lead_with: 2-4 experiences or projects (by name, e.g. "CHIRP", "HR Pathfinder") to put first.
- application_tip: one specific, practical suggestion for this application."""
    review = generate(prompt, FitReview).model_dump()
    jobs.set_review(jid, review)
    return review


def focus_text(review: dict | None) -> str:
    """Guidance appended to the job description when tailoring, so the resume leads with the right work."""
    if not review or not review.get("lead_with"):
        return ""
    return ("\n\n---\nCANDIDATE FOCUS (from the fit review; not part of the posting): lead with "
            + "; ".join(review["lead_with"]) + ".")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    result = review_job(sys.argv[1])
    print(f"{result['verdict']}: {result['summary']}")
