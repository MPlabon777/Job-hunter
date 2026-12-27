"""Matching, analysis and application materials for a job (Filtering, Research, Resume and
Cover Letter agents). Every generated document is a separate row; nothing overwrites the
original resume, and documents start as drafts until the user approves them."""

import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Response, status
from sqlalchemy import select

from app.agents.common.profile import load_profile
from app.agents.cover_letter import agent as cover_letter_agent
from app.agents.filtering import agent as filtering_agent
from app.agents.research import agent as research_agent
from app.agents.resume import agent as resume_agent
from app.api.deps import CurrentUser, LLMDep, SessionDep, StorageDep
from app.core.errors import ConflictError, NotFoundError, ValidationFailed
from app.core.ids import uuid7
from app.db.enums import DocumentStatus
from app.db.models import CoverLetter, JobAnalysis, JobMatch, JobPosting, ResumeVersion
from app.documents.pdf import letter_html, resume_html, to_pdf
from app.documents.render import contact_line, render_letter_docx
from app.schemas.agents import (
    AnalysisOut,
    CoverLetterEdit,
    CoverLetterIn,
    CoverLetterOut,
    DocumentDecision,
    GenerateIn,
    MatchOut,
    ResumeVersionOut,
)
from app.services import audit
from app.services.storage import Storage

router = APIRouter(tags=["matching and documents"])
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


async def _job(session: SessionDep, job_id: uuid.UUID) -> JobPosting:
    job = await session.get(JobPosting, job_id)
    if job is None:
        raise NotFoundError("Job not found")
    return job


