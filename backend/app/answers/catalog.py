"""The answer profile: every common application question, asked once at onboarding.

Each question has a stable key (also the `question_key` of the user's saved answer), the
wording shown in the dashboard, the form wording it answers, and an optional suggested
answer. Suggestions are only shown pre-filled in the dashboard: nothing is used on an
application until the user saves it.

The order matters: a form label takes the first question whose pattern matches it, so more
specific questions (sponsorship, consent to demographic surveys) come before broader ones
(work authorization, gender).
"""

import re
from dataclasses import dataclass, field
from typing import Literal

InputType = Literal["yes_no", "choice", "text", "number"]

DECLINE_CHOICE = "Decline to self-identify"


@dataclass(frozen=True)
class QuestionSpec:
    key: str
    group: str
    prompt: str
    input: InputType
    pattern: re.Pattern[str]
    choices: tuple[str, ...] = ()
    suggested: str | None = None
    sensitive: bool = False
    help: str | None = None
    exclude: re.Pattern[str] | None = field(default=None)

    def matches(self, text: str) -> bool:
        return bool(self.pattern.search(text)) and not (
            self.exclude is not None and self.exclude.search(text))


def _p(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.I)


GROUPS = {
    "agreements": "Agreements and consent",
    "eligibility": "Work eligibility",
    "location": "Where you live and work",
    "compensation": "Pay and start date",
    "background": "Background and history",
    "experience": "Experience and education",
    "self_id": "Voluntary self-identification",
}

