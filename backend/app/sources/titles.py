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
    "qa engineer": ["Quality Assurance Engineer", "Software QA Engineer", "Test Engineer",
                    "SDET", "QA Automation Engineer"],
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


# Level words do not change what the role is: "Senior QA Automation Engineer" expands like
# "QA Automation Engineer".
LEVEL_WORDS = {"senior", "junior", "lead", "staff", "principal", "mid", "level", "entry",
               "i", "ii", "iii", "iv", "1", "2", "3"}


def _core(title: str) -> str:
    return " ".join(w for w in normalize_title(title).split() if w not in LEVEL_WORDS)


def _related_graph() -> dict[str, set[str]]:
    """The map above made two-way: if A lists B, B is related to A too."""
    display: dict[str, str] = {}
    graph: dict[str, set[str]] = {}
    for key, related in RELATED_TITLES.items():
        for title in related:
            core = _core(title)
            display.setdefault(core, title)
            graph.setdefault(key, set()).add(title)
            graph.setdefault(core, set()).add(display.get(key, key.upper() if key == "sdet"
                                                         else key.title()))
    return graph


_GRAPH = _related_graph()


def expand_titles(targets: list[str]) -> list[str]:
    seen: dict[str, str] = {}
    for title in targets:
        seen.setdefault(normalize_title(title), title)
        for related in sorted(_GRAPH.get(_core(title), set())):
            seen.setdefault(normalize_title(related), related)
    return list(seen.values())
