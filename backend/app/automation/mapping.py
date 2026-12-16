"""Map application form fields to the user's verified information.

The rules, in order:
1. Identity fields come from the user's profile; files from the documents the user approved.
2. Screening questions are answered only from answers the user saved and confirmed, matched
   by key or by question wording. Nothing is inferred, guessed or generated.
3. Sensitive questions (demographics, disability, veteran status, age...) use a saved answer
   only when the user marked it reusable; otherwise they stay blank if optional and are
   escalated to the user if required.
4. Any other required question without a confirmed answer is escalated. Optional ones stay
   blank.
5. An answer must fit the field: a select or radio answer must match one of its options.
"""

import re
from typing import Literal

from pydantic import BaseModel, Field

from app.automation.fields import FormField

Source = Literal["profile", "document", "saved_answer", "approved_cover_letter"]

SENSITIVE = re.compile(
    r"\b(gender|sex\b|race|ethnic|hispanic|latino|veteran|disab|sexual orientation|"
    r"transgender|pronoun|age\b|date of birth|birth ?date|religio|marital|pregnan|"
    r"criminal|convict|arrest|social security|ssn|national id)\b", re.I)

# Canonical question keys and the wording that identifies them. Keys double as the
# `question_key` of saved answers, so a saved "work_authorization" answer fills any
# "Are you legally authorized to work in..." question.
CANONICAL: list[tuple[str, re.Pattern[str]]] = [
    # Consent to the employer processing the application's personal data. Ticked only from
    # the user's own saved "privacy_consent" answer, never by default.
    ("privacy_consent", re.compile(r"\b(i (consent|agree|acknowledge|accept))\b.{0,120}"
                                   r"(privacy|personal (data|information)|data protection|"
                                   r"processing)|privacy (policy|notice).{0,40}(consent|agree)",
                                   re.I)),
    ("first_name", re.compile(r"^(legal )?first name|given name|^first$", re.I)),
    ("last_name", re.compile(r"^(legal )?last name|surname|family name|^last$", re.I)),
    ("full_name", re.compile(r"^(full |legal )?name$", re.I)),
    ("email", re.compile(r"e-?mail", re.I)),
    ("phone", re.compile(r"phone|mobile|telephone", re.I)),
    ("linkedin", re.compile(r"linkedin", re.I)),
    ("portfolio", re.compile(r"portfolio|website|github|personal site", re.I)),
    ("location", re.compile(r"^(current )?(location|city)|where are you (located|based)", re.I)),
    ("resume", re.compile(r"resume|résumé|\bcv\b", re.I)),
    ("cover_letter", re.compile(r"cover letter", re.I)),
    ("work_authorization", re.compile(r"(legally )?authori[sz]ed to work|right to work|"
                                      r"work authori[sz]ation|eligible to work", re.I)),
    ("requires_sponsorship", re.compile(r"sponsor", re.I)),
    ("salary_expectation", re.compile(r"salary|compensation expect|desired pay", re.I)),
    ("start_date", re.compile(r"start date|when can you start|notice period|available to start",
                              re.I)),
    ("relocation", re.compile(r"relocat", re.I)),
    ("motivation", re.compile(r"why do you want|why are you interested|what interests you",
                              re.I)),
    # Voluntary self-identification. These are sensitive: a saved answer is used only when the
    # user marked it reusable.
    ("gender", re.compile(r"\bgender\b|^sex$", re.I)),
    ("race_ethnicity", re.compile(r"\brace\b|\bracial\b|ethnicity", re.I)),
    ("veteran_status", re.compile(r"veteran", re.I)),
    ("disability_status", re.compile(r"disab", re.I)),
]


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


class MappingResult(BaseModel):
    filled: list[FilledField] = Field(default_factory=list)
    escalations: list[Escalation] = Field(default_factory=list)
    skipped_optional: list[str] = Field(default_factory=list)

    @property
    def complete(self) -> bool:
        return not any(e.required for e in self.escalations)


