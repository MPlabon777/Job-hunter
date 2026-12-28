"""Resume upload, storage and parsing into extracted profile facts."""

import hashlib
import uuid
from collections import Counter
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import NotFoundError, ValidationFailed
from app.core.ids import uuid7
from app.core.logging import get_logger
from app.db.models import JobPosting, Resume, UserProfile
from app.documents.parser import ParsedFact, parse_blocks
from app.documents.readers import DOCX_TYPE, PDF_TYPE, read_document, sniff_content_type
from app.documents.render import render_resume_docx
from app.services import audit, facts
from app.services.storage import Storage

log = get_logger(__name__)
EXTENSIONS = {DOCX_TYPE: "docx", PDF_TYPE: "pdf", "text/plain": "txt"}


async def upload(
    session: AsyncSession,
    storage: Storage,
    user_id: uuid.UUID,
    filename: str,
    data: bytes,
    ip: str | None,
) -> Resume:
    if not data:
        raise ValidationFailed("The file is empty")
    if len(data) > get_settings().max_upload_bytes:
        raise ValidationFailed("The file is larger than the upload limit")
    content_type = sniff_content_type(data, filename)
    if content_type is None:
        raise ValidationFailed("Only .docx, .pdf and .txt resumes are supported")
    resume_id = uuid7()
    key = f"users/{user_id}/resumes/{resume_id}.{EXTENSIONS[content_type]}"
    await storage.put(key, data, content_type)
    resume = Resume(
        id=resume_id,
        user_id=user_id,
        storage_key=key,
        filename=filename[:255],
        content_type=content_type,
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        is_original=True,
    )
    session.add(resume)
    await audit.record(session, action="resume.upload", user_id=user_id, ip=ip,
                       target_type="resume", target_id=resume_id,
                       details={"size_bytes": len(data), "content_type": content_type})
    return resume


async def from_profile(session: AsyncSession, storage: Storage, user_id: uuid.UUID,
                       ip: str | None) -> Resume:
    # The agents build on services, so this one is imported where it is used.
    from app.agents.common.profile import load_profile
    from app.agents.resume.agent import build_content

    profile = await load_profile(session, user_id)
    if not profile.name:
        raise ValidationFailed("Add your name first")
    if not profile.jobs and not profile.bullets:
        raise ValidationFailed("Add at least one job first")
    # No posting to aim at: every section in its normal order.
    general = JobPosting(id=uuid7(), title="", required_skills=[], description_text="")
    resume = await upload(session, storage, user_id, "resume.docx",
                          render_resume_docx(build_content(profile, general)), ip)
    resume.parsed_at = datetime.now(UTC)  # its facts are already in the profile
    return resume


async def get(session: AsyncSession, user_id: uuid.UUID, resume_id: uuid.UUID) -> Resume:
    resume = await session.scalar(
        select(Resume).where(Resume.id == resume_id, Resume.user_id == user_id)
    )
    if resume is None:
        raise NotFoundError("Resume not found")
    return resume


def _walk(items: list[ParsedFact]) -> list[ParsedFact]:
    out: list[ParsedFact] = []
    for f in items:
        out.append(f)
        out.extend(_walk(f.children))
    return out


async def parse(
    session: AsyncSession, storage: Storage, user_id: uuid.UUID, resume_id: uuid.UUID
) -> dict[str, object]:
    resume = await get(session, user_id, resume_id)
    data = await storage.get(resume.storage_key)
    try:
        parsed = parse_blocks(read_document(data, resume.content_type))
    except Exception as exc:  # malformed files must not crash the request
        resume.parse_error = f"{type(exc).__name__}: could not read the document"
        log.warning("resume.parse_failed", resume_id=str(resume_id), error=type(exc).__name__)
        raise ValidationFailed("The resume could not be read") from exc

    created = await facts.replace_extracted_facts(session, user_id, resume.id, parsed.facts)
    filled = await _fill_empty_profile_fields(session, user_id, parsed.contact)
    resume.parsed_at = datetime.now(UTC)
    resume.parse_error = None
    await audit.record(session, action="resume.parse", user_id=user_id, target_type="resume",
                       target_id=resume.id, details={"facts_created": created})
    counts = Counter(f.kind.value for f in _walk(parsed.facts))
    return {
        "resume_id": resume.id,
        "facts_created": created,
        "facts_by_kind": dict(counts),
        "contact_fields_found": sorted(parsed.contact),
        "profile_fields_filled": filled,
        "unparsed_lines": len(parsed.unparsed),
    }


async def _fill_empty_profile_fields(
    session: AsyncSession, user_id: uuid.UUID, contact: dict[str, str]
) -> list[str]:
    """Copy contact details from the resume into the profile, never overwriting user edits."""
    profile = await session.get(UserProfile, user_id)
    if profile is None:
        return []
    filled: list[str] = []
    if contact.get("full_name"):
        first, _, last = contact["full_name"].partition(" ")
        if not profile.first_name:
            profile.first_name, filled = first, [*filled, "first_name"]
        if not profile.last_name and last:
            profile.last_name, filled = last, [*filled, "last_name"]
    mapping = {
        "headline": "headline",
        "email": "contact_email",
        "phone": "phone",
        "location": "location",
    }
    for src, dest in mapping.items():
        if contact.get(src) and not getattr(profile, dest):
            setattr(profile, dest, contact[src])
            filled.append(dest)
    if contact.get("linkedin_url") and not profile.linkedin_url:
        url = contact["linkedin_url"]
        profile.linkedin_url = url if url.startswith("http") else f"https://{url}"
        filled.append("linkedin_url")
    return filled
