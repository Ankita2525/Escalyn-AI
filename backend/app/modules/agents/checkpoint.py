"""Durable checkpoints with one tenant-pinned connection per turn.

The tenant is fixed in the connection's startup options and the connection is closed when
the turn ends, so there is no pool through which one tenant's setting could reach another.
Autocommit: no transaction is ever open while a model is being called.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from sqlalchemy.engine import make_url


def thread_id(tenant_id: UUID, conversation_id: UUID, turn_id: UUID) -> str:
    """One thread per turn: state and budgets never bleed between turns. History comes from
    the messages table, which also contains operator replies."""
    return f"{tenant_id}:{conversation_id}:{turn_id}"


@asynccontextmanager
async def tenant_checkpointer(
    database_url: str, tenant_id: UUID
) -> AsyncIterator[AsyncPostgresSaver]:
    dsn = make_url(database_url).set(drivername="postgresql").render_as_string(hide_password=False)
    # `tenant_id` is typed as UUID, so it cannot smuggle extra options into the string.
    options = f"-c app.tenant_id={UUID(str(tenant_id))} -c search_path=lg"
    async with await AsyncConnection.connect(
        dsn, autocommit=True, prepare_threshold=0, row_factory=dict_row, options=options
    ) as conn:
        yield AsyncPostgresSaver(conn)
