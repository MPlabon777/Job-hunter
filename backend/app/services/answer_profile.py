"""The answer profile and the inbox of questions waiting for the user.

* The answer profile is the catalog (app/answers/catalog.py) with the user's saved answers.
  The dashboard shows it at sign-up, pre-filled with suggestions, and saves it in one go.
* The inbox lists every required question that stopped an application and that the user has
  not answered yet, once per question however many applications asked it. Answering it
  saves the answer for good (in the profile when it is a profile question, else for that
  exact wording) and tells the caller which waiting applications can now go ahead.
"""

import re
import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.common.profile import load_profile
from app.answers.catalog import ALWAYS_ASK, BY_KEY, CATALOG, GROUPS
from app.answers.context import mapping_context
from app.automation.fields import FormField
from app.automation.mapping import (
    SENSITIVE,
    TURNED,
    canonical_key,
    is_sensitive,
    learned_key,
    map_fields,
    normalize_question,
)
from app.core.errors import ValidationFailed
from app.core.ids import uuid7
from app.db.enums import ApplicationStatus as S
from app.db.enums import ApprovalStatus
from app.db.models import (
    Application,
    ApprovalRequest,
    Company,
    JobPosting,
    UserProfile,
    UserVerifiedAnswer,
)
from app.services import audit

# Applications that can still be submitted once their questions are answered.
WAITING = (S.READY_TO_SUBMIT,)


class ProfileQuestion(BaseModel):
    key: str
    group: str
    group_label: str
    prompt: str
    input: str
    choices: list[str]
    sensitive: bool
    help: str | None
    answer: str | None  # saved
    suggestion: str | None  # pre-filled in the form, not used until saved


class AnswerProfileOut(BaseModel):
    questions: list[ProfileQuestion]
    answered: int
    total: int
    custom: list[dict[str, Any]] = Field(default_factory=list)  # answers to other questions


class WaitingApplication(BaseModel):
    id: uuid.UUID
    job_title: str
    company: str | None


class InboxQuestion(BaseModel):
    id: str  # learned key of the normalized question
    question: str  # as the first form worded it
    kind: str
    options: list[str]
    key: str | None  # answer-profile question, when it is one
    prompt: str | None
    sensitive: bool
    always_ask: bool
    reason: str
    applications: list[WaitingApplication]


async def _suggestions(session: AsyncSession, user_id: uuid.UUID) -> dict[str, str]:
    """Pre-fills from what the user already verified (profile, work history, education)."""
    out = {q.key: q.suggested for q in CATALOG if q.suggested}
    profile = await session.get(UserProfile, user_id)
    if profile and profile.location:
        parts = [re.sub(r"\s*\d{5}(-\d{4})?$", "", p).strip()
                 for p in profile.location.split(",") if p.strip()]
        if parts:
            out["city"] = parts[0]
        if len(parts) > 1:
            out["state"] = parts[1]
    cp = await load_profile(session, user_id)
    if cp.jobs:
        latest = cp.jobs[0].payload
        if latest.get("company"):
            out["current_employer"] = str(latest["company"])
        if latest.get("title"):
            out["current_title"] = str(latest["title"])
    if cp.years_experience:
        out["years_experience"] = str(int(cp.years_experience))
    return {k: v for k, v in out.items() if v}


async def get_profile(session: AsyncSession, user_id: uuid.UUID) -> AnswerProfileOut:
    rows = {a.question_key: a for a in (await session.scalars(select(UserVerifiedAnswer).where(
        UserVerifiedAnswer.user_id == user_id))).all()}
    suggestions = await _suggestions(session, user_id)
    questions = [ProfileQuestion(
        key=q.key, group=q.group, group_label=GROUPS[q.group], prompt=q.prompt, input=q.input,
        choices=list(q.choices), sensitive=q.sensitive, help=q.help,
        answer=rows[q.key].answer if q.key in rows else None,
        suggestion=suggestions.get(q.key)) for q in CATALOG]
    custom = [{"key": a.question_key, "question": a.question_text, "answer": a.answer,
               "sensitive": a.sensitive, "confirmed_at": a.confirmed_at}
              for k, a in sorted(rows.items(), key=lambda kv: kv[1].question_text)
              if k not in BY_KEY]
    answered = sum(1 for q in questions if q.answer)
    return AnswerProfileOut(questions=questions, answered=answered, total=len(questions),
                            custom=custom)


