"""Map application form fields to the user's verified information.

The rules, in order:
1. Identity fields come from the user's profile; files from the documents the user approved.
2. Screening questions are answered only from answers the user saved and confirmed: the
   answer profile (app/answers/catalog.py) matched by question wording, or an answer the
   user gave to this exact question before (a "learned" answer). Nothing is inferred,
   guessed or generated. "Have you worked for <company> before?" is answered Yes for a
   company in the user's verified work history.
3. Sensitive questions (demographics, disability, veteran status, age...) use a saved answer
   only when the user marked it reusable; otherwise they stay blank if optional and are
   escalated to the user if required.
4. A few questions are never answered for the user, even from a saved answer (whether an
   automated tool is applying, attention checks): see catalog.ALWAYS_ASK.
5. Any other required question without a confirmed answer is escalated. Optional ones stay
   blank.
6. An answer must fit the field: a select or radio answer must match one of its options.
"""

import hashlib
import math
import re
from typing import Literal

from pydantic import BaseModel, Field

from app.answers.catalog import ALWAYS_ASK, BY_KEY, CATALOG, QuestionSpec
from app.automation.fields import FormField

Source = Literal["profile", "document", "saved_answer", "approved_cover_letter",
                 "general_answer"]

SENSITIVE = re.compile(
    r"\b(gender|sex\b|race|ethnic|hispanic|latino|veteran|disab|sexual orientation|"
    r"transgender|pronoun|age\b|date of birth|birth ?date|religio|marital|pregnan|"
    r"criminal|convict|arrest|social security|ssn|national id)\b", re.I)

# Identity and document fields, filled from the profile and the approved documents.
PROFILE_KEYS: list[tuple[str, re.Pattern[str]]] = [
    ("preferred_name", re.compile(r"preferred (first )?name|nickname", re.I)),
    ("first_name", re.compile(r"^(legal )?first name|given name|^first$", re.I)),
    ("last_name", re.compile(r"^(legal )?last name|surname|family name|^last$", re.I)),
    ("full_name", re.compile(r"^(full |legal )?name$|full (legal )?name|legal name", re.I)),
    ("email", re.compile(r"e-?mail", re.I)),
    ("phone", re.compile(r"phone|mobile|telephone", re.I)),
    ("linkedin", re.compile(r"linkedin", re.I)),
    ("portfolio", re.compile(r"portfolio|website|github|personal site", re.I)),
    ("location", re.compile(r"^(current )?(location|city)|where are you (located|based)", re.I)),
    ("resume", re.compile(r"resume|résumé|\bcv\b", re.I)),
    ("cover_letter", re.compile(r"cover letter", re.I)),
    ("motivation", re.compile(r"why do you want|why are you interested|what interests you",
                              re.I)),
]
# Consents (long labels that mention email, phone or location) and address parts are
# matched before the profile fields; every other answer-profile question after them.
_EARLY = [q for q in CATALOG if q.group == "agreements" or q.key in (
    "street_address", "city", "state", "postal_code", "country_of_residence")]
_LATE = [q for q in CATALOG if q not in _EARLY]
CANONICAL: list[tuple[str, re.Pattern[str]]] = (
    [(q.key, q.pattern) for q in _EARLY] + PROFILE_KEYS + [(q.key, q.pattern) for q in _LATE])


class SavedAnswer(BaseModel):
    key: str
    question: str
    answer: str
    sensitive: bool = False
    reuse_allowed: bool = False


class MappingContext(BaseModel):
    first_name: str | None = None
    last_name: str | None = None
    email: str | None = None
    phone: str | None = None
    location: str | None = None
    linkedin: str | None = None
    portfolio: str | None = None
    resume_path: str | None = None
    cover_letter_path: str | None = None
    cover_letter_text: str | None = None
    answers: list[SavedAnswer] = Field(default_factory=list)
    # The employer, so "Have you worked for Acme?" reads as "...worked for the company?"
    # and one answer covers every employer.
    company: str | None = None
    # Employers from the user's verified work history.
    past_employers: list[str] = Field(default_factory=list)


class FilledField(BaseModel):
    name: str
    label: str
    kind: str
    value: str
    source: Source
    source_ref: str | None = None
    sensitive: bool = False
    required: bool = False


