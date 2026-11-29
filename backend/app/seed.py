"""Seed two demo tenants (two, so isolation can be shown). Idempotent. Development only.

Uses the OWNER connection because it writes across tenants.
"""

import asyncio
import os

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models import Membership, Tenant, User

TENANTS = {
    "acme": ("Acme Store", "wk_demo_acme"),
    "globex": ("Globex Supply", "wk_demo_globex"),
}
# The bundled demo storefront is opened as http://127.0.0.1:3000/store so that it is a
# DIFFERENT origin from the widget (http://localhost:3000), like a real customer website.
DEMO_WIDGETS = {
    "acme": {
        "display_name": "Acme Store Support",
        "brand_color": "#d3b477",  # Champagne Gold: the demo storefront's approved accent
        "welcome_message": "Hi! Ask about our policies, or track and manage a sandbox order.",
        "position": "right",
        "logo_text": "AC",
        "allowed_origins": ["http://127.0.0.1:3000"],
    },
}
USERS = [
    ("admin@acme.example", "Ada Admin", "acme", "admin"),
    ("manager@acme.example", "Max Manager", "acme", "manager"),
    ("operator@acme.example", "Olive Operator", "acme", "operator"),
    ("admin@globex.example", "Gus Admin", "globex", "admin"),
    ("founder@new.example", "Nia Founder", None, None),  # no org yet: shows onboarding
]


async def seed(owner_url: str) -> None:
    engine = create_async_engine(owner_url)
    async with async_sessionmaker(engine)() as db, db.begin():
        tenants = {}
        for slug, (name, key) in TENANTS.items():
            tenant = await db.scalar(select(Tenant).where(Tenant.slug == slug))
            if tenant is None:
                tenant = Tenant(name=name, slug=slug, widget_public_key=key)
                db.add(tenant)
                await db.flush()
            if slug in DEMO_WIDGETS and "widget" not in (tenant.settings or {}):
                tenant.settings = {**(tenant.settings or {}), "widget": DEMO_WIDGETS[slug]}
            tenants[slug] = tenant
        for email, name, org, role in USERS:
            user = await db.scalar(select(User).where(User.email == email))
            if user is None:
                user = User(email=email, name=name)
                db.add(user)
                await db.flush()
            if (
                org
                and role
                and not await db.scalar(
                    select(Membership).where(
                        Membership.tenant_id == tenants[org].id, Membership.user_id == user.id
                    )
                )
            ):
                db.add(Membership(tenant_id=tenants[org].id, user_id=user.id, role=role))
    await engine.dispose()
    print("Seeded demo users:", ", ".join(u[0] for u in USERS))


if __name__ == "__main__":
    if os.environ.get("ENV", "development") == "production":
        raise SystemExit("Refusing to seed demo users in production")
    asyncio.run(seed(os.environ["MIGRATION_DATABASE_URL"]))