# Consent that goes beyond processing this application (marketing, texts, being kept for
# other roles) is never covered by a saved privacy consent: it goes to the user.
BEYOND_APPLICATION = re.compile(r"marketing|newsletter|\bsms\b|text messages?|promotional|"
                                r"future (roles|opportunities|openings|positions|vacancies)|"
                                r"talent (pool|community)|third.part(y|ies)", re.I)


def canonical_key(f: FormField) -> str | None:
    for text in (f.label, f.name.replace("_", " ")):
        for key, pattern in CANONICAL:
            if pattern.search(text):
                if key == "privacy_consent" and BEYOND_APPLICATION.search(text):
                    return None
                return key
    return None


def is_sensitive(f: FormField) -> bool:
    return bool(SENSITIVE.search(f.label) or SENSITIVE.search(f.name.replace("_", " ")))


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{3,}", text.lower())
            if w not in {"the", "you", "your", "are", "for", "and", "will", "now", "with", "this",
                         "that", "have", "what", "any"}}


def _find_answer(f: FormField, key: str | None, answers: list[SavedAnswer]) -> SavedAnswer | None:
    if key:
        for a in answers:
            if a.key == key:
                return a
    target = _words(f.label)
    best, best_score = None, 0.0
    for a in answers:
        words = _words(a.question)
        if not words or not target:
            continue
        score = len(words & target) / len(words | target)
        if score > best_score:
            best, best_score = a, score
    return best if best_score >= 0.6 else None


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
    return None


# What may follow the saved answer in an option without making it a finer category: nothing
# word-like, so "Asian (Not Hispanic or Latino)" or "Male / Man" pass and "Asian Indian" fails.
FINER = re.compile(r"^\s*[\w]", re.I)
NEGATIVE = re.compile(r"^(no\b|not\b|none\b|i am not\b|i'm not\b|i do not\b|i don.?t\b)|"
                      r"\b(not|don.?t|do not)\b", re.I)
DECLINE = re.compile(r"decline|don.?t (wish|want)|do not (wish|want)|prefer not|rather not|"
                     r"choose not|"
                     r"not (to )?(say|answer|disclose)|wish not", re.I)


def map_fields(fields: list[FormField], ctx: MappingContext) -> MappingResult:
    result = MappingResult()
    profile_values = {
        "first_name": ctx.first_name, "last_name": ctx.last_name,
        "full_name": " ".join(x for x in (ctx.first_name, ctx.last_name) if x) or None,
        "email": ctx.email, "phone": ctx.phone, "linkedin": ctx.linkedin,
        "portfolio": ctx.portfolio, "location": ctx.location,
    }
    for f in fields:
        if f.kind in ("hidden", "password"):
            if f.kind == "password" and f.required:
                result.escalations.append(Escalation(
                    name=f.name, label=f.label, required=True,
                    reason="The form asks for a password; sign-ins are never automated"))
            continue
        key = canonical_key(f)
        sensitive = is_sensitive(f)

        def escalate(reason: str, f: FormField = f, sensitive: bool = sensitive) -> None:
            if f.required:
                result.escalations.append(Escalation(name=f.name, label=f.label, reason=reason,
                                                     required=True, sensitive=sensitive,
                                                     options=f.options))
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

        if sensitive:
            saved = _find_answer(f, key, ctx.answers)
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

        saved = _find_answer(f, key, ctx.answers)
        if saved and (saved.reuse_allowed or not saved.sensitive):
            if f.kind in ("select", "radio"):
                value = fit_option(saved.answer, f.options)
                if value is None:
                    escalate(f"Your saved answer “{saved.answer}” does not match the options")
                    continue
                fill(value, "saved_answer", saved.key)
            else:
                fill(saved.answer, "saved_answer", saved.key)
            continue

        if key == "motivation" and f.required and ctx.cover_letter_text and f.kind == "textarea":
            # A required "why us" essay reuses the cover letter the user approved.
            fill(ctx.cover_letter_text, "approved_cover_letter")
            continue

        escalate("No confirmed answer for this question")
    return result
