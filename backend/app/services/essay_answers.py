"""Drafts for open-ended application questions ("Tell us about a time you...", "How do you
approach...?") that no saved answer covers.

The user asked not to write these by hand. The rules keep the drafts honest:

- A draft is built only from the user's VERIFIED facts (resume bullets and projects), quoted
  as they are, plus the skills the question names that the user verifiably has. No LLM, so
  nothing can be invented.
- A question is drafted only when the facts are clearly relevant to it: at least two of the
  question's own content words appear in one fact, or it names a skill the user has.
- When the question names a technology or tool that no verified fact mentions (for example
  "Kafka"), nothing is drafted and the question goes to the user, saying why.
- Every draft is marked as one: the extension outlines it on the page and lists it in the
  panel as "check before you submit".
"""

import re
from dataclasses import dataclass

from app.agents.common.profile import CandidateProfile, FactRef
from app.answers.catalog import ALWAYS_ASK
from app.automation.fields import FormField
from app.automation.mapping import SENSITIVE
from app.services.matching import EQUIVALENTS
from app.sources.normalize import extract_skills

SOURCE = "drafted_answer"

# Wording that asks for a written answer.
PROMPT = re.compile(
    r"\?\s*$|^(please\s+)?(describe|tell|explain|share|walk|give|provide|discuss|outline|"
    r"talk|summari[sz]e|elaborate|detail)\b|^(how|what|why|when|which|where)\b|"
    r"\b(a time (when|that|you)|an example of|an instance)\b", re.I)
# Questions that want a fact the user must give (a name, a link, a number) or a legal answer.
NOT_ESSAY = re.compile(
    r"\b(url|link|website|linkedin|github|portfolio|referr\w*|who referred|name of|full name|"
    r"address|phone|e-?mail|salary|compensation|start date|notice period|how did you hear|"
    r"where did you (hear|find)|years of experience|how many years|gpa|graduat\w*|"
    r"certif\w* (number|id)|license|signature|sign here|password)\b", re.I)

STOP = set("""a an the and or but if then so of to in on at by for with from into about as is are
was were be been being do does did done have has had having i me my mine we our us you your
yours they them their it its this that these those there here what which who whom whose when
where why how can could would should will shall may might must please tell describe explain
share give provide walk us through example examples time times instance situation experience
experiences work worked working job role position company team any some more most other such
own very just also than too not no yes up out over under again further once both each few all
one two three first last new like want wanted get got make made take took know knew think
thought let see seen use used using way ways approach approached handle handled ensure
ensured""".split())

# Capitalised words that are ordinary English, not a technology the user must have.
COMMON_CAPS = set("""I I'm I've US USA U.S. America American United States English Please Tell
Describe Explain Share Give Provide What Why How When Which Where Who Our We You Your If In On
At For With Monday Tuesday Wednesday Thursday Friday Saturday Sunday January February March
April May June July August September October November December QA""".split())

CLOSE = "I'm happy to go into more detail in an interview."


@dataclass
class EssayDraft:
    value: str | None  # None: leave it for the user
    reason: str | None = None  # why, when there is no draft


def _stem(word: str) -> str:
    w = word.lower()
    for suffix in ("ing", "ed", "es", "s"):
        if len(w) > len(suffix) + 3 and w.endswith(suffix):
            return w[: -len(suffix)]
    return w


def _words(text: str) -> set[str]:
    return {_stem(w) for w in re.findall(r"[A-Za-z][A-Za-z+#.\-]{2,}", text)
            if w.lower() not in STOP}


def is_essay(f: FormField, max_length: int | None) -> bool:
    long_box = f.kind == "textarea" or (f.kind == "text" and (max_length or 0) >= 300)
    label = f.label.strip()
    if not long_box or len(label) < 12:
        return False
    if SENSITIVE.search(label) or ALWAYS_ASK.search(label) or NOT_ESSAY.search(label):
        return False
    return bool(PROMPT.search(label))


