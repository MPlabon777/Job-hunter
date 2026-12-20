import uuid

from app.agents.common.profile import FactRef
from app.agents.resume.agent import pick
from app.db.enums import FactKind


def _bullet(text: str) -> FactRef:
    return FactRef(id=uuid.uuid4(), kind=FactKind.BULLET, text=text, payload={})


STRONG = _bullet("Architected Selenium, TestNG and Python automation frameworks with Jenkins CI")
BULLETS = [
    STRONG,
    _bullet("Validated digital identity onboarding for national identity documents"),
    _bullet("Validated digital signature identity workflows for enterprise clients"),
    _bullet("Coordinated identity release notes with stakeholders"),
    _bullet("Wrote Appium tests for Android"),
]


def test_strongest_bullet_stays_when_the_posting_lists_no_skills() -> None:
    # A posting with no listed skills whose wording favours the weaker bullets.
    words = {"digital", "identity", "validated", "signature", "release"}
    chosen = pick(BULLETS, 3, 1, set(), words)
    assert STRONG in chosen and len(chosen) == 3


def test_relevant_bullets_still_lead_when_the_posting_lists_skills() -> None:
    appium = BULLETS[4]
    chosen = pick(BULLETS, 2, 1, {"Appium"}, set())
    assert chosen[0] == appium
    assert STRONG in chosen


def test_limit_and_no_duplicates() -> None:
    chosen = pick(BULLETS, 10, 2, set(), set())
    assert len(chosen) == len(BULLETS) and len({b.id for b in chosen}) == len(BULLETS)
    assert pick([], 3, 1, set(), set()) == []
