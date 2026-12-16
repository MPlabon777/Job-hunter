"""Matching and truthfulness fixes from the ATS review: each case is a real false result."""

from app.agents.common.profile import industries_in
from app.documents.validator import check_against_sources
from app.services.matching import DEGREE, required_years
from app.sources.normalize import extract_skills, required_text, title_matches
from app.sources.titles import expand_titles

SOURCE = ["Built a Playwright framework that cut regression time by 35%."]


def test_validator_accepts_a_faithful_rewrite() -> None:
    assert check_against_sources(
        "Built a Playwright test framework, cutting regression time by 35%.", SOURCE).ok


def test_validator_catches_numbers_with_units_and_in_words() -> None:
    for text in ("Built a Playwright framework that cut regression time by 35% for $2M revenue.",
                 "Built a Playwright framework running 10x more suites.",
                 "Built a Playwright framework saving 5k hours.",
                 "Built a Playwright framework with a dozen engineers."):
        assert not check_against_sources(text, SOURCE).ok, text


def test_validator_catches_tools_outside_the_taxonomy_and_scope_claims() -> None:
    r = check_against_sources("Built a Playwright and Kafka framework on Terraform that cut "
                              "regression time by 35%.", SOURCE)
    assert not r.ok and any(i.kind == "term" for i in r.issues)
    for text in ("Led a team that built a Playwright framework cutting regression time by 35%.",
                 "Architected a Playwright framework that cut regression time by 35%."):
        r = check_against_sources(text, SOURCE)
        assert not r.ok and any(i.kind == "scope" for i in r.issues), text
    # Supported by the source: fine.
    assert check_against_sources("Led the Playwright migration.",
                                 ["Led migration of 200 tests to Playwright."]).ok


def test_posting_text_never_proves_the_candidates_skills() -> None:
    posting = "We use Kubernetes, Java and Gatling."
    r = check_against_sources("I have built Kubernetes deployments in Java.", SOURCE,
                              allowed_skills={"Playwright"}, allowed_terms=[posting])
    assert not r.ok and any(i.kind == "skill" for i in r.issues)
    # But the company and role names from the posting may be repeated.
    assert check_against_sources("I would like to join Northwind as a Senior SDET.", SOURCE,
                                 allowed_terms=["Northwind", "Senior SDET"]).ok


def test_years_requirement_needs_the_word_experience() -> None:
    text = ("Acme was founded 12 years ago. 401k match after 1 year of service. You have 3-5 "
            "years of professional QA experience.")
    assert required_years(text) == 3
    assert required_years("Founded 12 years ago, we ship every week.") is None
    assert required_years("5+ years' hands-on experience with Selenium") == 5


def test_nice_to_have_skills_are_not_required() -> None:
    jd = ("Requirements:\n- Playwright, Python and SQL\n- Familiar with machine learning\n"
          "Nice to have:\n- Kafka, Gatling, Java\nBenefits:\n- Health insurance\n"
          "Experience with Cypress is a plus.")
    assert set(extract_skills(required_text(jd))) == {"Playwright", "Python", "SQL"}


def test_industry_needs_whole_words_and_ignores_benefits() -> None:
    assert industries_in("Postman collections for every position, positive culture") == set()
    assert industries_in("Benefits: health insurance and financial wellness", posting=True) == set()
    assert industries_in("We build point of sale software for retail stores") == {"ecommerce"}
    assert industries_in("Payments platform for small banks") == {"fintech"}


def test_degree_abbreviations_are_case_sensitive() -> None:
    for text in ("Daily standups on MS Teams", "p95 latency under 200 ms"):
        assert not DEGREE.search(text), text
    for text in ("BS in Computer Science", "Bachelor's degree or equivalent experience",
                 "MS or PhD preferred"):
        assert DEGREE.search(text), text


def test_related_titles_work_both_ways_and_ignore_level() -> None:
    assert "SDET" in expand_titles(["Senior QA Automation Engineer"])
    assert "QA Engineer" in expand_titles(["Quality Assurance Engineer"])
    assert "SDET" in expand_titles(["QA Engineer"])
    assert title_matches("Quality Assurance Engineer II", ["QA Engineer"])


def test_letter_without_a_known_company_reads_naturally() -> None:
    import uuid

    from app.agents.common.profile import CandidateProfile
    from app.agents.cover_letter.agent import deterministic_letter
    from app.db.models import JobPosting

    profile = CandidateProfile(user_id=uuid.uuid4(), name="Jane Tester")
    job = JobPosting(title="QA Engineer", required_skills=[], description_text="")
    letter = deterministic_letter(profile, job, None)
    assert letter.startswith("Dear Hiring Team,") and "Hiring Hiring" not in letter
    assert "to your team" in letter


def test_only_skill_facts_become_skill_lines() -> None:
    import uuid

    from app.agents.common.profile import CandidateProfile, FactRef
    from app.agents.resume.agent import build_content
    from app.db.enums import FactKind
    from app.db.models import JobPosting

    skill_id, bullet_id, job_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    bullet = "Led migration: moved 200 Selenium tests to Playwright, cut flakiness 40%"
    profile = CandidateProfile(
        user_id=uuid.uuid4(),
        skills={"Playwright": skill_id, "Selenium": bullet_id},
        skill_fact_ids=[skill_id],
        jobs=[FactRef(id=job_id, kind=FactKind.JOB, text="QA at Acme",
                      payload={"title": "QA", "company": "Acme", "start": "2020-01"})],
        bullets=[FactRef(id=bullet_id, kind=FactKind.BULLET, text=bullet, payload={},
                         parent_id=job_id)],
        fact_texts={skill_id: "Tools: Playwright", bullet_id: bullet})
    job = JobPosting(title="SDET", required_skills=["Playwright"], description_text="")
    content = build_content(profile, job)
    assert [g["category"] for g in content["skills"]] == ["Tools"]