@router.get("/jobs/{job_id}/match", response_model=MatchOut)
async def get_match(job_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> MatchOut:
    match = await session.scalar(
        select(JobMatch).where(JobMatch.user_id == user.id, JobMatch.job_posting_id == job_id)
        .order_by(JobMatch.created_at.desc()))
    if match is None:
        raise NotFoundError("This job has not been scored yet")
    return MatchOut.model_validate(match)


@router.post("/jobs/{job_id}/match", response_model=MatchOut)
async def score(job_id: uuid.UUID, body: GenerateIn, user: CurrentUser, session: SessionDep,
                llm: LLMDep) -> MatchOut:
    await _job(session, job_id)
    try:
        await filtering_agent.run(session, filtering_agent.FilteringInput(
            user_id=user.id, job_ids=[job_id], use_llm=body.use_llm), llm)
    except LookupError as exc:
        raise ValidationFailed(str(exc)) from exc
    await session.commit()
    return await get_match(job_id, user, session)


@router.post("/jobs/{job_id}/analysis", response_model=AnalysisOut,
             status_code=status.HTTP_201_CREATED)
async def analyze(job_id: uuid.UUID, body: GenerateIn, user: CurrentUser, session: SessionDep,
                  llm: LLMDep) -> AnalysisOut:
    await _job(session, job_id)
    out = await research_agent.run(session, research_agent.ResearchInput(
        user_id=user.id, job_id=job_id, use_llm=body.use_llm), llm)
    await session.commit()
    analysis = await session.get(JobAnalysis, out.analysis_id)
    return AnalysisOut.model_validate(analysis)


@router.get("/jobs/{job_id}/analysis", response_model=AnalysisOut)
async def get_analysis(job_id: uuid.UUID, user: CurrentUser,
                       session: SessionDep) -> AnalysisOut:
    analysis = await session.scalar(
        select(JobAnalysis).where(JobAnalysis.user_id == user.id,
                                  JobAnalysis.job_posting_id == job_id)
        .order_by(JobAnalysis.created_at.desc()))
    if analysis is None:
        raise NotFoundError("This job has not been analyzed yet")
    return AnalysisOut.model_validate(analysis)


# ---- resume versions ----------------------------------------------------------------------

@router.post("/jobs/{job_id}/resume-versions", response_model=ResumeVersionOut,
             status_code=status.HTTP_201_CREATED)
async def generate_resume(job_id: uuid.UUID, body: GenerateIn, user: CurrentUser,
                          session: SessionDep, llm: LLMDep,
                          storage: StorageDep) -> ResumeVersionOut:
    await _job(session, job_id)
    try:
        out = await resume_agent.run(session, resume_agent.ResumeInput(
            user_id=user.id, job_id=job_id, use_llm=body.use_llm), llm, storage)
    except ValueError as exc:
        raise ValidationFailed(str(exc)) from exc
    await session.commit()
    return ResumeVersionOut.model_validate(await session.get(ResumeVersion,
                                                             out.resume_version_id))


@router.get("/resume-versions", response_model=list[ResumeVersionOut])
async def list_resume_versions(user: CurrentUser, session: SessionDep,
                               job_id: uuid.UUID | None = None) -> list[ResumeVersionOut]:
    q = select(ResumeVersion).where(ResumeVersion.user_id == user.id)
    if job_id:
        q = q.where(ResumeVersion.job_posting_id == job_id)
    rows = await session.scalars(q.order_by(ResumeVersion.created_at.desc()).limit(100))
    return [ResumeVersionOut.model_validate(r) for r in rows]


async def _resume_version(session: SessionDep, user_id: uuid.UUID,
                          version_id: uuid.UUID) -> ResumeVersion:
    row = await session.get(ResumeVersion, version_id)
    if row is None or row.user_id != user_id:
        raise NotFoundError("Resume version not found")
    return row


@router.get("/resume-versions/{version_id}", response_model=ResumeVersionOut)
async def get_resume_version(version_id: uuid.UUID, user: CurrentUser,
                             session: SessionDep) -> ResumeVersionOut:
    return ResumeVersionOut.model_validate(await _resume_version(session, user.id, version_id))


@router.post("/resume-versions/{version_id}/decision", response_model=ResumeVersionOut)
async def decide_resume_version(version_id: uuid.UUID, body: DocumentDecision,
                                user: CurrentUser, session: SessionDep) -> ResumeVersionOut:
    row = await _resume_version(session, user.id, version_id)
    _decide(row, body)
    await audit.record(session, user_id=user.id, action=f"resume_version.{row.status}",
                       target_type="resume_version", target_id=row.id,
                       details={"reason": body.reason} if body.reason else None)
    await session.commit()
    return ResumeVersionOut.model_validate(row)


@router.get("/resume-versions/{version_id}/download")
async def download_resume_version(version_id: uuid.UUID, user: CurrentUser,
                                  session: SessionDep, storage: StorageDep,
                                  format: Literal["docx", "pdf"] = "docx") -> Response:
    row = await _resume_version(session, user.id, version_id)
    if format == "pdf":
        return _pdf(await to_pdf(resume_html(row.content)), f"resume-{row.id}.pdf")
    return await _download(storage, row.storage_key, f"resume-{row.id}.docx")


# ---- cover letters ------------------------------------------------------------------------

@router.post("/jobs/{job_id}/cover-letters", response_model=CoverLetterOut,
             status_code=status.HTTP_201_CREATED)
async def generate_cover_letter(job_id: uuid.UUID, body: CoverLetterIn, user: CurrentUser,
                                session: SessionDep, llm: LLMDep,
                                storage: StorageDep) -> CoverLetterOut:
    await _job(session, job_id)
    try:
        out = await cover_letter_agent.run(session, cover_letter_agent.CoverLetterInput(
            user_id=user.id, job_id=job_id, tone=body.tone, max_words=body.max_words,
            use_llm=body.use_llm), llm, storage)
    except ValueError as exc:
        raise ValidationFailed(str(exc)) from exc
    await session.commit()
    return CoverLetterOut.model_validate(await session.get(CoverLetter, out.cover_letter_id))


@router.get("/cover-letters", response_model=list[CoverLetterOut])
async def list_cover_letters(user: CurrentUser, session: SessionDep,
                             job_id: uuid.UUID | None = None) -> list[CoverLetterOut]:
    q = select(CoverLetter).where(CoverLetter.user_id == user.id)
    if job_id:
        q = q.where(CoverLetter.job_posting_id == job_id)
    rows = await session.scalars(q.order_by(CoverLetter.created_at.desc()).limit(100))
    return [CoverLetterOut.model_validate(r) for r in rows]


async def _cover_letter(session: SessionDep, user_id: uuid.UUID,
                        letter_id: uuid.UUID) -> CoverLetter:
    row = await session.get(CoverLetter, letter_id)
    if row is None or row.user_id != user_id:
        raise NotFoundError("Cover letter not found")
    return row


@router.get("/cover-letters/{letter_id}", response_model=CoverLetterOut)
async def get_cover_letter(letter_id: uuid.UUID, user: CurrentUser,
                           session: SessionDep) -> CoverLetterOut:
    return CoverLetterOut.model_validate(await _cover_letter(session, user.id, letter_id))


@router.post("/cover-letters/{letter_id}/edits", response_model=CoverLetterOut,
             status_code=status.HTTP_201_CREATED)
async def edit_cover_letter(letter_id: uuid.UUID, body: CoverLetterEdit, user: CurrentUser,
                            session: SessionDep, storage: StorageDep) -> CoverLetterOut:
    """The user's own edit is saved as a new version; the generated one is kept."""
    base = await _cover_letter(session, user.id, letter_id)
    new = CoverLetter(id=uuid7(), user_id=user.id, job_posting_id=base.job_posting_id,
                      content=body.content, fact_ids=base.fact_ids, tone=base.tone,
                      model="user-edit", prompt_version=base.prompt_version,
                      status=DocumentStatus.DRAFT)
    new.storage_key = f"users/{user.id}/generated/cover-letter-{new.id}.docx"
    me = await load_profile(session, user.id)
    await storage.put(new.storage_key, render_letter_docx(
        body.content, me.name, contact_line(me.location, me.phone, me.contact_email,
                                            me.linkedin_url, me.portfolio_url)), DOCX)
    session.add(new)
    await session.commit()
    return CoverLetterOut.model_validate(new)


@router.post("/cover-letters/{letter_id}/decision", response_model=CoverLetterOut)
async def decide_cover_letter(letter_id: uuid.UUID, body: DocumentDecision,
                              user: CurrentUser, session: SessionDep) -> CoverLetterOut:
    row = await _cover_letter(session, user.id, letter_id)
    _decide(row, body)
    await audit.record(session, user_id=user.id, action=f"cover_letter.{row.status}",
                       target_type="cover_letter", target_id=row.id,
                       details={"reason": body.reason} if body.reason else None)
    await session.commit()
    return CoverLetterOut.model_validate(row)


@router.get("/cover-letters/{letter_id}/download")
async def download_cover_letter(letter_id: uuid.UUID, user: CurrentUser,
                                session: SessionDep, storage: StorageDep,
                                format: Literal["docx", "pdf"] = "docx") -> Response:
    row = await _cover_letter(session, user.id, letter_id)
    if format == "pdf":
        me = await load_profile(session, user.id)
        return _pdf(await to_pdf(letter_html(row.content, me.name, contact_line(
            me.location, me.phone, me.contact_email, me.linkedin_url, me.portfolio_url))),
            f"cover-letter-{row.id}.pdf")
    return await _download(storage, row.storage_key, f"cover-letter-{row.id}.docx")


def _decide(row: Any, body: DocumentDecision) -> None:
    if row.status != DocumentStatus.DRAFT:
        raise ConflictError(f"This document is already {row.status}")
    row.status = DocumentStatus.APPROVED if body.approved else DocumentStatus.REJECTED
    row.decided_at = datetime.now(UTC)


def _pdf(data: bytes, filename: str) -> Response:
    return Response(content=data, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


async def _download(storage: Storage, key: str | None, filename: str) -> Response:
    if not key:
        raise NotFoundError("No file stored for this document")
    return Response(content=await storage.get(key), media_type=DOCX,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})
