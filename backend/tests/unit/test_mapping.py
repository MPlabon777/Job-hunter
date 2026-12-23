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


def test_sensitive_answers_never_pick_a_finer_category() -> None:
    finer_race = ["East Asian", "South Asian", "Southeast Asian", "White",
                  "I don't wish to answer"]
    assert fit_option("Asian", finer_race, strict=True) is None
    assert fit_option("Asian", ["Asian Indian", "White"], strict=True) is None
    assert fit_option("Male", ["Cisgender male", "Cisgender female", "Non-binary"],
                      strict=True) is None
    # The same words, or the same words plus a clarification, still match.
    assert fit_option("Male", ["Male", "Female"], strict=True) == "Male"
    assert fit_option("Asian", ["Asian (Not Hispanic or Latino)", "White"],
                      strict=True) == "Asian (Not Hispanic or Latino)"
    assert fit_option("Male", ["Male / Man", "Female / Woman"], strict=True) == "Male / Man"
    assert fit_option("No", ["Yes, I have a disability", "No, I do not have a disability",
                             "I don't wish to answer"], strict=True) == (
        "No, I do not have a disability")


def test_sensitive_choices_go_to_the_user_when_only_finer_options_exist() -> None:
    ctx = CTX.model_copy(update={"answers": [
        SavedAnswer(key="race_ethnicity", question="Race", answer="Asian", sensitive=True,
                    reuse_allowed=True),
        SavedAnswer(key="gender", question="Gender", answer="Male", sensitive=True,
                    reuse_allowed=True)]})
    r = map_fields([
        f("race", "Race/Ethnicity", "select", True, ["East Asian", "South Asian", "White"]),
        f("gender", "Gender", "select", True, ["Cisgender male", "Cisgender female"]),
        # Choices that could not be read: never type the saved answer into a dropdown.
        f("gender2", "Gender identity", "select", True, []),
    ], ctx)
    assert r.filled == []
    assert {e.name for e in r.escalations} == {"race", "gender", "gender2"}


def test_saved_answer_with_preferences_picks_the_most_specific_offered() -> None:
    ctx = CTX.model_copy(update={"answers": [
        SavedAnswer(key="race_ethnicity", question="Race", answer="South Asian | Asian",
                    sensitive=True, reuse_allowed=True),
        SavedAnswer(key="gender", question="Gender", answer="Male", sensitive=True,
                    reuse_allowed=True)]})

    def pick(options: list[str], label: str = "Race/Ethnicity") -> str | None:
        r = map_fields([f("q", label, "select", True, options)], ctx)
        return r.filled[0].value if r.filled else None

    assert pick(["East Asian", "South Asian", "Southeast Asian", "White"]) == "South Asian"
    assert pick(["Asian", "White", "Black or African American"]) == "Asian"
    assert pick(["Asian (Not Hispanic or Latino)", "White"]) == "Asian (Not Hispanic or Latino)"
    assert pick(["East Asian", "Southeast Asian", "White"]) is None  # left for the user
    # Gender: plain "Male" where offered; finer options only if the user saved one.
    assert pick(["Male", "Female", "Cisgender male"], "Gender") == "Male"
    assert pick(["Cisgender male", "Transgender male", "Female"], "Gender") is None
    # A text box gets the first preference.
    r = map_fields([f("q", "Race/Ethnicity", "text", True)], ctx)
    assert r.filled[0].value == "South Asian"


def test_privacy_consent_never_covers_marketing_or_talent_pools() -> None:
    consent = SavedAnswer(key="privacy_consent", question="I consent to processing",
                          answer="Yes", reuse_allowed=True)
    ctx = MappingContext(answers=[consent])
    plain = f("privacy", "I consent to the processing of my personal data in line with the "
                          "privacy notice.", "checkbox", required=True)
    marketing = f("mkt", "I agree to receive marketing emails and SMS; see our privacy policy.",
                   "checkbox")
    pool = f("pool", "I consent to my personal data being kept in the talent pool for future "
                      "opportunities.", "checkbox", required=True)
    result = map_fields([plain, marketing, pool], ctx)
    assert [x.name for x in result.filled] == ["privacy"]
    assert [x.name for x in result.escalations] == ["pool"]


def test_field_keys_are_escaped_in_selectors() -> None:
    from app.automation.fields import locator_for

    assert locator_for('cards[a"b]') == '[name="cards[a\\"b]"]'
    assert locator_for("#x\\y") == '[id="x\\\\y"]'


def test_authorized_without_sponsorship_needs_both_answers() -> None:
    label = "Are you legally authorized to work in the United States without sponsorship?"

    def answer(auth: str | None, sponsor: str | None,
               options: list[str] | None = None) -> str | None:
        saved = [SavedAnswer(key=k, question=k, answer=v) for k, v in (
            ("work_authorization", auth), ("requires_sponsorship", sponsor)) if v]
        r = map_fields([f("QA_1", label, "radio", True, options or ["YES", "NO"])],
                       CTX.model_copy(update={"answers": saved}))
        return r.filled[0].value if r.filled else None

    assert answer("Yes", "No") == "YES"
    assert answer("Yes", "Yes") == "NO"  # authorized, but only with sponsorship
    assert answer("No", "No") == "NO"
    assert answer("Yes", None) is None  # never from work authorization alone
    assert answer(None, "No") is None
    assert answer("Yes", "No", ["Yes", "No"]) == "Yes"
    # The same question, worded differently.
    r = map_fields([f("q", "Can you work in the US without the need for visa sponsorship now "
                      "or in the future?", "select", True, ["Yes", "No"])], CTX.model_copy(
        update={"answers": [SavedAnswer(key="work_authorization", question="x", answer="Yes"),
                            SavedAnswer(key="requires_sponsorship", question="y",
                                        answer="No")]}))
    assert r.filled[0].value == "Yes"
    # Plain sponsorship questions still use the sponsorship answer alone.
    r = map_fields([f("q", "Will you now or in the future require sponsorship?", "select", True,
                      ["Yes", "No"])], CTX.model_copy(update={"answers": [
                          SavedAnswer(key="requires_sponsorship", question="y", answer="No")]}))
    assert r.filled[0].value == "No"
