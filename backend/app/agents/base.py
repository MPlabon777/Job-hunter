"""Shared agent plumbing: run records and structured logs for every agent invocation."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ids import uuid7
from app.db.enums import TaskStatus
from app.db.models import AgentLog, AgentRun


class AgentRecorder:
    def __init__(self, session: AsyncSession, run: AgentRun) -> None:
        self.session = session
        self.run = run

    def log(self, message: str, level: str = "info", **data: Any) -> None:
        self.session.add(AgentLog(id=uuid7(), user_id=self.run.user_id, run_id=self.run.id,
                                  level=level, message=message, data=data))

    def usage(self, tokens_in: int, tokens_out: int) -> None:
        self.run.tokens_in += tokens_in
        self.run.tokens_out += tokens_out


@asynccontextmanager
async def agent_run(
    session: AsyncSession, user_id: uuid.UUID, agent: str, thread_id: str | None = None
) -> AsyncIterator[AgentRecorder]:
    run = AgentRun(id=uuid7(), user_id=user_id, agent=agent, thread_id=thread_id,
                   status=TaskStatus.RUNNING, started_at=datetime.now(UTC), tokens_in=0,
                   tokens_out=0)
    session.add(run)
    await session.flush()  # logs reference the run; no ORM relationship orders the inserts
    recorder = AgentRecorder(session, run)
    try:
        yield recorder
    except Exception as exc:
        run.status = TaskStatus.FAILED
        run.error = f"{type(exc).__name__}: {exc}"[:500]
        run.finished_at = datetime.now(UTC)
        raise
    run.status = TaskStatus.SUCCEEDED
    run.finished_at = datetime.now(UTC)
