from app.db.enums import FactKind
from app.documents.parser import ParsedFact, parse_blocks, parse_month
from app.documents.readers import DOCX_TYPE, PDF_TYPE, read_docx, read_text, sniff_content_type
from tests.fixtures.resumes import SAMPLE_TEXT_RESUME, build_docx_resume


def _all(facts: list[ParsedFact]) -> list[ParsedFact]:
    out: list[ParsedFact] = []
    for f in facts:
        out.append(f)
        out.extend(_all(f.children))
    return out


def _kind(facts: list[ParsedFact], kind: FactKind) -> list[ParsedFact]:
    return [f for f in _all(facts) if f.kind == kind]


def test_parse_month_formats() -> None:
    assert parse_month("Oct 2021") == "2021-10"
    assert parse_month("September 2019") == "2019-09"
    assert parse_month("03/2020") == "2020-03"
    assert parse_month("2018") == "2018"
    assert parse_month("Present") is None


def test_docx_contact_and_sections() -> None:
    result = parse_blocks(read_docx(build_docx_resume()))
    assert result.contact["full_name"] == "Jane Q Tester"
    assert result.contact["email"] == "jane.tester@example.com"
    assert result.contact["location"] == "Austin, TX 78701"
    assert result.contact["linkedin_url"] == "linkedin.com/in/jane-tester"
    assert result.contact["headline"] == "Senior QA Engineer | Test Automation"
    assert result.unparsed == []


def test_docx_jobs_with_dates_and_bullets() -> None:
    result = parse_blocks(read_docx(build_docx_resume()))
    jobs = _kind(result.facts, FactKind.JOB)
    assert [j.payload["company"] for j in jobs] == ["Acme Payments", "HealthCo"]
    assert jobs[0].payload == {
        "title": "Senior QA Engineer", "company": "Acme Payments",
        "start": "2021-01", "end": None, "current": True,
    }
    assert jobs[1].payload["start"] == "2018-06" and jobs[1].payload["end"] == "2020-12"
    assert len(jobs[0].children) == 2
    assert jobs[0].children[0].payload["text"].startswith("Built a Playwright framework")


def test_metrics_are_attached_to_their_bullet() -> None:
    result = parse_blocks(read_docx(build_docx_resume()))
    bullet = _kind(result.facts, FactKind.JOB)[0].children[0]
    assert [m.payload["value"] for m in bullet.children] == ["35%"]
    assert all(m.source_span == bullet.payload["text"] for m in bullet.children)


def test_skills_table_split_without_descriptions() -> None:
    result = parse_blocks(read_docx(build_docx_resume()))
    skills = _kind(result.facts, FactKind.SKILL)
    assert skills[0].payload["category"] == "Test Automation"
    assert skills[0].payload["items"] == ["Playwright", "Selenium", "Cypress"]
    assert skills[1].payload["items"] == ["Python", "TypeScript", "SQL"]


def test_projects_education_certifications_languages() -> None:
    result = parse_blocks(read_docx(build_docx_resume()))
    project = _kind(result.facts, FactKind.PROJECT)[0]
    assert project.payload["name"] == "Visual Regression Suite"
    assert project.payload["technologies"] == ["Playwright", "TypeScript", "GitHub Actions"]
    edu = _kind(result.facts, FactKind.EDUCATION)[0]
    assert edu.payload["institution"] == "State University"
    assert edu.payload["graduated"] == "2018-05"
    assert _kind(result.facts, FactKind.CERTIFICATION)[0].payload == {
        "name": "ISTQB Foundation", "issuer": "ISTQB"}
    langs = [f.payload for f in _kind(result.facts, FactKind.LANGUAGE)]
    assert langs == [{"language": "English", "proficiency": "Native"},
                     {"language": "Spanish", "proficiency": "Professional"}]


def test_plain_text_resume() -> None:
    result = parse_blocks(read_text(SAMPLE_TEXT_RESUME))
    jobs = _kind(result.facts, FactKind.JOB)
    assert [j.payload["title"] for j in jobs] == ["Senior QA Engineer", "QA Engineer"]
    assert jobs[0].payload["current"] is True
    assert len(jobs[0].children) == 2
    skills = _kind(result.facts, FactKind.SKILL)
    assert skills[0].payload["items"] == ["Playwright", "Selenium", "Cypress"]
    assert _kind(result.facts, FactKind.CERTIFICATION)[0].payload["issuer"] == "ISTQB"


def test_every_fact_has_a_source_span() -> None:
    result = parse_blocks(read_docx(build_docx_resume()))
    assert all(f.source_span for f in _all(result.facts))


def test_parser_invents_nothing() -> None:
    """Every skill item must appear verbatim in the source document."""
    result = parse_blocks(read_text(SAMPLE_TEXT_RESUME))
    for skill in _kind(result.facts, FactKind.SKILL):
        for item in skill.payload["items"]:
            assert item in SAMPLE_TEXT_RESUME


def test_sniff_content_type_uses_bytes() -> None:
    assert sniff_content_type(b"%PDF-1.7 ...", "cv.docx") == PDF_TYPE
    assert sniff_content_type(build_docx_resume(), "cv.docx") == DOCX_TYPE
    assert sniff_content_type(b"MZ\x90\x00", "cv.docx") is None
    assert sniff_content_type(b"\xff\xfe\x00bad", "cv.txt") is None