class Escalation(BaseModel):
    name: str
    label: str
    reason: str
    required: bool
    sensitive: bool = False
    options: list[str] = Field(default_factory=list)
    kind: str | None = None
    # The answer-profile question this is (catalog key), when it is one.
    key: str | None = None
    # Never answered by Job-Hunter (catalog.ALWAYS_ASK): the user answers on the form.
    always_ask: bool = False


class MappingResult(BaseModel):
    filled: list[FilledField] = Field(default_factory=list)
    escalations: list[Escalation] = Field(default_factory=list)
    skipped_optional: list[str] = Field(default_factory=list)

    @property
    def complete(self) -> bool:
        return not any(e.required for e in self.escalations)


def canonical_key(f: FormField) -> str | None:
    for text in (f.label, f.name.replace("_", " ")):
        for key, pattern in CANONICAL:
            spec = BY_KEY.get(key)
            if (spec.matches(text) if spec else pattern.search(text)):
                return key
    return None


def is_sensitive(f: FormField) -> bool:
    if SENSITIVE.search(f.label) or SENSITIVE.search(f.name.replace("_", " ")):
        return True
    spec = BY_KEY.get(canonical_key(f) or "")
    return bool(spec and spec.sensitive)


# ---- the question as a user would recognise it again ---------------------------------------

_JUNK = re.compile(r"[*✱]|\s+select\.\.\.?$|\(required\)|\(optional\)|\[optional\]", re.I)
_SUFFIXES = re.compile(r",?\s+(inc|llc|ltd|corp|corporation|co|company|group|technologies|"
                       r"systems|labs)\.?$", re.I)


def company_names(company: str | None) -> list[str]:
    """Ways a form may name the employer: "Sony Interactive Entertainment Inc." gives the
    full name, the name without its suffix, and its first word when that is distinctive."""
    if not company:
        return []
    names = {company.strip(), _SUFFIXES.sub("", company.strip())}
    first = company.split()[0].strip(",.") if company.split() else ""
    if len(first) >= 4 and first.lower() not in {"the", "global", "united", "american",
                                                 "national", "first", "general"}:
        names.add(first)
    return sorted((n for n in names if n), key=len, reverse=True)


def normalize_question(label: str, company: str | None = None) -> str:
    """The question's wording without decoration, with the employer's name replaced by
    "the company" so the same question at another employer reads the same."""
    text = _JUNK.sub(" ", label)
    for name in company_names(company):
        text = re.sub(rf"\b{re.escape(name)}\b", "the company", text, flags=re.I)
    return re.sub(r"\s+", " ", text).strip().rstrip(":").strip().lower()


def learned_key(question: str) -> str:
    """The saved-answer key for an answer to one exact (normalized) question."""
    return "q_" + hashlib.sha256(question.encode()).hexdigest()[:16]


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{3,}", text.lower())
            if w not in {"the", "you", "your", "are", "for", "and", "will", "now", "with", "this",
                         "that", "have", "what", "any", "company"}}


# Wordings that may turn a yes/no question around: "authorized to work WITHOUT sponsorship?",
# "are you UNDER 18?". A Yes to one of these is not a Yes to the usual wording.
TURNED = re.compile(r"\b(without|not|never|unable|under|neither|nor|no)\b|n['’]t\b", re.I)


def _find_answer(f: FormField, key: str | None, ctx: MappingContext) -> SavedAnswer | None:
    question = normalize_question(f.label, ctx.company)
    exact = learned_key(question)
    for a in ctx.answers:  # an answer to this exact question wins over the profile's
        if a.key == exact:
            return a
    if key:
        for a in ctx.answers:
            if a.key == key:
                return a
    target = _words(question)
    best, best_score = None, 0.0
    for a in ctx.answers:
        if a.key in BY_KEY:
            continue  # answer-profile answers are matched by key only
        if bool(TURNED.search(a.question)) != bool(TURNED.search(question)):
            continue  # nearly the same words, but possibly the opposite question
        words = _words(a.question)
        if not words or not target:
            continue
        score = len(words & target) / len(words | target)
        if score > best_score:
            best, best_score = a, score
    return best if best_score >= 0.6 else None


def _same_company(a: str, b: str) -> bool:
    na = {n.lower() for n in company_names(a)}
    nb = {n.lower() for n in company_names(b)}
    return bool(na & nb)


