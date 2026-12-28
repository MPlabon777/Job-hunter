"""What the user's likes and dislikes say about the jobs they want.

A like is a shortlisted job, a dislike a dismissed one. Each trait of a job (a skill, a word
in the title, the work mode, the company) leans towards whichever side shows it more often.
The result only reorders jobs that already passed the user's rules and minimum score, by at
most MAX_SHIFT points, and always comes with the traits behind it.
"""

import uuid
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import UserJobStateValue
from app.db.models import Company, JobPosting, UserJobState
from app.sources.normalize import normalize_title
from app.sources.titles import LEVEL_WORDS

MODES = {"remote": "Remote", "hybrid": "Hybrid", "onsite": "On-site"}
MAX_SHIFT = 10
MIN_SIGNALS = 3  # fewer likes and dislikes than this say too little
HISTORY = 200  # most recent choices only, so tastes can change
MIN_LEAN = 0.15
COMMON_WORDS = {"and", "of", "the", "for", "in", "to", "a", "with", "engineer"}


@dataclass
class Taste:
    leans: dict[str, float] = field(default_factory=dict)  # trait -> -1 (disliked) to 1 (liked)

    def shift(self, traits: set[str]) -> tuple[int, list[str]]:
        """Points to add or take, and the liked traits that explain a rise."""
        found = {t: self.leans[t] for t in traits if t in self.leans}
        if not found:
            return 0, []
        # Averaged over every trait, so the more a job has in common, the further it moves.
        points = round(MAX_SHIFT * sum(found.values()) / len(traits))
        liked = sorted((t for t, v in found.items() if v > 0), key=lambda t: (-found[t], t))
        return points, liked[:3] if points > 0 else []


def traits(job: JobPosting, company: str | None) -> set[str]:
    out = set(job.required_skills)
    out |= {w for w in normalize_title(job.title).split()
            if w not in LEVEL_WORDS and w not in COMMON_WORDS and len(w) > 1}
    if job.remote_type:
        out.add(MODES.get(job.remote_type, job.remote_type))
    if company:
        out.add(company)
    return out


def learn(liked: Iterable[set[str]], disliked: Iterable[set[str]]) -> Taste:
    yes, no = list(liked), list(disliked)
    if len(yes) + len(no) < MIN_SIGNALS:
        return Taste()
    up, down = Counter(t for j in yes for t in j), Counter(t for j in no for t in j)
    leans = {}
    for trait in up | down:
        # Shares are damped by one extra job on each side, so one click never dominates.
        lean = up[trait] / (len(yes) + 1) - down[trait] / (len(no) + 1)
        if abs(lean) >= MIN_LEAN:
            leans[trait] = lean
    return Taste(leans)


async def load_taste(session: AsyncSession, user_id: uuid.UUID) -> Taste:
    rows = (await session.execute(
        select(JobPosting, Company.name, UserJobState.state)
        .join(UserJobState, UserJobState.job_posting_id == JobPosting.id)
        .outerjoin(Company, Company.id == JobPosting.company_id)
        .where(UserJobState.user_id == user_id,
               UserJobState.state.in_([UserJobStateValue.SHORTLISTED,
                                       UserJobStateValue.DISMISSED]))
        .order_by(UserJobState.updated_at.desc()).limit(HISTORY))).all()
    sides: dict[bool, list[set[str]]] = {True: [], False: []}
    for job, company, state in rows:
        sides[state == UserJobStateValue.SHORTLISTED].append(traits(job, company))
    return learn(sides[True], sides[False])
