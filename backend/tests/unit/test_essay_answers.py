import uuid

from app.agents.common.profile import CandidateProfile, FactRef
from app.automation.fields import FormField
from app.db.enums import FactKind
from app.services import essay_answers as essays

BULLETS = ["Built a Playwright framework that cut regression time by 35%.",
           "Mentored 4 junior engineers.", "Automated API tests with Postman and Newman."]


def profile() -> CandidateProfile:
    refs = [FactRef(id=uuid.uuid4(), kind=FactKind.BULLET, text=t, payload={}) for t in BULLETS]
    return CandidateProfile(
        user_id=uuid.uuid4(), bullets=refs, fact_texts={r.id: r.text for r in refs},
        skills={s: uuid.uuid4() for s in ("Playwright", "Selenium", "Python", "Postman")})


def q(label: str, kind: str = "textarea") -> FormField:
    return FormField(name="q", label=label, kind=kind)  # type: ignore[arg-type]


def test_written_questions_are_recognised() -> None:
    assert essays.is_essay(q("Tell us about a time you improved a test framework."), None)
    assert essays.is_essay(q("How do you approach mentoring?"), None)
    assert essays.is_essay(q("What excites you about this role?", "text"), 500)
    assert not essays.is_essay(q("How do you approach mentoring?", "text"), None)  # one line
    for label in ("Please share your LinkedIn URL", "Who referred you?", "Address",
                  "Describe your gender identity", "How many years of experience do you have?",
                  "Did you use an AI agent to write this application? Explain."):
        assert not essays.is_essay(q(label), None), label


def test_drafts_quote_verified_facts_only() -> None:
    d = essays.draft(q("Tell us about a time you improved a test automation framework."),
                     profile(), "Skylight")
    assert d.value is not None
    assert "Built a Playwright framework that cut regression time by 35%." in d.value
    assert "Playwright and Selenium" in d.value  # skills the user has, for "test automation"
    # Every sentence is a fact, a verified skill, or the fixed closing line.
    body = d.value.replace(essays.CLOSE, "")
    for sentence in [s for s in body.split(". ") if s.strip()]:
        assert any(word in sentence for word in ("Playwright", "Postman", "Mentored")), sentence


def test_draft_respects_max_length() -> None:
    d = essays.draft(q("What is your experience with Playwright and API testing?"), profile(),
                     None, max_length=120)
    assert d.value is not None and len(d.value) <= 120


def test_questions_the_facts_do_not_cover_go_to_the_user() -> None:
    kafka = essays.draft(q("Describe a time you designed a Kafka consumer test harness."),
                         profile(), "Acme")
    assert kafka.value is None and "Kafka" in (kafka.reason or "")
    for label in ("What is your favorite food?",
                  "Describe your experience testing medical devices at Skylight."):
        d = essays.draft(q(label), profile(), "Skylight")
        assert d.value is None and d.reason, label
    # The company's own name is not an unknown technology.
    d = essays.draft(q("How would you help Skylight mentor junior engineers?"), profile(),
                     "Skylight")
    assert d.value is not None and "Mentored 4 junior engineers." in d.value
