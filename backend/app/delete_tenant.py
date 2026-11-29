"""Permanently delete one tenant: rows (by cascade), LangGraph checkpoints (by trigger) and
its SANDBOX commerce data. Operator command; uses the OWNER connection; no HTTP route.

    python -m app.delete_tenant --tenant-slug acme --yes
"""

import argparse
import asyncio
import os

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from sandbox.seed import delete_tenant_data


class UnresolvedActions(Exception):
    pass


async def delete_tenant(owner_url: str, slug: str, *, force: bool = False) -> bool:
    """One transaction: either everything about the tenant goes, or nothing does."""
    engine = create_async_engine(owner_url)
    try:
        async with engine.begin() as conn:
            tenant_id = await conn.scalar(
                text("SELECT id FROM tenants WHERE slug = :s FOR UPDATE"), {"s": slug}
            )
            if tenant_id is None:
                return False
            open_count = await conn.scalar(
                text(
                    "SELECT count(*) FROM actions WHERE tenant_id = :t "
                    "AND state IN ('executing','unknown_outcome')"
                ),
                {"t": tenant_id},
            )
            if open_count and not force:
                raise UnresolvedActions(
                    f"{open_count} action(s) have an unresolved outcome. Reconcile them first, "
                    "or pass --force."
                )
            await conn.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": tenant_id})
            if await conn.scalar(text("SELECT to_regclass('sandbox.sb_customers') IS NOT NULL")):
                await delete_tenant_data(conn, tenant_id)
        return True
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-slug", required=True)
    parser.add_argument("--yes", action="store_true", help="confirm permanent deletion")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    if not args.yes:
        raise SystemExit("This permanently deletes the tenant. Re-run with --yes.")
    try:
        found = asyncio.run(
            delete_tenant(os.environ["MIGRATION_DATABASE_URL"], args.tenant_slug, force=args.force)
        )
    except UnresolvedActions as exc:
        raise SystemExit(str(exc)) from None
    print("Tenant deleted." if found else "No such tenant.")  # noqa: T201


if __name__ == "__main__":
    main()
