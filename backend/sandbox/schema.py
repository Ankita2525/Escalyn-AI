"""SANDBOX commerce schema. Owned by the sandbox service, not by Escalyn.

It is a stand-in for an external system (think Shopify), so it is NOT part of Escalyn's
Alembic history: it has its own schema, its own database role and its own idempotent setup.
Escalyn's roles have no access to it; the only way in is HTTP.

Run with the OWNER connection:  python -m sandbox.schema
"""

import asyncio
import os

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

SANDBOX_ROLE = "escalyn_sandbox"

DDL = [
    "CREATE SCHEMA IF NOT EXISTS sandbox",
    "REVOKE ALL ON SCHEMA sandbox FROM PUBLIC",
    """CREATE TABLE IF NOT EXISTS sandbox.sb_customers (
  tenant_id uuid NOT NULL, ref text NOT NULL, email text NOT NULL, name text NOT NULL,
  PRIMARY KEY (tenant_id, ref), UNIQUE (tenant_id, email))""",
    """CREATE TABLE IF NOT EXISTS sandbox.sb_products (
  tenant_id uuid NOT NULL, sku text NOT NULL, name text NOT NULL,
  price_cents integer NOT NULL CHECK (price_cents > 0),
  PRIMARY KEY (tenant_id, sku))""",
    """CREATE TABLE IF NOT EXISTS sandbox.sb_orders (
  tenant_id uuid NOT NULL, ref text NOT NULL, customer_ref text NOT NULL,
  status text NOT NULL CHECK (status IN ('processing','shipped','delivered','cancelled')),
  currency text NOT NULL DEFAULT 'USD', total_cents integer NOT NULL CHECK (total_cents > 0),
  placed_at timestamptz NOT NULL, delivered_at timestamptz, cancelled_at timestamptz,
  PRIMARY KEY (tenant_id, ref),
  FOREIGN KEY (tenant_id, customer_ref) REFERENCES sandbox.sb_customers (tenant_id, ref))""",
    """CREATE TABLE IF NOT EXISTS sandbox.sb_order_items (
  tenant_id uuid NOT NULL, order_ref text NOT NULL, sku text NOT NULL,
  quantity integer NOT NULL CHECK (quantity > 0),
  unit_price_cents integer NOT NULL CHECK (unit_price_cents > 0),
  PRIMARY KEY (tenant_id, order_ref, sku),
  FOREIGN KEY (tenant_id, order_ref) REFERENCES sandbox.sb_orders (tenant_id, ref)
    ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, sku) REFERENCES sandbox.sb_products (tenant_id, sku))""",
    """CREATE TABLE IF NOT EXISTS sandbox.sb_shipments (
  tenant_id uuid NOT NULL, order_ref text NOT NULL, carrier text NOT NULL,
  tracking_number text NOT NULL, status text NOT NULL, last_location text NOT NULL,
  updated_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, order_ref),
  FOREIGN KEY (tenant_id, order_ref) REFERENCES sandbox.sb_orders (tenant_id, ref)
    ON DELETE CASCADE)""",
    """CREATE TABLE IF NOT EXISTS sandbox.sb_refunds (
  tenant_id uuid NOT NULL, ref text NOT NULL, order_ref text NOT NULL,
  amount_cents integer NOT NULL CHECK (amount_cents > 0), currency text NOT NULL,
  reason text NOT NULL, status text NOT NULL, idempotency_key text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, ref), UNIQUE (tenant_id, idempotency_key),
  FOREIGN KEY (tenant_id, order_ref) REFERENCES sandbox.sb_orders (tenant_id, ref)
    ON DELETE CASCADE)""",
    # The last line of defence: an item can be refunded once, whatever key is used.
    """CREATE TABLE IF NOT EXISTS sandbox.sb_refund_items (
  tenant_id uuid NOT NULL, order_ref text NOT NULL, sku text NOT NULL, refund_ref text NOT NULL,
  PRIMARY KEY (tenant_id, order_ref, sku),
  FOREIGN KEY (tenant_id, refund_ref) REFERENCES sandbox.sb_refunds (tenant_id, ref)
    ON DELETE CASCADE)""",
    """CREATE TABLE IF NOT EXISTS sandbox.sb_tickets (
  tenant_id uuid NOT NULL, ref text NOT NULL, customer_ref text NOT NULL, order_ref text,
  subject text NOT NULL, status text NOT NULL DEFAULT 'open', idempotency_key text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, ref), UNIQUE (tenant_id, idempotency_key))""",
    """CREATE TABLE IF NOT EXISTS sandbox.sb_idempotency (
  tenant_id uuid NOT NULL, key text NOT NULL, customer_ref text NOT NULL,
  operation text NOT NULL, request_hash text NOT NULL,
  status_code integer NOT NULL, response jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, key))""",
    """CREATE TABLE IF NOT EXISTS sandbox.sb_faults (
  tenant_id uuid NOT NULL,
  operation text NOT NULL CHECK (operation IN ('read','cancel','refund','ticket','lookup')),
  mode text NOT NULL
    CHECK (mode IN ('http_500','unavailable','timeout','delay','commit_then_timeout')),
  delay_ms integer NOT NULL DEFAULT 0 CHECK (delay_ms BETWEEN 0 AND 30000),
  remaining integer CHECK (remaining IS NULL OR remaining >= 0),
  PRIMARY KEY (tenant_id, operation))""",
    # Stands in for the customer's email inbox: one-time codes are delivered here.
    """CREATE TABLE IF NOT EXISTS sandbox.sb_outbox (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, tenant_id uuid NOT NULL,
  recipient text NOT NULL, subject text NOT NULL, body text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now())""",
    f"GRANT USAGE ON SCHEMA sandbox TO {SANDBOX_ROLE}",
    f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA sandbox TO {SANDBOX_ROLE}",
]

TABLES = [
    "sb_outbox", "sb_faults", "sb_idempotency", "sb_tickets", "sb_refund_items", "sb_refunds",
    "sb_shipments", "sb_order_items", "sb_orders", "sb_products", "sb_customers",
]  # fmt: skip


async def setup(owner_url: str) -> None:
    engine = create_async_engine(owner_url)
    async with engine.begin() as conn:
        for statement in DDL:
            await conn.execute(text(statement))
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(setup(os.environ["MIGRATION_DATABASE_URL"]))
