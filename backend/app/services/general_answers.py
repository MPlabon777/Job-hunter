"""General answers for common application questions the user has no saved answer for.

The user asked for these to be answered rather than left blank. The rules keep them honest:

- "Why us", "tell us about yourself" and "anything else" get a short answer assembled from the
  job posting and the user's VERIFIED facts, quoted as they are. No LLM, so nothing can be
  invented.
- Salary and start date get a neutral "open to discussion" style answer, or a matching option
  ("Negotiable", "Flexible"). A field that needs a number is left for the user.
- Voluntary demographic questions (gender, race, ethnicity, veteran, disability, orientation)
  pick the form's own "decline to answer" option. A saved, reusable answer (for example
  race_ethnicity = "Asian") is used before this, by the field mapping.
- Anything else (relocation, criminal history, age, specific experience questions) stays with
  the user.
"""

import re
from dataclasses import dataclass

from app.agents.common.profile import CandidateProfile
from app.automation.fields import FormField
from app.db.models import JobPosting
from app.services.matching import EQUIVALENTS

SOURCE = "general_answer"

KINDS: list[tuple[str, re.Pattern[str]]] = [
    ("salary", re.compile(r"salary|compensation|desired pay|pay expectation|expected pay|"
                          r"\bctc\b|rate expectation", re.I)),
    ("start_date", re.compile(r"start date|when can you start|available to start|"
                              r"earliest (start|availability)|notice period|availability to "
                              r"start", re.I)),
    ("motivation", re.compile(r"why (do|would) you want|why are you interested|why (this|our) "
                              r"(role|company|team|position)|why us\b|why .{0,40}\bjoin|"
                              r"what (interests|excites|attracts|draws) you|interest in (this|"
                              r"the|our) (role|position|company|team)|motivat", re.I)),
    ("about_you", re.compile(r"tell us (a bit |a little )?about (yourself|you)|about yourself|"
                             r"introduce yourself|describe your(self| background)|"
                             r"professional summary|brief summary", re.I)),
    ("additional", re.compile(r"additional (information|info|comments)|anything else|"
                              r"anything (you would|you'd) like|other information|"
                              r"^comments?$", re.I)),
]
DEMOGRAPHIC = re.compile(r"\b(gender|sex|race|racial|ethnic\w*|hispanic|latin[oax]|veteran|"
                         r"disab\w*|sexual orientation|transgender|pronouns?)\b", re.I)
DECLINE = re.compile(r"decline|don.?t (wish|want)|do not (wish|want)|prefer not|rather not|"
                     r"choose not|"
                     r"not (to )?(say|answer|disclose|specif)|wish not|no answer", re.I)
NEUTRAL_SALARY = re.compile(r"negotiable|open to discuss|discuss|flexible|prefer not|"
                            r"not (to )?(say|disclose)", re.I)
NEUTRAL_START = re.compile(r"flexible|negotiable|discuss", re.I)

SALARY_TEXT = ("I'm open to discussion and flexible on compensation, and would like to "
               "understand the full package for this role.")
START_TEXT = "Flexible. I'm happy to agree on a start date that works for both sides."
ADDITIONAL_TEXT = ("Thank you for considering my application. I'm happy to go into more "
                   "detail about my experience in an interview.")


@dataclass
class GeneralAnswer:
    value: str
    kind: str


def classify(f: FormField) -> str | None:
    text = f"{f.label} {f.name.replace('_', ' ')}"
    for kind, pattern in KINDS:
        if pattern.search(text):
            return kind
    return None


def is_demographic(f: FormField) -> bool:
    return bool(DEMOGRAPHIC.search(f"{f.label} {f.name.replace('_', ' ')}"))


def _option(options: list[str], pattern: re.Pattern[str]) -> str | None:
    hits = [o for o in options if pattern.search(o)]
    return hits[0] if hits else None


def _fit(text: str, limit: int | None) -> str:
    if not limit or len(text) <= limit:
        return text
    # Cut at a sentence end that fits, else at a word boundary.
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind(".\n"))
    if end > limit // 3:
        return cut[:end + 1]
    return cut.rsplit(" ", 1)[0].rstrip(",;:")


def _matched_skills(profile: CandidateProfile, job: JobPosting | None) -> list[str]:
    if job is None:
        return []
    have = set(profile.skills)
    return [s for s in job.required_skills if s in have or EQUIVALENTS.get(s, set()) & have][:4]


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _top_bullet(profile: CandidateProfile, job: JobPosting | None) -> str | None:
    if not profile.bullets:
        return None
    if job is None:
        return profile.bullets[0].text
    from app.agents.cover_letter.agent import _top_bullets

    best = _top_bullets(profile, job, 1)
    return best[0].text if best else None


def _sentence(text: str) -> str:
    text = text.strip()
    return text if text.endswith((".", "!", "?")) else f"{text}."


def motivation(profile: CandidateProfile, job: JobPosting | None, company: str | None) -> str:
    role = f"the {job.title} role" if job else "this role"
    at = f" at {company}" if company else ""
    parts = [f"I'm interested in {role}{at} because it lines up closely with the work I do "
             "and want to keep doing."]
    skills = _matched_skills(profile, job)
    if skills:
        parts.append(f"The posting's focus on {_join(skills)} matches my hands-on experience.")
    bullet = _top_bullet(profile, job)
    if bullet:
        parts.append(f"One example from my recent work: {_sentence(bullet)}")
    parts.append(f"I'd welcome the chance to bring that experience to {company or 'your team'}.")
    return " ".join(parts)


def about_you(profile: CandidateProfile, job: JobPosting | None) -> str:
    parts: list[str] = []
    if profile.summary:
        parts.append(_sentence(profile.summary))
    elif profile.headline:
        parts.append(f"I'm a {profile.headline.strip().rstrip('.')}.")
    elif profile.jobs:
        parts.append(f"Most recently: {_sentence(profile.jobs[0].text)}")
    skills = _matched_skills(profile, job) or list(profile.skills)[:4]
    if skills:
        parts.append(f"I work mainly with {_join(skills)}.")
    bullet = _top_bullet(profile, job)
    if bullet:
        parts.append(f"For example: {_sentence(bullet)}")
    return " ".join(parts)


def answer(f: FormField, profile: CandidateProfile, job: JobPosting | None,
           company: str | None, max_length: int | None = None) -> GeneralAnswer | None:
    """A general answer for this field, or None to leave it for the user."""
    if f.kind in ("hidden", "password", "file", "checkbox", "date", "number"):
        return None
    if is_demographic(f):
        if f.kind in ("select", "radio"):
            option = _option(f.options, DECLINE)
            if option:
                return GeneralAnswer(option, "demographic_decline")
        return None
    kind = classify(f)
    if kind is None:
        return None
    if kind in ("salary", "start_date"):
        if f.kind in ("select", "radio"):
            option = _option(f.options, NEUTRAL_SALARY if kind == "salary" else NEUTRAL_START)
            return GeneralAnswer(option, kind) if option else None
        text = SALARY_TEXT if kind == "salary" else START_TEXT
        if f.kind != "textarea":  # a one-line box gets the short form
            text = "Open to discussion" if kind == "salary" else "Flexible"
        return GeneralAnswer(_fit(text, max_length), kind)
    if f.kind in ("select", "radio"):
        return None
    if kind == "additional":
        return GeneralAnswer(_fit(ADDITIONAL_TEXT, max_length), kind)
    if not profile.bullets and not profile.summary:
        return None  # nothing verified to say
    text = motivation(profile, job, company) if kind == "motivation" else about_you(profile, job)
    return GeneralAnswer(_fit(text, max_length), kind) if text else None
