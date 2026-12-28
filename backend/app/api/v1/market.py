"""Pay ranges and companies, from the postings already collected."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import CurrentUser, SessionDep
from app.core.errors import ConflictError, NotFoundError
from app.db.models import Company, UserWatchlist
from app.services import market
from app.services.market import CompanyOut, SalariesOut

router = APIRouter(tags=["market"])
Text = Annotated[str | None, Query(max_length=100)]


@router.get("/salaries", response_model=SalariesOut)
async def salaries(user: CurrentUser, session: SessionDep, q: Text = None,
                   location: Text = None) -> SalariesOut:
    return await market.salaries(session, q, location)


@router.get("/companies", response_model=list[CompanyOut])
async def companies(user: CurrentUser, session: SessionDep, q: Text = None) -> list[CompanyOut]:
    return await market.companies(session, user.id, q)


@router.put("/companies/{company_id}/follow", status_code=status.HTTP_204_NO_CONTENT)
async def follow(company_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> None:
    """Search this company's own job board on every run. Unfollow through the watchlist."""
    company = await session.get(Company, company_id)
    if company is None:
        raise NotFoundError("Company not found")
    if not company.ats_board_token:
        raise ConflictError("This company's job board is not known. Add it under Job "
                            "preferences.")
    if await session.get(UserWatchlist, (user.id, company_id)) is None:
        session.add(UserWatchlist(user_id=user.id, company_id=company_id))
    await session.commit()
