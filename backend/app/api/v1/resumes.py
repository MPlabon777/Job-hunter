import uuid

from fastapi import APIRouter, Request, Response, UploadFile, status
from sqlalchemy import select

from app.api.deps import CurrentUser, SessionDep, StorageDep, client_ip
from app.core.config import get_settings
from app.core.errors import ValidationFailed
from app.db.models import Resume
from app.schemas.resumes import ParseSummary, ResumeOut
from app.services import audit
from app.services import resumes as resume_service

router = APIRouter(prefix="/resumes", tags=["resumes"])


@router.post("", response_model=ResumeOut, status_code=status.HTTP_201_CREATED)
async def upload_resume(
    file: UploadFile,
    request: Request,
    user: CurrentUser,
    session: SessionDep,
    storage: StorageDep,
) -> ResumeOut:
    limit = get_settings().max_upload_bytes
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise ValidationFailed("The file is larger than the upload limit")
    resume = await resume_service.upload(
        session, storage, user.id, file.filename or "resume", data, client_ip(request)
    )
    await session.commit()
    await session.refresh(resume)
    return ResumeOut.model_validate(resume)


@router.post("/from-profile", response_model=ResumeOut, status_code=status.HTTP_201_CREATED)
async def build_resume(request: Request, user: CurrentUser, session: SessionDep,
                       storage: StorageDep) -> ResumeOut:
    """Make a resume from the verified facts alone, for someone who has no file to upload."""
    resume = await resume_service.from_profile(session, storage, user.id, client_ip(request))
    await session.commit()
    await session.refresh(resume)
    return ResumeOut.model_validate(resume)


@router.get("", response_model=list[ResumeOut])
async def list_resumes(user: CurrentUser, session: SessionDep) -> list[ResumeOut]:
    rows = await session.scalars(
        select(Resume).where(Resume.user_id == user.id).order_by(Resume.created_at.desc())
    )
    return [ResumeOut.model_validate(r) for r in rows]


@router.get("/{resume_id}", response_model=ResumeOut)
async def get_resume(resume_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> ResumeOut:
    return ResumeOut.model_validate(await resume_service.get(session, user.id, resume_id))


@router.get("/{resume_id}/download")
async def download_resume(
    resume_id: uuid.UUID, user: CurrentUser, session: SessionDep, storage: StorageDep
) -> Response:
    resume = await resume_service.get(session, user.id, resume_id)
    data = await storage.get(resume.storage_key)
    safe_name = "".join(c for c in resume.filename if c.isalnum() or c in "._- ") or "resume"
    return Response(
        content=data,
        media_type=resume.content_type,
        headers={"Content-Disposition": f'attachment; filename="{safe_name}"'},
    )


@router.post("/{resume_id}/parse", response_model=ParseSummary)
async def parse_resume(
    resume_id: uuid.UUID, user: CurrentUser, session: SessionDep, storage: StorageDep
) -> ParseSummary:
    try:
        summary = await resume_service.parse(session, storage, user.id, resume_id)
    except ValidationFailed:
        await session.commit()  # keep parse_error on the resume
        raise
    await session.commit()
    return ParseSummary.model_validate(summary)


@router.delete("/{resume_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_resume(
    resume_id: uuid.UUID, request: Request, user: CurrentUser, session: SessionDep,
    storage: StorageDep,
) -> None:
    """Deletes the file. Facts the user already verified are kept, unlinked from the file."""
    resume = await resume_service.get(session, user.id, resume_id)
    await session.delete(resume)
    await audit.record(session, action="resume.delete", user_id=user.id, target_type="resume",
                       target_id=resume_id, ip=client_ip(request))
    await session.commit()
    await storage.delete(resume.storage_key)
