"""How strong the verified profile is as a resume, out of 100, and what would raise it.

Rule-based, so the score is the same every time and each lost point has a stated reason.
Skills are compared with what the jobs in the user's own list ask for.
"""

import re
import uuid
from collections import Counter

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.common.profile import CandidateProfile, load_profile
from app.db.enums import UserJobStateValue
from app.db.models import JobMatch, JobPosting, UserJobState
from app.services.matching import EQUIVALENTS

NUMBER = re.compile(r"\d")
WEAK_START = re.compile(r"^\W*(responsible for|worked on|helped|assisted|duties|involved in|"
                        r"participated|tasked with|was |were |did )", re.I)
SAMPLE_JOBS = 200
MIN_JOBS_FOR_DEMAND = 5


class ScoreItem(BaseModel):
    key: str
    label: str
    points: int
    max_points: int
    tip: str | None = None  # None when nothing is missing
    examples: list[str] = []


class SkillDemand(BaseModel):
    skill: str
    percent: int  # of the user's matching jobs that ask for it
    have: bool


class ResumeScore(BaseModel):
    score: int
    items: list[ScoreItem]
    demand: list[SkillDemand]
    jobs_compared: int


def _share(part: int, whole: int) -> float:
    return part / whole if whole else 0.0


def score(profile: CandidateProfile, demand: list[SkillDemand]) -> list[ScoreItem]:
    items: list[ScoreItem] = []

    def add(key: str, label: str, maximum: int, share: float, tip: str,
            examples: list[str] | None = None) -> None:
        points = round(maximum * min(1.0, max(0.0, share)))
        full = points == maximum
        items.append(ScoreItem(key=key, label=label, points=points, max_points=maximum,
                               tip=None if full else tip, examples=[] if full
                               else (examples or [])[:3]))

    contact = {"name": profile.name, "email": profile.contact_email, "phone": profile.phone,
               "location": profile.location, "LinkedIn link": profile.linkedin_url}
    missing = [k for k, v in contact.items() if not v]
    add("contact", "Contact details", 10, 1 - len(missing) / len(contact),
        f"Add your {', '.join(missing)}.")
    add("summary", "Headline and summary", 10,
        (bool(profile.headline) + bool(profile.summary)) / 2,
        "Add a headline and two or three lines on what you do best.")

    dated = [j for j in profile.jobs if j.payload.get("start")]
    add("dates", "Jobs with dates", 10, _share(len(dated), len(profile.jobs)),
        "Give each job a start and end month." if profile.jobs else "Add your work history.",
        [j.text for j in profile.jobs if j not in dated])
    lines = Counter(b.parent_id for b in profile.bullets)
    thin = [j.text for j in profile.jobs if lines[j.id] < 3]
    add("detail", "Detail for each job", 15,
        _share(sum(min(lines[j.id], 3) for j in profile.jobs), 3 * len(profile.jobs)),
        "Aim for at least three lines about what you did in each job.", thin)

    texts = [b.text for b in profile.bullets]
    plain = [t for t in texts if not NUMBER.search(t)]
    # Half the lines with a number is already strong.
    add("numbers", "Results with numbers", 20, 2 * _share(len(texts) - len(plain), len(texts)),
        "Where you know the real figure (time saved, tests written, people helped), add it. "
        "Never guess one.", plain)
    weak = [t for t in texts if WEAK_START.match(t)]
    add("verbs", "Strong openings", 10, _share(len(texts) - len(weak), len(texts)),
        "Start each line with what you did, such as \"Built\" or \"Cut\", not \"Responsible "
        "for\".", weak)
    long = [t for t in texts if len(t.split()) > 35]
    add("length", "Easy to skim", 5, _share(len(texts) - len(long), len(texts)),
        "Shorten lines over 35 words, or split them.", long)

    if demand:
        lacking = [d.skill for d in demand if not d.have]
        add("skills", "Skills your jobs ask for", 15,
            _share(sum(d.percent for d in demand if d.have), sum(d.percent for d in demand)),
            "These come up in your matching jobs but not in your profile. Add only the ones "
            "you have really used.", lacking[:3])
    else:
        add("skills", "Skills listed", 15, len(profile.skills) / 10,
            "List at least ten skills you have really used.")
    add("education", "Education or certificates", 5,
        bool(profile.education or profile.certifications),
        "Add your education or any certificates.")
    return items


async def skill_demand(session: AsyncSession, user_id: uuid.UUID,
                       profile: CandidateProfile) -> tuple[list[SkillDemand], int]:
    """The skills most asked for in the user's own matching jobs."""
    rows = (await session.scalars(
        select(JobPosting.required_skills)
        .join(UserJobState, UserJobState.job_posting_id == JobPosting.id)
        .join(JobMatch, (JobMatch.job_posting_id == JobPosting.id)
              & (JobMatch.user_id == user_id))
        .where(UserJobState.user_id == user_id, JobMatch.hard_filter_passed.is_(True),
               JobPosting.duplicate_of_id.is_(None),
               UserJobState.state.notin_([UserJobStateValue.DISMISSED,
                                          UserJobStateValue.EXCLUDED]))
        .order_by(JobMatch.score.desc().nulls_last(), JobPosting.id).limit(SAMPLE_JOBS))).all()
    listed = [set(skills) for skills in rows if skills]
    if len(listed) < MIN_JOBS_FOR_DEMAND:
        return [], len(listed)
    have = set(profile.skills)
    counts = Counter(s for skills in listed for s in skills)
    return [SkillDemand(skill=s, percent=round(100 * n / len(listed)),
                        have=s in have or bool(EQUIVALENTS.get(s, set()) & have))
            for s, n in sorted(counts.items(), key=lambda c: (-c[1], c[0]))[:12]], len(listed)


async def resume_score(session: AsyncSession, user_id: uuid.UUID) -> ResumeScore:
    profile = await load_profile(session, user_id)
    demand, compared = await skill_demand(session, user_id, profile)
    items = score(profile, demand)
    return ResumeScore(score=sum(i.points for i in items), items=items, demand=demand,
                       jobs_compared=compared)
