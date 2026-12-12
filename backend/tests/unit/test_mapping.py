from app.automation.fields import FormField
from app.automation.mapping import MappingContext, SavedAnswer, fit_option, map_fields

CTX = MappingContext(
    first_name="Jane", last_name="Tester", email="jane@example.com", phone="+1 512 555 0100",
    location="Austin, TX", resume_path="files/r.docx", cover_letter_path="files/c.docx",
    cover_letter_text="Dear team...",
    answers=[
        SavedAnswer(key="work_authorization", question="Authorized to work in the US?", answer="Yes"),
        SavedAnswer(key="requires_sponsorship", question="Need sponsorship?", answer="no"),
        SavedAnswer(key="gender", question="Gender", answer="Female", sensitive=True,
                    reuse_allowed=False),
    ])


def f(name: str, label: str, kind: str = "text", required: bool = False,
      options: list[str] | None = None) -> FormField:
    return FormField(name=name, label=label, kind=kind, required=required,  # type: ignore[arg-type]
                     options=options or [])


def test_identity_documents_and_saved_answers() -> None:
    fields = [
        f("first_name", "First name", required=True), f("last_name", "Last name", required=True),
        f("email", "Email", "email", True), f("phone", "Phone", "tel", True),
        f("resume", "Resume/CV", "file", True), f("cover_letter", "Cover letter", "file"),
        f("q1", "Are you legally authorized to work in the United States?", "select", True,
          ["Yes", "No"]),
        f("q2", "Will you now or in the future require sponsorship?", "radio", True,
          ["Yes", "No"]),
    ]
    r = map_fields(fields, CTX)
    values = {x.name: (x.value, x.source) for x in r.filled}
    assert values["first_name"] == ("Jane", "profile")
    assert values["resume"] == ("files/r.docx", "document")
    assert values["q1"] == ("Yes", "saved_answer")
    assert values["q2"] == ("No", "saved_answer")
    assert r.complete and not r.escalations


def test_never_guesses_unknown_or_sensitive_answers() -> None:
    fields = [
        f("q_custom", "Describe your Kafka experience", "textarea", True),
        f("q_salary", "What are your salary expectations?"),
        f("eeo_gender", "Gender", "select", False, ["Male", "Female", "I don't wish to answer"]),
        f("eeo_race", "Race/Ethnicity", "select", True, ["A", "B"]),
        f("dob", "Date of birth", "date", True),
    ]
    r = map_fields(fields, CTX)
    assert r.filled == []  # nothing invented, and the gender answer is not reusable
    required = {e.name: e for e in r.escalations}
    assert set(required) == {"q_custom", "eeo_race", "dob"}
    assert required["eeo_race"].sensitive and required["dob"].sensitive
    assert "What are your salary expectations?" in r.skipped_optional
    assert "Gender" in r.skipped_optional
    assert not r.complete


def test_reusable_sensitive_answer_is_used() -> None:
    ctx = CTX.model_copy(update={"answers": [SavedAnswer(
        key="gender", question="Gender", answer="I don't wish to answer", sensitive=True,
        reuse_allowed=True)]})
    r = map_fields([f("eeo_gender", "Gender", "select", False,
                      ["Male", "Female", "I don't wish to answer"])], ctx)
    assert r.filled[0].value == "I don't wish to answer" and r.filled[0].sensitive


def test_answers_must_fit_options_and_missing_profile_data_escalates() -> None:
    ctx = CTX.model_copy(update={"phone": None, "answers": [SavedAnswer(
        key="work_authorization", question="x", answer="Only with a visa")]})
    r = map_fields([f("phone", "Phone", "tel", True),
                    f("q1", "Are you authorized to work in Canada?", "select", True,
                      ["Yes", "No"])], ctx)
    reasons = {e.name: e.reason for e in r.escalations}
    assert "no phone" in reasons["phone"]
    assert "does not match" in reasons["q1"]


def test_password_fields_and_required_essay() -> None:
    r = map_fields([f("password", "Password", "password", True),
                    f("q_why", "Why do you want to work at Acme?", "textarea", True)], CTX)
    assert r.escalations[0].name == "password"
    assert r.filled[0].source == "approved_cover_letter"


def test_fit_option() -> None:
    assert fit_option("yes", ["Yes, I am", "No, I am not"]) == "Yes, I am"
    assert fit_option("No", ["Yes", "No"]) == "No"
    assert fit_option("maybe", ["Yes", "No"]) is None
    assert fit_option("I am not", ["I am a protected veteran", "I am not a protected veteran"]) \
        == "I am not a protected veteran"
