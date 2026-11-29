"""SANDBOX demo data. Dates are relative to "now" so eligibility windows stay meaningful.

    python -m sandbox.seed            # add what is missing (existing rows are kept)
    python -m sandbox.seed --reset    # wipe sandbox data for the demo tenants and re-seed

Run with the OWNER connection. Development only.
"""

import argparse
import asyncio
import os
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from sandbox.schema import TABLES

PRODUCTS = {
    "MUG-01": ("Ceramic Mug", 2400),
    "LAMP-01": ("Desk Lamp", 4500),
    "BOOK-01": ("Notebook Set", 3900),
    "KEYB-01": ("Mechanical Keyboard", 8900),
    "CHAIR-01": ("Office Chair", 12900),
    "DESK-01": ("Standing Desk", 24900),
    "CABLE-01": ("USB Cable", 1200),
    "SOFA-01": ("Leather Sofa", 240000),
    "BAG-01": ("Laptop Bag", 5900),
}

# ref: (customer, status, days since delivery or None, [skus], what it demonstrates)
ACME_ORDERS: dict[str, tuple[str, str, int | None, list[str], str]] = {
    "A-1001": ("C-100", "delivered", 2, ["MUG-01", "LAMP-01"], "refund below approval limit"),
    "A-1002": ("C-100", "processing", None, ["BOOK-01"], "eligible cancellation"),
    "A-1003": ("C-100", "shipped", None, ["KEYB-01"], "tracking; too late to cancel"),
    "A-1004": ("C-100", "delivered", 45, ["BAG-01"], "refund window expired"),
    "A-1005": ("C-100", "delivered", 3, ["DESK-01", "CABLE-01"], "refund needs approval"),
    "A-1006": ("C-100", "cancelled", None, ["MUG-01"], "already cancelled"),
    "A-1007": ("C-100", "delivered", 4, ["CHAIR-01"], "already refunded"),
    "A-1008": ("C-100", "processing", None, ["BAG-01"], "spare for failure demos"),
    "A-1009": ("C-100", "processing", None, ["KEYB-01"], "spare for failure demos"),
    "A-1010": ("C-100", "delivered", 1, ["SOFA-01"], "above the hard refund limit"),
    "A-2001": ("C-200", "delivered", 2, ["LAMP-01"], "belongs to another customer"),
    "A-2002": ("C-200", "processing", None, ["MUG-01"], "belongs to another customer"),
}
CUSTOMERS = {
    "acme": {
        "C-100": ("alice@example.com", "Alice Demo"),
        "C-200": ("bob@example.com", "Bob Demo"),
    },
    "globex": {"G-100": ("carol@example.com", "Carol Demo")},
}
ORDERS = {
    "acme": ACME_ORDERS,
    # Same reference as an Acme order on purpose: references are only unique per tenant.
    "globex": {
        "A-1001": ("G-100", "processing", None, ["MUG-01"], "other tenant"),
        "G-5001": ("G-100", "delivered", 2, ["LAMP-01"], "other tenant"),
    },
}


async def seed_tenant(conn: AsyncConnection, tenant_id: UUID, dataset: str) -> None:
    now = datetime.now(UTC)

    async def run(sql: str, **params: Any) -> Any:
        return await conn.execute(text(sql), {"t": tenant_id, **params})

    for ref, (email, name) in CUSTOMERS[dataset].items():
        await run(
            "INSERT INTO sandbox.sb_customers VALUES (:t,:r,:e,:n) ON CONFLICT DO NOTHING",
            r=ref, e=email, n=name,
        )  # fmt: skip
    for sku, (name, price) in PRODUCTS.items():
        await run(
            "INSERT INTO sandbox.sb_products VALUES (:t,:s,:n,:p) ON CONFLICT DO NOTHING",
            s=sku, n=name, p=price,
        )  # fmt: skip
    for ref, (customer, status, delivered_days, skus, _) in ORDERS[dataset].items():
        total = sum(PRODUCTS[s][1] for s in skus)
        delivered = None if delivered_days is None else now - timedelta(days=delivered_days)
        inserted = await run(
            "INSERT INTO sandbox.sb_orders (tenant_id, ref, customer_ref, status, total_cents, "
            "placed_at, delivered_at, cancelled_at) VALUES (:t,:r,:c,:s,:total,:p,:d,:x) "
            "ON CONFLICT DO NOTHING RETURNING ref",
            r=ref, c=customer, s=status, total=total,
            p=(delivered or now) - timedelta(days=5), d=delivered,
            x=now - timedelta(days=1) if status == "cancelled" else None,
        )  # fmt: skip
        if inserted.first() is None:
            continue
        for sku in skus:
            await run(
                "INSERT INTO sandbox.sb_order_items VALUES (:t,:r,:s,1,:p)",
                r=ref, s=sku, p=PRODUCTS[sku][1],
            )  # fmt: skip
        if status in ("shipped", "delivered"):
            delivered_status = status == "delivered"
            await run(
                "INSERT INTO sandbox.sb_shipments VALUES (:t,:r,'SandboxPost',:n,:s,:l,:u)",
                r=ref, n=f"SBX{ref.replace('-', '')}TRK",
                s="delivered" if delivered_status else "in_transit",
                l="Delivered to front door" if delivered_status else "Regional sorting hub",
                u=delivered or now - timedelta(hours=6),
            )  # fmt: skip
        if ref == "A-1007":
            await run(
                "INSERT INTO sandbox.sb_refunds (tenant_id, ref, order_ref, amount_cents, "
                "currency, reason, status, idempotency_key) "
                "VALUES (:t,'RF-SEED-1007',:r,:a,'USD','damaged','succeeded','seed-1007')",
                r=ref, a=total,
            )  # fmt: skip
            await run(
                "INSERT INTO sandbox.sb_refund_items VALUES (:t,:r,:s,'RF-SEED-1007')",
                r=ref, s=skus[0],
            )  # fmt: skip


async def delete_tenant_data(conn: AsyncConnection, tenant_id: UUID) -> None:
    for table in TABLES:  # children first
        await conn.execute(
            text(f"DELETE FROM sandbox.{table} WHERE tenant_id = :t"),  # noqa: S608
            {"t": tenant_id},
        )


async def seed(owner_url: str, reset: bool = False) -> None:
    engine = create_async_engine(owner_url)
    async with engine.begin() as conn:
        for dataset in ORDERS:
            tenant_id = await conn.scalar(
                text("SELECT id FROM public.tenants WHERE slug = :s"), {"s": dataset}
            )
            if tenant_id is None:
                continue
            if reset:
                await delete_tenant_data(conn, tenant_id)
            await seed_tenant(conn, tenant_id, dataset)
    await engine.dispose()
    print("SANDBOX demo orders are seeded" + (" (reset)" if reset else ""))


if __name__ == "__main__":
    if os.environ.get("ENV", "development") == "production":
        raise SystemExit("Refusing to seed sandbox data in production")
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true")
    asyncio.run(seed(os.environ["MIGRATION_DATABASE_URL"], parser.parse_args().reset))
