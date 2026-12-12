from datetime import date

from app.agents.common.profile import years_from_jobs
from app.db.enums import ApplicationStatus as S
from app.documents.validator import check_against_sources
from app.services.applications import TRANSITIONS, USER_SETTABLE


def test_validator_flags_new_numbers_skills_and_years() -> None:
    src = ["Built a Playwright framework that cut regression time by 35%."]
    assert check_against_sources("Cut regression time 35% with a Playwright framework.", src).ok
    r = check_against_sources("Cut regression time by 50% using Playwright and Kubernetes.", src)
    kinds = {i.kind for i in r.issues}
    assert not r.ok and kinds == {"number", "skill"}
    r = check_against_sources("Over 9 years of testing.", src, max_years=6)
    assert {i.kind for i in r.issues} >= {"years"}


def test_years_merge_overlaps() -> None:
    jobs = [{"start": "2018-06", "end": "2020-12"}, {"start": "2020-06", "end": "2022-06"},
            {"start": "2023-01", "end": None}]
    assert years_from_jobs(jobs, today=date(2024, 1, 1)) == 5.0


def test_transition_map_is_closed_and_safe() -> None:
    assert set(TRANSITIONS) == set(S)
    for targets in TRANSITIONS.values():
        assert targets <= set(S)
    # Only the submission step may produce APPLIED automatically.
    producers = {s for s, t in TRANSITIONS.items() if S.APPLIED in t}
    assert producers == {S.SUBMITTING, S.SUBMISSION_UNCERTAIN}
    assert S.SUBMITTING not in USER_SETTABLE and S.READY_TO_SUBMIT not in USER_SETTABLE
    assert TRANSITIONS[S.WITHDRAWN] == set() and TRANSITIONS[S.CLOSED] == set()


def test_skill_facts_with_the_same_category_share_one_line() -> None:
    from app.agents.resume.agent import group_skills

    groups = group_skills([
        ("f1", "Tools: Claude AI"), ("f2", "Tools: Applitools, claude ai"),
        ("f3", "Languages: Python, SQL"), ("f4", "tools: GitHub Copilot"), ("f5", "No colon"),
    ], {"Python"})
    assert [g["category"] for g in groups] == ["Languages", "Tools"]  # Python matches the job
    tools = groups[1]
    assert tools["items"] == ["Claude AI", "Applitools", "GitHub Copilot"]
    assert tools["fact_ids"] == ["f1", "f2", "f4"]
