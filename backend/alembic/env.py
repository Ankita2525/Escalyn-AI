import asyncio
import os

from sqlalchemy.ext.asyncio import create_async_engine

from alembic import context


def _run(connection):  # type: ignore[no-untyped-def]
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()


async def main() -> None:
    # Migrations use the owner role; the API never does.
    engine = create_async_engine(os.environ["MIGRATION_DATABASE_URL"])
    async with engine.connect() as conn:
        await conn.run_sync(_run)
    await engine.dispose()


asyncio.run(main())
