"""Related-title expansion: kept small and explicit so expansions stay relevant."""

from app.sources.normalize import normalize_title

RELATED_TITLES: dict[str, list[str]] = {
    "sdet": [
        "Software Development Engineer in Test",
        "Software Engineer in Test",
        "QA Automation Engineer",
        "Test Automation Engineer",
        "Automation Test Engineer",
        "Quality Engineer",
    ],
    "qa automation engineer": [
        "SDET",
        "Test Automation Engineer",
        "Automation QA Engineer",
        "Software Engineer in Test",
        "QA Engineer",
    ],
    "qa engineer": ["Quality Assurance Engineer", "Software QA Engineer", "Test Engineer"],
    "software engineer": [
        "Software Developer",
        "Backend Developer",
        "Full Stack Developer",
        "Python Developer",
        "Java Developer",
        "Application Engineer",
    ],
    "quality engineer": ["QA Engineer", "Quality Assurance Engineer", "Software Quality Engineer"],
}


def expand_titles(targets: list[str]) -> list[str]:
    seen: dict[str, str] = {}
    for title in targets:
        seen.setdefault(normalize_title(title), title)
        for related in RELATED_TITLES.get(normalize_title(title), []):
            seen.setdefault(normalize_title(related), related)
    return list(seen.values())