def _unsupported_names(question: str, profile: CandidateProfile, company: str | None) -> list[str]:
    """Technologies or tools the question names that no verified fact mentions."""
    facts = " ".join(profile.fact_texts.values()) + " " + " ".join(profile.skills)
    known = facts.lower()
    skip = {w.lower() for w in COMMON_CAPS} | {w.lower() for w in re.findall(r"\w+", company or "")}
    out: list[str] = []
    words = re.findall(r"\S+", question)
    tokens = []
    for i, raw in enumerate(words):
        if i == 0 or words[i - 1].endswith((".", "?", "!", ":")):
            continue  # a capital that only starts a sentence
        t = raw.strip("()[]{},;:!?\"'“”‘’")
        t = t[:-1] if t.endswith(".") else t
        if re.fullmatch(r"[A-Z][A-Za-z0-9+#.]*", t) or re.fullmatch(r"[a-z]+[A-Z]\w*", t):
            tokens.append(t)
    for t in tokens:
        if t.lower() in skip or t.lower() in known:
            continue
        if t not in out:
            out.append(t)
    for skill in extract_skills(question):
        has = skill in profile.skills or EQUIVALENTS.get(skill, set()) & set(profile.skills)
        if not has and skill.lower() not in known and skill not in out:
            out.append(skill)
    return out


def _skills_named(question: str, profile: CandidateProfile) -> list[str]:
    """The user's verified skills the question asks about, by name or by category ("test
    automation" asks about Playwright and Selenium if the user has them)."""
    q = question.lower()
    out = [s for s in profile.skills if re.search(rf"(?<!\w){re.escape(s.lower())}(?!\w)", q)]
    for skill in extract_skills(question):
        for s in sorted(EQUIVALENTS.get(skill, set()) & set(profile.skills)):
            if s not in out:
                out.append(s)
    return out


def _sentence(text: str) -> str:
    text = text.strip()
    return text if text.endswith((".", "!", "?")) else f"{text}."


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _fit(text: str, limit: int | None) -> str:
    if not limit or len(text) <= limit:
        return text
    cut = text[:limit]
    end = cut.rfind(". ")
    return cut[: end + 1] if end > limit // 3 else cut.rsplit(" ", 1)[0].rstrip(",;:")


def draft(f: FormField, profile: CandidateProfile, company: str | None,
          max_length: int | None = None) -> EssayDraft:
    question = f.label.strip()
    missing = _unsupported_names(question, profile, company)
    if missing:
        return EssayDraft(None, f"Your verified experience doesn't mention {_join(missing[:3])}; "
                                "answer this one yourself")
    target = _words(question)
    named = _skills_named(question, profile)
    facts: list[FactRef] = [*profile.bullets, *profile.projects]
    scored: list[tuple[int, int, FactRef]] = []
    for i, fact in enumerate(facts):
        overlap = len(target & _words(fact.text))
        skill_hits = sum(1 for s in named if s.lower() in fact.text.lower())
        score = overlap + 2 * skill_hits
        if score:
            scored.append((score, -i, fact))
    scored.sort(reverse=True)
    best = [fact for score, _, fact in scored if score >= 2][:2]
    if not best and not named:
        return EssayDraft(None, "Your verified experience doesn't clearly cover this question; "
                                "answer it yourself")
    parts: list[str] = []
    if named:
        parts.append(f"I've worked hands-on with {_join(named[:4])}.")
    if best:
        parts.append(f"A relevant example from my work: {_sentence(best[0].text)}")
        if len(best) > 1:
            parts.append(f"I also {_lower_first(best[1].text)}" if _verb_first(best[1].text)
                         else f"Also: {_sentence(best[1].text)}")
    parts.append(CLOSE)
    return EssayDraft(_fit(" ".join(parts), max_length))


def _verb_first(text: str) -> bool:
    first = text.strip().split(" ", 1)[0]
    return first.endswith("ed") and first[:1].isupper()


def _lower_first(text: str) -> str:
    t = _sentence(text)
    return t[:1].lower() + t[1:]
