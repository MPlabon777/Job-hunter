"""LangGraph checkpoint storage.

Production keeps graph state in PostgreSQL (AsyncPostgresSaver), so a paused workflow
(for example one waiting for document approval) survives restarts and can be resumed by any
API process or worker. Tests may use the in-memory saver.

The checkpoint tables are created by the schema owner (`python -m
app.agents.orchestrator.checkpoint`, run by the compose `migrate` service). They hold only
IDs, scores and step names, never resume text or contact details; access goes through
thread IDs taken from RLS-protected application rows.
"""

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import lru_cache

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver

from app.core.config import get_settings


def _psycopg_url(url: str) -> str:
    for prefix in ("postgresql+asyncpg://", "postgresql+psycopg://"):
        if url.startswith(prefix):
            return "postgresql://" + url[len(prefix):]
    return url


@lru_cache
def _memory_saver() -> InMemorySaver:
    return InMemorySaver()


@asynccontextmanager
async def checkpointer() -> AsyncIterator[BaseCheckpointSaver]:  # type: ignore[type-arg]
    settings = get_settings()
    if settings.checkpoint_backend == "memory":
        yield _memory_saver()
        return
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    async with AsyncPostgresSaver.from_conn_string(_psycopg_url(settings.database_url)) as saver:
        yield saver


async def setup(url: str | None = None) -> None:
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    # Read the owner URL straight from the environment so the migrate step does not need
    # the application's secrets.
    target = _psycopg_url(url or os.environ.get("MIGRATION_DATABASE_URL")
                          or get_settings().migration_database_url)
    async with AsyncPostgresSaver.from_conn_string(target) as saver:
        await saver.setup()


if __name__ == "__main__":
    asyncio.run(setup())