async def _upsert(session: AsyncSession, user_id: uuid.UUID, key: str, question: str,
                  answer: str, sensitive: bool) -> None:
    row = await session.scalar(select(UserVerifiedAnswer).where(
        UserVerifiedAnswer.user_id == user_id, UserVerifiedAnswer.question_key == key))
    if row is None:
        row = UserVerifiedAnswer(id=uuid7(), user_id=user_id, question_key=key)
        session.add(row)
    row.question_text = question[:1000]
    row.answer = answer
    row.sensitive = sensitive
    # The user saved it to be reused: that is what the answer profile is for.
    row.reuse_allowed = True
    row.confirmed_at = datetime.now(UTC)


async def save_profile(session: AsyncSession, user_id: uuid.UUID,
                       answers: dict[str, str | None]) -> int:
    """Save answer-profile answers; an empty answer removes the saved one."""
    unknown = sorted(set(answers) - set(BY_KEY))
    if unknown:
        raise ValidationFailed(f"Unknown questions: {', '.join(unknown)}")
    changed = 0
    for key, value in answers.items():
        spec = BY_KEY[key]
        value = (value or "").strip()
        if not value:
            row = await session.scalar(select(UserVerifiedAnswer).where(
                UserVerifiedAnswer.user_id == user_id, UserVerifiedAnswer.question_key == key))
            if row is not None:
                await session.delete(row)
                changed += 1
            continue
        if len(value) > 4000:
            raise ValidationFailed(f"The answer to “{spec.prompt}” is too long")
        await _upsert(session, user_id, key, spec.prompt, value, spec.sensitive)
        changed += 1
    await audit.record(session, action="answer_profile.save", user_id=user_id,
                       details={"keys": sorted(answers)})
    return changed


# ---- the inbox ------------------------------------------------------------------------------

async def _waiting(session: AsyncSession, user_id: uuid.UUID) -> list[tuple[
        ApprovalRequest, Application, str, str | None]]:
    rows = await session.execute(
        select(ApprovalRequest, Application, JobPosting.title, Company.name)
        .join(Application, Application.id == ApprovalRequest.application_id)
        .join(JobPosting, JobPosting.id == Application.job_posting_id)
        .outerjoin(Company, Company.id == JobPosting.company_id)
        .where(ApprovalRequest.user_id == user_id, ApprovalRequest.kind == "questions",
               ApprovalRequest.status == ApprovalStatus.PENDING,
               Application.status.in_(WAITING))
        .order_by(ApprovalRequest.created_at))
    return [(a, app, title, company) for a, app, title, company in rows.all()]


def _field(q: dict[str, Any]) -> FormField:
    kind = q.get("kind") or ("select" if q.get("options") else "text")
    if kind not in FormField.model_fields["kind"].annotation.__args__:  # type: ignore[union-attr]
        kind = "text"
    return FormField(name=str(q.get("name") or "q"), label=str(q.get("label") or ""),
                     kind=kind, required=True, options=list(q.get("options") or []))


async def _open_questions(session: AsyncSession, user_id: uuid.UUID, approval: ApprovalRequest,
                          company: str | None) -> list[tuple[dict[str, Any], str]]:
    """The approval's questions that saved answers still do not cover, with the reason."""
    questions = [q for q in approval.payload_snapshot.get("questions", []) if q.get("required",
                                                                                     True)]
    if not questions:
        return []
    ctx = await mapping_context(session, user_id, company=company)
    result = map_fields([_field(q) for q in questions], ctx)
    reasons = {e.name: e.reason for e in result.escalations}
    return [(q, reasons[_field(q).name]) for q in questions if _field(q).name in reasons]


