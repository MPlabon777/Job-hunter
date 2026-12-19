"""Build the mapping context (profile, saved answers, work history) for one application.

Used by the Application agent and the extension's fill plan, so both answer the same
questions the same way.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.automation.mapping import MappingContext, SavedAnswer
from app.db.enums import FactKind
from app.db.models import UserProfile, UserVerifiedAnswer
from app.services.facts import verified_facts


async def saved_answers(session: AsyncSession, user_id: uuid.UUID) -> list[SavedAnswer]:
    rows = (await session.scalars(select(UserVerifiedAnswer).where(
        UserVerifiedAnswer.user_id == user_id))).all()
    return [SavedAnswer(key=a.question_key, question=a.question_text, answer=a.answer,
                        sensitive=a.sensitive, reuse_allowed=a.reuse_allowed) for a in rows]


async def past_employers(session: AsyncSession, user_id: uuid.UUID) -> list[str]:
    """Employers named in the user's verified work history."""
    facts = await verified_facts(session, user_id)
    names = [str(f.payload.get("company") or "").strip() for f in facts
             if f.kind == FactKind.JOB]
    return [n for n in dict.fromkeys(names) if n]


async def mapping_context(session: AsyncSession, user_id: uuid.UUID, *,
                          company: str | None, cover_letter_text: str | None = None,
                          resume_path: str | None = None,
                          cover_letter_path: str | None = None) -> MappingContext:
    profile = await session.get(UserProfile, user_id)
    return MappingContext(
        first_name=profile.first_name if profile else None,
        last_name=profile.last_name if profile else None,
        email=profile.contact_email if profile else None,
        phone=profile.phone if profile else None,
        location=profile.location if profile else None,
        linkedin=profile.linkedin_url if profile else None,
        portfolio=profile.portfolio_url if profile else None,
        resume_path=resume_path, cover_letter_path=cover_letter_path,
        cover_letter_text=cover_letter_text,
        answers=await saved_answers(session, user_id),
        company=company, past_employers=await past_employers(session, user_id))
