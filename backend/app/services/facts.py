"""The verified-fact store: the only source generators may draw claims from."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.core.ids import uuid7
from app.db.enums import FactStatus
from app.db.models import ProfileFact
from app.documents.parser import ParsedFact


async def replace_extracted_facts(
    session: AsyncSession, user_id: uuid.UUID, resume_id: uuid.UUID, facts: list[ParsedFact]
) -> int:
    """Re-parsing a resume replaces its unreviewed facts; reviewed facts are kept."""
    await session.execute(
        delete(ProfileFact).where(
            ProfileFact.user_id == user_id,
            ProfileFact.source_resume_id == resume_id,
            ProfileFact.status == FactStatus.EXTRACTED,
            ProfileFact.parent_id.is_(None),
        )
    )
    count = 0

    def add(fact: ParsedFact, parent_id: uuid.UUID | None, position: int) -> None:
        nonlocal count
        row = ProfileFact(
            id=uuid7(),
            user_id=user_id,
            kind=fact.kind,
            status=FactStatus.EXTRACTED,
            payload=fact.payload,
            parent_id=parent_id,
            source_resume_id=resume_id,
            source_span=fact.source_span,
            position=position,
        )
        session.add(row)
        count += 1
        for i, child in enumerate(fact.children):
            add(child, row.id, i)

    for i, fact in enumerate(facts):
        add(fact, None, i)
    return count


async def get_fact(session: AsyncSession, user_id: uuid.UUID, fact_id: uuid.UUID) -> ProfileFact:
    fact = await session.scalar(
        select(ProfileFact).where(ProfileFact.id == fact_id, ProfileFact.user_id == user_id)
    )
    if fact is None:
        raise NotFoundError("Fact not found")
    return fact


def mark(fact: ProfileFact, status: FactStatus) -> None:
    fact.status = status
    fact.verified_at = datetime.now(UTC) if status == FactStatus.VERIFIED else None


async def verified_facts(session: AsyncSession, user_id: uuid.UUID) -> list[ProfileFact]:
    """What resume and cover-letter generation will be allowed to use."""
    result = await session.scalars(
        select(ProfileFact)
        .where(ProfileFact.user_id == user_id, ProfileFact.status == FactStatus.VERIFIED)
        .order_by(ProfileFact.position)
    )
    return list(result)