YES = {"yes", "y", "true", "1"}
NO = {"no", "n", "false", "0"}


def preferences(answer: str) -> list[str]:
    """A saved answer may list choices in order of preference, most specific first:
    "South Asian | Asian" picks "South Asian" where a form offers it, else "Asian"."""
    return [p.strip() for p in answer.split("|") if p.strip()]


def fit_option(answer: str, options: list[str], strict: bool = False) -> str | None:
    """Return the option that the saved answer selects, or None if none clearly does.

    strict is for self-identification and other sensitive questions: an option that is a finer
    category than the saved answer ("Cisgender male" for "Male", "South Asian" or "Asian
    Indian" for "Asian") is never chosen; those are left for the user. Only the same words,
    optionally followed by a clarification ("Asian (Not Hispanic or Latino)"), match.
    """
    norm = answer.strip().lower()
    for o in options:
        if o.strip().lower() == norm:
            return o
    if norm in YES | NO:
        want = "yes" if norm in YES else "no"
        hits = [o for o in options if o.strip().lower().split()[0].strip(",.") == want]
        if len(hits) == 1:
            return hits[0]
    # "Decline to self-identify" picks the form's own way of declining.
    if DECLINE.search(norm):
        hits = [o for o in options if DECLINE.search(o)]
        return hits[0] if len(hits) == 1 else None
    starts = [o for o in options if o.strip().lower().startswith(norm) and len(norm) >= 3]
    if strict:
        starts = [o for o in starts if FINER.match(o.strip()[len(norm):]) is None]
    if len(starts) == 1:
        return starts[0]
    # A negative answer ("No", "I am not a protected veteran") picks the one negative option,
    # e.g. "No, I do not have a disability". Decline-to-answer options never count.
    if NEGATIVE.match(norm):
        hits = [o for o in options if NEGATIVE.search(o.lower()) and not DECLINE.search(o)]
        if len(hits) == 1:
            return hits[0]
    if strict or norm in YES | NO:
        return None
    # Numbers pick the range that holds them: "4" picks "3-5 years", "$110,000" picks
    # "$106,000 - $115,000".
    ranged = fit_number(answer, options)
    if ranged:
        return ranged
    # Otherwise the one option sharing the most words: "Company careers website" picks
    # "Company Website", "Permanent resident (green card holder)" picks "Lawful Permanent
    # Resident". A tie is left for the user.
    want_words = _option_words(answer)
    if not want_words:
        return None
    scored = sorted(((len(want_words & _option_words(o)), o) for o in options), reverse=True)
    if scored and scored[0][0] >= 1 and (len(scored) == 1 or scored[1][0] < scored[0][0]):
        return scored[0][1]
    return None


def _option_words(text: str) -> set[str]:
    return {w.removesuffix("'s").removesuffix("s") for w in re.findall(r"[a-z']{3,}",
                                                                         text.lower())
            if w not in {"the", "and", "for", "you", "your", "are", "not", "with", "other"}}


_NUM = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(k\b)?", re.I)


def _numbers(text: str) -> list[float]:
    out = []
    for digits, k in _NUM.findall(text):
        value = float(digits.replace(",", ""))
        out.append(value * 1000 if k else value)
    return out


def _range(option: str) -> tuple[float, float] | None:
    nums = _numbers(option)
    low = option.lower()
    if not nums:
        return None
    if len(nums) >= 2:
        return (nums[0], nums[1])
    if re.search(r"\+|or more|and (above|up|over)|more than|over|at least|minimum", low):
        return (nums[0], math.inf)
    if re.search(r"less than|under|below|fewer than|up to", low):
        return (0.0, nums[0])
    return (nums[0], nums[0])


def fit_number(answer: str, options: list[str]) -> str | None:
    """The option whose range holds the answer's number (the middle of a range answer)."""
    nums = _numbers(answer)
    if not nums:
        return None
    value = (nums[0] + nums[1]) / 2 if len(nums) >= 2 else nums[0]
    ranges = [(o, r) for o in options if (r := _range(o)) is not None]
    if len(ranges) < 2:
        return None
    hits = [o for o, (lo, hi) in ranges if lo <= value <= hi]
    return hits[0] if len(hits) == 1 else None