async def inbox(session: AsyncSession, user_id: uuid.UUID) -> list[InboxQuestion]:
    grouped: dict[str, InboxQuestion] = {}
    for approval, app, title, company in await _waiting(session, user_id):
        for q, reason in await _open_questions(session, user_id, approval, company):
            label = str(q.get("label") or "")
            qid = learned_key(normalize_question(label, company))
            entry = grouped.get(qid)
            waiting = WaitingApplication(id=app.id, job_title=title, company=company)
            if entry is None:
                key = canonical_key(_field(q))
                spec = BY_KEY.get(key or "")
                grouped[qid] = InboxQuestion(
                    id=qid, question=label, kind=_field(q).kind,
                    options=list(q.get("options") or []), key=spec.key if spec else None,
                    prompt=spec.prompt if spec else None,
                    sensitive=bool(q.get("sensitive")) or bool(spec and spec.sensitive),
                    always_ask=bool(q.get("always_ask")) or bool(ALWAYS_ASK.search(label)),
                    reason=reason, applications=[waiting])
            elif all(a.id != app.id for a in entry.applications):
                entry.applications.append(waiting)
    return list(grouped.values())


async def remember(session: AsyncSession, user_id: uuid.UUID, question: str, answer: str, *,
                   company: str | None, spec_key: str | None, sensitive: bool) -> str:
    """Save an answer for good and return its key.

    The first answer to a profile question goes in the profile and covers every wording of
    it. Otherwise it is saved for this exact question (at any employer): when the profile
    already has an answer that did not fit, when the profile has no such question, and when a
    yes/no question may be worded the other way round."""
    spec = BY_KEY.get(spec_key or "")
    if spec is not None and spec.input == "yes_no":
        said = re.match(r"(yes|no)\b", answer, re.I)
        if said is None or TURNED.search(question):
            spec = None
    if spec is not None:
        taken = await session.scalar(select(UserVerifiedAnswer.id).where(
            UserVerifiedAnswer.user_id == user_id, UserVerifiedAnswer.question_key == spec.key))
        if taken is None:
            await _upsert(session, user_id, spec.key, spec.prompt, answer, sensitive)
            return spec.key
    wording = normalize_question(question, company)
    key = learned_key(wording)
    await _upsert(session, user_id, key, wording, answer, sensitive)
    return key


async def answer_on_page(session: AsyncSession, user_id: uuid.UUID, field: FormField,
                         answer: str, company: str | None) -> str:
    """Save an answer the user gave in the extension's panel; return the key."""
    answer = answer.strip()
    if not answer:
        raise ValidationFailed("Write an answer")
    if field.kind in ("file", "password", "hidden"):
        raise ValidationFailed("That kind of field is never answered from saved answers")
    if ALWAYS_ASK.search(field.label):
        raise ValidationFailed("Job-Hunter never saves an answer to this question. Answer it on "
                               "the form itself.")
    if field.options and answer not in field.options:
        raise ValidationFailed("Pick one of the form's options")
    key = canonical_key(field)
    saved = await remember(session, user_id, field.label, answer, company=company,
                           spec_key=key, sensitive=is_sensitive(field))
    await audit.record(session, action="answer.panel", user_id=user_id,
                       target_type="verified_answer", target_id=saved,
                       details={"sensitive": is_sensitive(field)})
    return saved


async def answer_question(session: AsyncSession, user_id: uuid.UUID, question_id: str,
                          answer: str) -> str:
    """Save the answer to an inbox question for good; return the key it was saved under."""
    answer = answer.strip()
    if not answer:
        raise ValidationFailed("Write an answer")
    entry = next((q for q in await inbox(session, user_id) if q.id == question_id), None)
    if entry is None:
        raise ValidationFailed("That question is no longer waiting for an answer")
    if entry.always_ask:
        raise ValidationFailed("Job-Hunter never answers this question for you. Finish this "
                              "application on the employer's site, or skip it.")
    if entry.options and answer not in entry.options:
        raise ValidationFailed("Pick one of the form's options")
    company = entry.applications[0].company if entry.applications else None
    sensitive = entry.sensitive or bool(SENSITIVE.search(entry.question))
    key = await remember(session, user_id, entry.question, answer, company=company,
                         spec_key=entry.key, sensitive=sensitive)
    await audit.record(session, action="answer.inbox", user_id=user_id,
                       target_type="verified_answer", target_id=key,
                       details={"sensitive": sensitive,
                                "applications": len(entry.applications)})
    return key


async def ready_to_resume(session: AsyncSession, user_id: uuid.UUID) -> list[uuid.UUID]:
    """Waiting applications whose every question is now answered."""
    ready: list[uuid.UUID] = []
    for approval, app, _title, company in await _waiting(session, user_id):
        if app.id in ready:
            continue
        if not await _open_questions(session, user_id, approval, company):
            ready.append(app.id)
    return ready
