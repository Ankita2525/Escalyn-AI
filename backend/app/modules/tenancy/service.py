import secrets
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import set_context
from app.models import AuditLog, Membership, Tenant


def audit(
    db: AsyncSession,
    tenant_id: UUID,
    actor_type: str,
    actor_id: UUID,
    action: str,
    target: object,
    detail: dict[str, Any] | None = None,
) -> None:
    db.add(
        AuditLog(
            tenant_id=tenant_id,
            actor_type=actor_type,
            actor_id=str(actor_id),
            action=action,
            target=str(target),
            detail=detail or {},
        )
    )


async def create_tenant(
    db: AsyncSession, *, user_id: UUID, name: str, slug: str, clerk_org_id: str | None
) -> Tenant:
    """Onboarding needs no RLS bypass: we pick the id first, scope the transaction to it,
    and the WITH CHECK policies allow only rows for that id."""
    tenant_id = uuid4()
    await set_context(db, tenant_id=tenant_id)
    tenant = Tenant(
        id=tenant_id,
        name=name,
        slug=slug,
        clerk_org_id=clerk_org_id,
        widget_public_key=f"wk_{secrets.token_urlsafe(18)}",
    )
    db.add(tenant)
    await db.flush()
    db.add(Membership(tenant_id=tenant_id, user_id=user_id, role="admin"))
    audit(db, tenant_id, "user", user_id, "tenant.created", tenant_id)
    await db.flush()
    return tenant


async def ensure_not_last_admin(db: AsyncSession, tenant_id: UUID, member: Membership) -> None:
    # FOR UPDATE serializes two admins demoting each other at the same moment.
    admins = (
        await db.scalars(
            select(Membership.id)
            .where(Membership.tenant_id == tenant_id, Membership.role == "admin")
            .order_by(Membership.id)
            .with_for_update()
        )
    ).all()
    if member.id in admins and len(admins) == 1:
        raise HTTPException(409, "An organization must keep at least one admin")
