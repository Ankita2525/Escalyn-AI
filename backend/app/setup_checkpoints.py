"""Create LangGraph's checkpoint tables in schema `lg` and isolate them per tenant.

Run with the OWNER connection after `alembic upgrade head` (the migrate service does).
The API role can never run DDL here. Idempotent.

The library's tables have no tenant column, so every thread id is
"<tenant_id>:<conversation_id>:<turn_id>" and row-level security compares that prefix with
the connection's app.tenant_id. No setting means no rows.
"""

import asyncio
import os

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection
from psycopg.rows import dict_row

TABLES = ["checkpoints", "checkpoint_blobs", "checkpoint_writes"]
POLICY = "split_part(thread_id, ':', 1) = NULLIF(current_setting('app.tenant_id', true), '')"


async def setup(owner_url: str) -> None:
    dsn = owner_url.replace("+asyncpg", "")
    async with await AsyncConnection.connect(
        dsn, autocommit=True, prepare_threshold=0, row_factory=dict_row
    ) as conn:
        await conn.execute("CREATE SCHEMA IF NOT EXISTS lg")
        await conn.execute("SET search_path = lg")
        await AsyncPostgresSaver(conn).setup()
        await conn.execute("REVOKE ALL ON SCHEMA lg FROM PUBLIC")
        await conn.execute("GRANT USAGE ON SCHEMA lg TO escalyn_app")
        for table in TABLES:
            async with conn.transaction():  # never visible to the app without its policy
                await conn.execute(f"ALTER TABLE lg.{table} ENABLE ROW LEVEL SECURITY")
                await conn.execute(f"DROP POLICY IF EXISTS tenant_isolation ON lg.{table}")
                await conn.execute(
                    f"CREATE POLICY tenant_isolation ON lg.{table} "
                    f"USING ({POLICY}) WITH CHECK ({POLICY})"
                )
                await conn.execute(
                    f"GRANT SELECT, INSERT, UPDATE, DELETE ON lg.{table} TO escalyn_app"
                )


if __name__ == "__main__":
    asyncio.run(setup(os.environ["MIGRATION_DATABASE_URL"]))