CATALOG: tuple[QuestionSpec, ...] = (
    # ---- agreements: long checkbox labels mention other topics, so they go first --------
    QuestionSpec(
        "demographic_consent", "agreements",
        "May employers store your answers to their voluntary demographic surveys?",
        "yes_no", _p(r"consent.{0,120}(demographic|self.identif|diversity|eeo)|"
                     r"(demographic|self.identif|diversity).{0,120}\b(consent|agree)"),
        suggested="Yes"),
    QuestionSpec(
        "talent_pool_consent", "agreements",
        "May employers keep your application on file and contact you about other roles?",
        "yes_no", _p(r"future (job )?(opportunit|role|opening|position|vacanc)|"
                     r"talent (pool|community|network)|retain my (data|information|details)|"
                     r"other (suitable )?(roles|positions|opportunities)"),
        suggested="Yes"),
    QuestionSpec(
        "sms_consent", "agreements", "May recruiters text you about your application?",
        "yes_no", _p(r"\bsms\b|text messag|receive (recruiting )?texts|texting"),
        suggested="Yes"),
    QuestionSpec(
        "marketing_consent", "agreements",
        "Do you want marketing emails or newsletters from employers?",
        "yes_no", _p(r"marketing|newsletter|promotional"), suggested="No"),
    QuestionSpec(
        "privacy_consent", "agreements",
        "Do you consent to employers processing your personal data for the application?",
        "yes_no", _p(r"\b(i (consent|agree|acknowledge|accept|have read))\b.{0,120}"
                     r"(privacy|personal (data|information)|data protection|processing)|"
                     r"privacy (policy|notice).{0,40}(consent|agree|acknowledge)"),
        suggested="Yes",
        help="Only consent to processing this application. Talent pools, texts and "
             "marketing are separate questions above."),
    QuestionSpec(
        "certify_true", "agreements",
        "Do you certify that the information in your applications is true and complete?",
        "yes_no", _p(r"certif.{0,80}(true|accurate|correct|complete)|"
                     r"(true|accurate|correct),? and (complete|correct|accurate)|\battest"),
        suggested="Yes"),

    # ---- work eligibility ---------------------------------------------------------------
    QuestionSpec(
        "requires_sponsorship", "eligibility",
        "Will you now or in the future need visa sponsorship to work in the US?",
        "yes_no", _p(r"sponsor|\bh-?1b\b|\bopt\b|\bcpt\b|visa (transfer|support)"),
        help="Green card holders and US citizens answer No."),
    QuestionSpec(
        "work_authorization", "eligibility", "Are you legally authorized to work in the US?",
        "yes_no", _p(r"authori[sz]ed to work|right to work|work authori[sz]ation|"
                     r"eligible to work|legally (eligible|permitted|able) to work|"
                     r"unrestricted right")),
    QuestionSpec(
        "citizenship_status", "eligibility", "What is your US citizenship or immigration status?",
        "choice", _p(r"citizenship|immigration status|(visa|residency|residence) status|"
                     r"green card|permanent resident|are you a (u\.?s\.? )?citizen"),
        choices=("U.S. citizen", "Permanent resident (green card holder)", "Work visa holder",
                 "Other")),
    QuestionSpec(
        "age_18_or_older", "eligibility", "Are you 18 or older?", "yes_no",
        _p(r"\b18\b.{0,25}(older|over|above)|at least 18|over (the age of )?18|"
           r"under (the age of )?18|of legal (working )?age"),
        suggested="Yes"),

    # ---- where you live -----------------------------------------------------------------
    QuestionSpec(
        "us_resident", "location", "Do you currently live in the United States?", "yes_no",
        _p(r"(reside|live|located|based|residing) (with)?in the (united states|u\.?s\.?a?\b)|"
           r"(reside|live|located|based) in the us\b|\bus resident|u\.s\. resident")),
    QuestionSpec(
        "country_of_residence", "location", "Which country do you live in?", "text",
        _p(r"^country( of residence)?$|country (do you|you) (live|reside)|current country|"
           r"country of residence"),
        suggested="United States"),
    QuestionSpec(
        "street_address", "location", "Street address", "text",
        _p(r"street address|address line|^(home |mailing |residential )?address$|"
           r"residence (street )?address")),
    QuestionSpec(
        "city", "location", "City you live in", "text",
        _p(r"^city\b|what city|\(city\)|city of residence|current city|city do you live")),
    QuestionSpec(
        "state", "location", "State you live in", "text",
        _p(r"^state\b|what state|\(state\)|state of residence|current state|"
           r"state do you (currently )?live|^province|state/province")),
    QuestionSpec(
        "postal_code", "location", "ZIP / postal code", "text",
        _p(r"postal|zip ?code|^zip$")),
    QuestionSpec(
        "relocation_assistance", "location", "Would you need relocation assistance?",
        "yes_no", _p(r"relocation (assistance|package|support|benefit|help)|"
                     r"need (help )?relocat|need relocation"),
        suggested="No"),
    QuestionSpec(
        "relocation", "location", "Are you willing to relocate for the right role?", "yes_no",
        _p(r"relocat")),
    QuestionSpec(
        "onsite_ok", "location", "Are you able to work on-site or hybrid when a role asks?",
        "yes_no", _p(r"(on.?site|in.?office|in.?person|hybrid|commute).{0,100}"
                     r"(able|willing|comfortable|okay|\bok\b|open)|"
                     r"(able|willing|comfortable|open).{0,100}"
                     r"(on.?site|in.?office|in.?person|hybrid|commut)")),
    QuestionSpec(
        "travel_ok", "location", "Are you willing to travel for work when a role needs it?",
        "yes_no", _p(r"(willing|able|open).{0,40}travel|travel (up to|requirement)|"
                     r"percent travel|% travel")),

    # ---- pay and timing -----------------------------------------------------------------
    QuestionSpec(
        "salary_range_ok", "compensation",
        "Are you OK moving forward when a posting lists its pay range?", "yes_no",
        _p(r"comfortable.{0,100}(salary|pay|compensation|range)|"
           r"(salary|pay|compensation) range.{0,100}(comfortable|okay|\bok\b|acceptable|"
           r"align|work for you)|flexible if the budget|budget.{0,40}(outside|below|range)"),
        suggested="Yes"),
    QuestionSpec(
        "salary_expectation", "compensation", "Your salary expectation", "text",
        _p(r"salary|compensation|desired pay|pay expectation|expected pay|rate expectation"),
        suggested="Open to discussion",
        help="Write a range like \"$100,000 - $130,000\" to pick matching ranges in "
             "dropdowns, or leave \"Open to discussion\"."),
    QuestionSpec(
        "start_date", "compensation", "When can you start?", "text",
        _p(r"start date|when can you start|available to start|earliest (start|availab)|"
           r"notice period|availability to start"),
        suggested="Two weeks after an offer",
        # "Start date month/year" belongs to a job in the employment-history section.
        exclude=_p(r"\b(month|year)\b")),
    QuestionSpec(
        "currently_employed", "compensation", "Are you currently employed?", "yes_no",
        _p(r"currently employed|are you (currently )?working|employment status"),
        exclude=_p(r"relative|family|related|spouse")),

    # ---- background ---------------------------------------------------------------------
    QuestionSpec(
        "previously_employed", "background",
        "Have you worked for the company you are applying to before?", "yes_no",
        # "worked for/at/by" only: "worked with Kubernetes before" is a skills question.
        _p(r"(worked|been employed|employed) (for|at|by)\b.{0,80}"
           r"(previously|before\b|in the past)|(ever|previously|before|formerly|"
           r"in the past).{0,40}(worked|been employed|employed) (for|at|by)\b|"
           r"former employee|rehire|current or former employee"),
        suggested="No",
        help="Job-Hunter answers Yes automatically for companies in your verified work "
             "history."),
    QuestionSpec(
        "relatives_at_company", "background",
        "Are you related to, or close with, anyone at the companies you apply to?",
        "yes_no", _p(r"(related to|relatives?|family members?|close personal relationship|"
                     r"spouse).{0,120}(work|employ|current)"),
        suggested="No"),
    QuestionSpec(
        "referred", "background", "Were you referred by an employee?", "yes_no",
        _p(r"referred by|were you referred|employee referral|who referred|refer(red)? you"),
        suggested="No"),
    QuestionSpec(
        "how_heard", "background", "How did you hear about the job?", "text",
        _p(r"how did you (hear|find|learn|come across)|where did you (hear|find|learn|see)|"
           r"source of (application|referral)|how were you referred"),
        suggested="Company careers website"),
    QuestionSpec(
        "non_compete", "background",
        "Are you bound by a non-compete or similar agreement?", "yes_no",
        _p(r"non.?compete|non.?solicit|restrictive (covenant|agreement)|"
           r"contractual obligations"),
        suggested="No"),
    QuestionSpec(
        "background_check", "background",
        "Are you willing to complete a background check and drug screen?", "yes_no",
        _p(r"background (check|screen|investigation)|drug (test|screen)"),
        suggested="Yes"),
    QuestionSpec(
        "security_clearance", "background", "Do you hold an active security clearance?",
        "yes_no", _p(r"security clearance|clearance level|active clearance"),
        suggested="No"),
    QuestionSpec(
        "criminal_record", "background",
        "Have you been convicted of a crime that employers may ask about?", "yes_no",
        _p(r"convicted|conviction|felony|criminal (record|history|offen)"), sensitive=True),

    # ---- experience and education -------------------------------------------------------
    QuestionSpec(
        "years_experience", "experience", "Total years of professional experience", "number",
        _p(r"(how many )?years of (total |professional |relevant |work |industry )?"
           r"experience( do you have)?\s*\??\s*$")),
    QuestionSpec(
        "highest_education", "experience", "Highest level of education", "choice",
        _p(r"highest (level of )?(education|degree)|education level|degree level|^degree$"),
        choices=("High school", "Associate's degree", "Bachelor's degree", "Master's degree",
                 "Doctorate")),
    QuestionSpec(
        "school", "experience", "School or university (highest degree)", "text",
        _p(r"^school\b|^university\b|^college\b|school name|institution")),
    QuestionSpec(
        "field_of_study", "experience", "Field of study", "text",
        _p(r"^discipline$|field of study|^major$|area of study")),
    QuestionSpec(
        "current_employer", "experience", "Current or most recent employer", "text",
        _p(r"current (company|employer)|most recent.{0,10}employer|recent employer|"
           r"^company( name)?$")),
    QuestionSpec(
        "current_title", "experience", "Current or most recent job title", "text",
        _p(r"current (role|title|job title|position)|^title$|^job title$")),

    # ---- voluntary self-identification --------------------------------------------------
    QuestionSpec(
        "pronouns", "self_id", "Your pronouns", "choice", _p(r"pronoun"),
        choices=("He/him", "She/her", "They/them", DECLINE_CHOICE), sensitive=True),
    QuestionSpec(
        "transgender", "self_id", "Do you identify as transgender?", "choice",
        _p(r"transgender"), choices=("No", "Yes", DECLINE_CHOICE), sensitive=True),
    QuestionSpec(
        "sexual_orientation", "self_id", "Sexual orientation", "choice",
        _p(r"sexual orientation"),
        choices=("Heterosexual", "Gay", "Lesbian", "Bisexual", DECLINE_CHOICE),
        sensitive=True),
    QuestionSpec(
        "gender", "self_id", "Gender", "choice", _p(r"\bgender\b|^sex$"),
        choices=("Male", "Female", "Non-binary", DECLINE_CHOICE), sensitive=True),
    QuestionSpec(
        "race_ethnicity", "self_id", "Race / ethnicity", "text",
        _p(r"\brace\b|\bracial\b|ethnicity"), sensitive=True,
        help="Most specific first, separated by |, e.g. \"South Asian | Asian\": forms that "
             "offer South Asian get it, others get Asian."),
    QuestionSpec(
        "hispanic_latino", "self_id", "Are you Hispanic or Latino?", "choice",
        _p(r"hispanic|latin[oax]"), choices=("No", "Yes", DECLINE_CHOICE), sensitive=True),
    QuestionSpec(
        "veteran_status", "self_id", "Are you a protected veteran?", "choice",
        _p(r"veteran"), choices=("No", "Yes", DECLINE_CHOICE), sensitive=True),
    QuestionSpec(
        "disability_status", "self_id", "Do you have a disability?", "choice",
        _p(r"disab"), choices=("No", "Yes", DECLINE_CHOICE), sensitive=True),
)

BY_KEY = {q.key: q for q in CATALOG}

# Questions Job-Hunter never answers for the user, even from a saved answer: whether an
# automated tool is applying, whether AI helped write the application, and attention checks.
# They are honest only when the person answers them on the form.
ALWAYS_ASK = _p(r"automated (applicant|tool|submission|application)|\bai agent|\bbot\b|"
                r"(use|used) (any )?ai\b.{0,120}(prepare|write|complete).{0,20}application|"
                r"select the (first|second|third|fourth|last) option|"
                r"carefully read (the )?instructions")


def spec_for(text: str) -> QuestionSpec | None:
    for q in CATALOG:
        if q.matches(text):
            return q
    return None
