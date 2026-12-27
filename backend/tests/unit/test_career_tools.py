"""The rule-based parts of the career tools: score, tastes, letters, practice, calendar."""

import uuid
from datetime import UTC, datetime

from app.agents.common.profile import CandidateProfile, FactRef
from app.agents.cover_letter.agent import deterministic_letter
from app.agents.interview_prep.agent import rule_based, rule_feedback
from app.db.enums import ApplicationStatus, FactKind
from app.db.models import JobPosting
from app.documents.pdf import letter_html, resume_html
from app.schemas.interviews import InterviewOut
from app.services.interviews import ics
from app.services.resume_score import SkillDemand, score
from app.services.taste import MAX_SHIFT, learn


def _fact(kind: FactKind, text: str, parent: uuid.UUID | None = None, **payload: str) -> FactRef:
    return FactRef(id=uuid.uuid4(), kind=kind, text=text, payload=payload, parent_id=parent)


def _profile() -> CandidateProfile:
    job = _fact(FactKind.JOB, "QA Engineer at Acme", start="2021-01", title="QA Engineer")
    return CandidateProfile(
        user_id=uuid.uuid4(), name="Jane Tester", jobs=[job],
        skills={"Playwright": uuid.uuid4(), "Python": uuid.uuid4()},
        bullets=[_fact(FactKind.BULLET, "Built a Playwright suite that cut testing by 35%.", job.id),
                 _fact(FactKind.BULLET, "Responsible for test plans.", job.id)])


def _job() -> JobPosting:
    return JobPosting(id=uuid.uuid4(), title="SDET", description_text="Test our payments.",
                      required_skills=["Playwright", "Python", "Kubernetes"])


def test_score_names_each_lost_point_and_adds_up() -> None:
    items = score(_profile(), [SkillDemand(skill="Playwright", percent=75, have=True),
                               SkillDemand(skill="Kubernetes", percent=25, have=False)])
    by_key = {i.key: i for i in items}
    assert sum(i.max_points for i in items) == 100
    assert all((i.tip is None) == (i.points == i.max_points) for i in items)
    assert by_key["verbs"].examples == ["Responsible for test plans."]
    assert by_key["numbers"].points == 20  # half the lines carry a number
    assert by_key["skills"].points == 11 and by_key["skills"].examples == ["Kubernetes"]
    assert by_key["contact"].tip == "Add your email, phone, location, LinkedIn link."


def test_empty_profile_scores_nothing() -> None:
    assert sum(i.points for i in score(CandidateProfile(user_id=uuid.uuid4()), [])) == 0


def test_taste_needs_a_few_choices_then_leans_and_explains() -> None:
    assert learn([{"Playwright"}], [{"Java"}]).leans == {}
    likes = learn([{"Playwright", "Remote"}, {"Playwright", "Remote"}], [{"Java"}, {"Java"}])
    up, why = likes.shift({"Playwright", "Remote", "Go"})
    down, none = likes.shift({"Java"})
    assert 0 < up <= MAX_SHIFT and why == ["Playwright", "Remote"]
    assert -MAX_SHIFT <= down < 0 and none == []
    assert likes.shift({"Go"}) == (0, [])


def test_letter_tone_changes_the_wording_not_the_facts() -> None:
    letters = {t: deterministic_letter(_profile(), _job(), "Acme", t)
               for t in ("informal", "neutral", "formal")}
    assert letters["informal"].startswith("Hi Acme Hiring Team,")
    assert letters["neutral"].startswith("Dear Acme Hiring Team,")
    assert "Yours faithfully," in letters["formal"]
    assert all("cut testing by 35%" in text for text in letters.values())
    assert len(set(letters.values())) == 3


def test_prep_uses_own_evidence_and_is_open_about_gaps() -> None:
    content = rule_based(_profile(), _job(), "Acme")
    by_question = {q.question: q for q in content.questions}
    shown = by_question["Tell me about a time you used Playwright."]
    assert shown.evidence[0].text.startswith("Built a Playwright suite")
    assert by_question["Tell me about a time you used Python."].evidence == []
    gap = by_question["What is your experience with Kubernetes?"]
    assert gap.group == "gaps" and gap.evidence == []


def test_practice_feedback() -> None:
    short = rule_feedback("We tested stuff.")
    assert short.good == [] and any(i.startswith("Short") for i in short.improve)
    good = rule_feedback("Our release tests took too long. " * 8 + "I rebuilt the suite and I "
                         "split it into parallel runs. As a result it finished in 10 minutes. "
                         + "The team kept using it after that. " * 3)
    assert good.improve == []


def test_calendar_file_escapes_and_folds() -> None:
    text = ics(InterviewOut(
        id=uuid.uuid4(), application_id=uuid.uuid4(), job_id=uuid.uuid4(),
        job_title="QA, Senior; Payments" + " long" * 20, company="Żółć",
        status=ApplicationStatus.INTERVIEW, starts_at=datetime(2027, 1, 5, 15, tzinfo=UTC),
        duration_minutes=45, kind="video", place="https://meet.example/abc",
        notes="Bring ID\nEND:VEVENT"))
    lines = text.split("\r\n")
    assert all(len(line.encode()) <= 75 for line in lines)
    assert "DTSTART:20270105T150000Z" in lines and "DTEND:20270105T154500Z" in lines
    assert lines.count("END:VEVENT") == 1  # notes cannot end the event early
    assert "QA\\, Senior\\; Payments" in text.replace("\r\n ", "")


def test_pdf_pages_escape_what_the_user_wrote() -> None:
    page = resume_html({"header": {"name": "<b>Jane</b>"}, "experience": [
        {"title": "QA & Test", "company": "Acme", "start": "2021-01", "end": None,
         "current": True, "bullets": [{"text": "<script>x</script>"}]}]})
    assert "<script>" not in page and "&lt;b&gt;Jane" in page
    assert "QA &amp; Test | Acme" in page and "Jan 2021 – Present" in page
    assert "EDUCATION" not in page
    assert "<img" not in letter_html("Hello <img src=x>", "Jane")