# What may follow the saved answer in an option without making it a finer category: nothing
# word-like, so "Asian (Not Hispanic or Latino)" or "Male / Man" pass and "Asian Indian" fails.
FINER = re.compile(r"^\s*[\w]", re.I)
NEGATIVE = re.compile(r"^(no\b|not\b|none\b|i am not\b|i'm not\b|i do not\b|i don.?t\b)|"
                      r"\b(not|don.?t|do not)\b", re.I)
DECLINE = re.compile(r"decline|don.?t (wish|want)|do not (wish|want)|prefer not|rather not|"
                     r"choose not|"
                     r"not (to )?(say|answer|disclose)|wish not", re.I)


def _is_no(answer: str) -> bool:
    return answer.strip().lower() in NO


# "Are you legally authorized to work in the United States without sponsorship?" asks two
# things at once. Its answer comes from both saved answers, never from one of them alone:
# Yes only if authorized and not needing sponsorship.
AUTHORIZED_WITHOUT_SPONSORSHIP = re.compile(
    r"\bwork\b.{0,120}\bwithout\b.{0,60}sponsor|"
    r"\bwork\b.{0,120}\band (do not|don.?t|will not|won.?t) (now or in the future )?"
    r"(need|require).{0,40}sponsor", re.I)


def authorized_without_sponsorship(ctx: MappingContext) -> tuple[str | None, str]:
    """Yes, No, or None (not enough saved), with the keys it came from."""
    def saved(key: str) -> str | None:
        a = next((x for x in ctx.answers if x.key == key), None)
        return a.answer.strip().lower() if a and a.answer.strip() else None

    auth, sponsor = saved("work_authorization"), saved("requires_sponsorship")
    refs = "work_authorization+requires_sponsorship"
    if auth in NO or sponsor in YES:
        return "No", refs
    if auth in YES and sponsor in NO:
        return "Yes", refs
    return None, refs


