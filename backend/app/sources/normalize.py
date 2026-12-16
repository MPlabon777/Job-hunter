"""Deterministic normalization shared by all sources: text, keys, skills, flags."""

import hashlib
import html
import re
from datetime import UTC, datetime
from decimal import Decimal
from html.parser import HTMLParser

COMPANY_SUFFIXES = re.compile(
    r"\b(incorporated|inc|llc|ltd|limited|corp|corporation|co|company|plc|gmbh|sa|ag)\b\.?", re.I
)
TITLE_NOISE = re.compile(r"\(.*?\)|\[.*?\]|\s[-–—|]\s.*$")
SENIORITY_WORDS = {"sr": "senior", "jr": "junior", "snr": "senior", "mid": "mid"}

# A deliberately plain taxonomy: a skill is "required" only if its name appears in the text.
SKILL_TAXONOMY: dict[str, list[str]] = {
    "Selenium": ["selenium", "webdriver"],
    "Playwright": ["playwright"],
    "Cypress": ["cypress"],
    "Appium": ["appium"],
    "WebdriverIO": ["webdriverio", "wdio"],
    "TestNG": ["testng"],
    "JUnit": ["junit"],
    "PyTest": ["pytest"],
    "Cucumber": ["cucumber", "bdd", "gherkin"],
    "Postman": ["postman"],
    "REST Assured": ["rest assured", "rest-assured", "restassured"],
    "API Testing": ["api testing", "api test", "rest api", "restful"],
    "GraphQL": ["graphql"],
    "JMeter": ["jmeter"],
    "Gatling": ["gatling"],
    "k6": ["k6"],
    "Performance Testing": ["performance testing", "load testing", "stress testing"],
    "Python": ["python"],
    "Java": ["java"],
    "JavaScript": ["javascript"],
    "TypeScript": ["typescript"],
    "C#": ["c#", ".net"],
    "Go": ["golang"],
    "SQL": ["sql", "mysql", "postgresql", "postgres"],
    "Bash": ["bash", "shell scripting"],
    "Jenkins": ["jenkins"],
    "GitHub Actions": ["github actions"],
    "GitLab CI": ["gitlab ci", "gitlab-ci"],
    "CI/CD": ["ci/cd", "continuous integration", "ci cd"],
    "Docker": ["docker"],
    "Kubernetes": ["kubernetes", "k8s"],
    "AWS": ["aws", "amazon web services"],
    "Git": ["git"],
    "Jira": ["jira"],
    "Agile": ["agile", "scrum", "kanban"],
    "Mobile Testing": ["mobile testing", "ios testing", "android testing"],
    "Accessibility Testing": ["accessibility", "wcag", "a11y"],
    "Test Automation": ["test automation", "automated testing", "automation framework"],
    "Manual Testing": ["manual testing", "exploratory testing"],
    "Grafana": ["grafana"],
    # Testing AI systems, not AI in general: "machine learning exposure" or "LLM-powered
    # product" in a posting is not a requirement to test LLMs.
    "AI Testing": ["ai testing", "llm testing", "llm evaluation", "testing llms",
                   "testing ai", "model evaluation"],
}
_SKILL_PATTERNS = {
    skill: re.compile(r"(?<![\w#.])(?:" + "|".join(re.escape(a) for a in aliases) + r")(?![\w#])",
                      re.I)
    for skill, aliases in SKILL_TAXONOMY.items()
}


