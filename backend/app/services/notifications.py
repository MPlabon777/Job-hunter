"""In-app notifications. Other channels (email) are added on top of this in Phase 7.

Notification text never includes resume content, answers or contact details: only job
titles, companies, counts and links inside the app.
"""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ids import uuid7
from app.db.models import Notification


def notify(session: AsyncSession, user_id: uuid.UUID, type_: str, title: str,
           body: str | None = None, link: str | None = None) -> Notification:
    note = Notification(id=uuid7(), user_id=user_id, type=type_, title=title[:300], body=body,
                        link=link, channel="in_app")
    session.add(note)
    return note