def map_fields(fields: list[FormField], ctx: MappingContext) -> MappingResult:
    result = MappingResult()
    profile_values = {
        "first_name": ctx.first_name, "last_name": ctx.last_name,
        "preferred_name": ctx.first_name,
        "full_name": " ".join(x for x in (ctx.first_name, ctx.last_name) if x) or None,
        "email": ctx.email, "phone": ctx.phone, "linkedin": ctx.linkedin,
        "portfolio": ctx.portfolio, "location": ctx.location,
    }
    for f in fields:
        if f.kind in ("hidden", "password"):
            if f.kind == "password" and f.required:
                result.escalations.append(Escalation(
                    name=f.name, label=f.label, required=True, kind=f.kind,
                    reason="The form asks for a password; sign-ins are never automated"))
            continue
        key = canonical_key(f)
        spec: QuestionSpec | None = BY_KEY.get(key or "")
        sensitive = is_sensitive(f)

        def escalate(reason: str, f: FormField = f, sensitive: bool = sensitive,
                     key: str | None = key, always: bool = False) -> None:
            if f.required:
                result.escalations.append(Escalation(
                    name=f.name, label=f.label, reason=reason, required=True,
                    sensitive=sensitive, options=f.options, kind=f.kind,
                    key=key if key in BY_KEY else None, always_ask=always))
            else:
                result.skipped_optional.append(f.label)

        def fill(value: str, source: Source, ref: str | None = None,
                 f: FormField = f, sensitive: bool = sensitive) -> None:
            result.filled.append(FilledField(name=f.name, label=f.label, kind=f.kind,
                                             value=value, source=source, source_ref=ref,
                                             sensitive=sensitive, required=f.required))

        if f.kind == "file":
            if key == "cover_letter":
                if ctx.cover_letter_path:
                    fill(ctx.cover_letter_path, "document", "cover_letter")
                else:
                    escalate("No approved cover letter")
            elif key == "resume":
                if ctx.resume_path:
                    fill(ctx.resume_path, "document", "resume")
                else:
                    escalate("No approved resume")
            else:
                escalate("Unrecognized file upload")
            continue

        if ALWAYS_ASK.search(f.label):
            escalate("Only you can answer this one, on the form itself", always=True)
            continue

        if AUTHORIZED_WITHOUT_SPONSORSHIP.search(f.label):
            answer, refs = authorized_without_sponsorship(ctx)
            # The user's own answer to this exact question wins, as it does everywhere.
            exact = learned_key(normalize_question(f.label, ctx.company))
            own = next((x for x in ctx.answers if x.key == exact), None)
            if own is not None:
                answer, refs = own.answer, own.key
            if answer is None:
                escalate("Needs both your work authorization and sponsorship answers",
                         key=None)
                continue
            if f.options:
                value = fit_option(answer, f.options)
                if value is None:
                    escalate(f"“{answer}” is not one of the options", key=None)
                    continue
            elif f.kind in ("select", "radio"):
                escalate("The choices could not be read", key=None)
                continue
            else:
                value = answer
            fill(value, "saved_answer", refs)
            continue

        if sensitive:
            saved = _find_answer(f, key, ctx)
            if saved and saved.reuse_allowed:
                prefs = preferences(saved.answer)
                if f.options:
                    # The most specific answer the form offers ("South Asian | Asian").
                    value = next((v for p in prefs
                                  if (v := fit_option(p, f.options, strict=True))), None)
                elif f.kind in ("select", "radio"):
                    value = None  # choices could not be read; never type an answer into one
                else:
                    value = prefs[0] if prefs else None
                if value:
                    fill(value, "saved_answer", saved.key, sensitive=True)
                    continue
                escalate(f"Your saved answer “{saved.answer}” does not match the options")
                continue
            escalate("Sensitive question: answered only by you")
            continue

        # Profile values go into text boxes; a textarea takes only a link (some sites ask for
        # LinkedIn or GitHub in one), never free text built from the profile.
        if key in profile_values and (f.kind != "textarea" or key in ("linkedin", "portfolio")):
            value = profile_values[key]
            if value:
                fill(value, "profile", key)
            else:
                escalate(f"Your profile has no {key.replace('_', ' ')}")
            continue

        if key == "cover_letter" and f.kind == "textarea":
            if ctx.cover_letter_text:
                fill(ctx.cover_letter_text, "approved_cover_letter")
            else:
                escalate("No approved cover letter")
            continue

        # "Have you worked for <company> before?": Yes for an employer in the verified work
        # history; otherwise the saved answer (usually No) applies.
        if key == "previously_employed" and ctx.company and any(
                _same_company(ctx.company, p) for p in ctx.past_employers):
            value = fit_option("Yes", f.options) if f.options else "Yes"
            if value:
                fill(value, "profile", "work_history")
            else:
                escalate("You worked here before; pick the matching option")
            continue

        saved = _find_answer(f, key, ctx)
        if saved is None and key in ("city", "state") and ctx.location and f.kind in (
                "text", "select") and not f.options:
            # "City" and "State" boxes take the parts of the profile's "Austin, TX".
            parts = [re.sub(r"\s*\d{5}(-\d{4})?$", "", p).strip()
                     for p in ctx.location.split(",") if p.strip()]
            index = 0 if key == "city" else 1
            if len(parts) > index:
                fill(parts[index], "profile", "location")
                continue
        if saved and (saved.reuse_allowed or not saved.sensitive):
            if f.options:
                value = next((v for p in preferences(saved.answer)
                              if (v := fit_option(p, f.options))), None)
                if value is None:
                    escalate(f"Your saved answer “{saved.answer}” does not match the options")
                    continue
                fill(value, "saved_answer", saved.key)
            elif f.kind in ("select", "radio"):
                escalate("The choices could not be read")
            elif (spec is not None and spec.input == "yes_no" and _is_no(saved.answer)
                  and f.kind in ("text", "textarea") and not f.required):
                # "If you were referred, give their name": nothing to write when the answer
                # is No.
                result.skipped_optional.append(f.label)
            else:
                fill(preferences(saved.answer)[0] if saved.answer.strip() else saved.answer,
                     "saved_answer", saved.key)
            continue

        if key == "motivation" and f.required and ctx.cover_letter_text and f.kind == "textarea":
            # A required "why us" essay reuses the cover letter the user approved.
            fill(ctx.cover_letter_text, "approved_cover_letter")
            continue

        if spec is not None:
            escalate(f"Not in your answer profile yet: {spec.prompt}")
        else:
            escalate("No confirmed answer for this question")
    return result