class _TextExtractor(HTMLParser):
    BLOCK = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "tr", "section"}

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.BLOCK:
            self.parts.append("\n")
        if tag == "li":
            self.parts.append("- ")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def html_to_text(raw: str | None) -> str:
    if not raw:
        return ""
    unescaped = html.unescape(raw)  # Greenhouse double-escapes its content field
    parser = _TextExtractor()
    parser.feed(unescaped)
    text = "".join(parser.parts)
    text = re.sub(r"[ \t\xa0]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def normalize_company(name: str) -> str:
    name = COMPANY_SUFFIXES.sub("", name.lower())
    return re.sub(r"[^a-z0-9]+", " ", name).strip()


def normalize_title(title: str) -> str:
    title = TITLE_NOISE.sub("", title.lower())
    words = [SENIORITY_WORDS.get(w, w) for w in re.findall(r"[a-z0-9+#]+", title)]
    return " ".join(words)


def normalize_location(location: str | None) -> str:
    if not location:
        return ""
    loc = location.lower()
    loc = re.sub(r"\b(united states|usa|u\.s\.a?\.?|us)\b", "", loc)
    return re.sub(r"[^a-z0-9]+", " ", loc).strip()


def dedup_key(company: str, title: str, location: str | None) -> str:
    raw = f"{normalize_company(company)}|{normalize_title(title)}|{normalize_location(location)}"
    return hashlib.sha256(raw.encode()).hexdigest()


def content_hash(*parts: str | None) -> str:
    return hashlib.sha256("\x1f".join(p or "" for p in parts).encode()).hexdigest()


def detect_remote(*texts: str | None) -> str | None:
    blob = " ".join(t for t in texts if t).lower()
    if re.search(r"\bhybrid\b", blob):
        return "hybrid"
    if re.search(r"\b(remote|work from home|wfh|distributed)\b", blob):
        return "remote"
    if re.search(r"\b(on-?site|in office|in-office)\b", blob):
        return "onsite"
    return None


def detect_employment_type(*texts: str | None) -> str | None:
    blob = " ".join(t for t in texts if t).lower()
    for pattern, value in (
        (r"\bintern(ship)?\b", "internship"),
        (r"\b(contract|contractor|c2c|1099)\b", "contract"),
        (r"\btemporary\b|\btemp\b", "temporary"),
        (r"\bpart[- ]time\b", "part_time"),
        (r"\bfull[- ]time\b|\bpermanent\b", "full_time"),
    ):
        if re.search(pattern, blob):
            return value
    return None


def extract_skills(text: str | None) -> list[str]:
    if not text:
        return []
    return sorted(skill for skill, pattern in _SKILL_PATTERNS.items() if pattern.search(text))


_SALARY = re.compile(
    r"\$\s?(\d{2,3}(?:,\d{3})+|\d{2,3}(?:\.\d+)?\s?[kK])\s*(?:-|–|—|to)\s*\$?\s?"
    r"(\d{2,3}(?:,\d{3})+|\d{2,3}(?:\.\d+)?\s?[kK])"
)


def _money(token: str) -> Decimal:
    token = token.replace(",", "").replace(" ", "")
    if token.lower().endswith("k"):
        return Decimal(token[:-1]) * 1000
    return Decimal(token)


def extract_salary(text: str | None) -> tuple[Decimal | None, Decimal | None]:
    """Only a clearly written annual USD range counts; anything else stays unknown."""
    if not text or not (m := _SALARY.search(text)):
        return None, None
    low, high = _money(m.group(1)), _money(m.group(2))
    if low < 10000 or high < low:
        return None, None
    return low, high


# "3+ years of experience", "3-5 years of professional QA experience", "5 years' hands-on
# experience". The word "experience" must follow within a few words, so "founded 12 years
# ago" or "after 1 year of service" are not requirements.
EXPERIENCE_YEARS = re.compile(
    r"(\d{1,2})\s*\+?\s*(?:(?:-|–|to)\s*(\d{1,2})\s*\+?\s*)?years?'?\s+"
    r"(?:of\s+)?(?:[\w/+#.-]+\s+){0,4}?experience", re.I)
# Headings and lines that introduce optional skills.
OPTIONAL_HEADING = re.compile(
    r"^\W*(nice[ -]to[ -]haves?|preferred( qualifications| skills)?|bonus( points)?|"
    r"good[ -]to[ -]have|pluses|a plus|extra credit|desired( qualifications| skills)?)\b",
    re.I)
OPTIONAL_INLINE = re.compile(r"\b(nice[ -]to[ -]have|is a plus|are a plus|a bonus|"
                             r"preferred but not required|bonus points)\b", re.I)
SECTION_HEADING = re.compile(
    r"^\W*(requirements|required|qualifications|what you.ll (do|bring|need)|responsibilities|"
    r"about (you|us|the role)|who you are|benefits|perks|what we offer|minimum qualifications|"
    r"basic qualifications|must[ -]haves?)\b", re.I)


def experience_requirement(text: str | None) -> str | None:
    """The lowest years-of-experience requirement the text states, as written."""
    if not text:
        return None
    found = [(int(m.group(1)), m.group(0)) for m in EXPERIENCE_YEARS.finditer(text)]
    return min(found)[1] if found else None


def required_text(text: str | None) -> str:
    """The posting without its nice-to-have sections and lines, for required skills."""
    out: list[str] = []
    optional = False
    for line in (text or "").splitlines():
        if OPTIONAL_HEADING.search(line):
            optional = True
            continue
        if SECTION_HEADING.search(line):
            optional = False
        if not optional and not OPTIONAL_INLINE.search(line):
            out.append(line)
    return "\n".join(out)


def parse_timestamp(value: str | int | float | None) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, int | float):
        seconds = value / 1000 if value > 10**11 else value
        return datetime.fromtimestamp(seconds, tz=UTC)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def title_matches(title: str, wanted: list[str]) -> bool:
    """True if every significant word of any wanted title appears in the job title."""
    if not wanted:
        return True
    def norm(t: str) -> str:
        # Spelled-out and short forms of the same title compare equal.
        t = normalize_title(t)
        t = re.sub(r"\bquality assurance\b", "qa", t)
        return re.sub(r"\bsoftware development engineer in test\b", "sdet", t)

    have = set(norm(title).split())
    stop = {"and", "of", "the", "a", "in", "for", "i", "ii", "iii", "senior", "junior", "lead",
            "staff", "principal"}
    for want in wanted:
        words = [w for w in norm(want).split() if w not in stop]
        if words and all(w in have for w in words):
            return True
    return False
