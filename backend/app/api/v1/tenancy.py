from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select

from app.api.v1 import schemas as s
from app.auth import tokens
from app.auth.deps import DB, Config, CurrentIdentity, CurrentPrincipal, Principal, require_role
from app.models import Membership, Tenant, User
from app.modules.tenancy.service import audit, create_tenant, ensure_not_last_admin

router = APIRouter(tags=["tenancy"])
dev_router = APIRouter(tags=["dev-auth"])  # mounted only when AUTH_MODE=dev

Admin = Annotated[Principal, Depends(require_role("admin"))]
AdminOrManager = Annotated[Principal, Depends(require_role("admin", "manager"))]


@dev_router.post("/auth/dev/login")
async def dev_login(body: s.DevLoginIn, db: DB, settings: Config) -> s.TokenOut:
    """Local demo only: passwordless sign-in for seeded users. Never creates accounts."""
    user = await db.scalar(select(User).where(User.email == body.email))
    if user is None:
        raise HTTPException(401, "Unknown demo user. Run the seed command first.")
    return s.TokenOut(token=tokens.issue_dev_staff_token(user.id, settings))


@router.get("/me")
async def me(db: DB, identity: CurrentIdentity) -> s.MeOut:
    rows = await db.execute(
        select(Membership, Tenant)
        .join(Tenant, Tenant.id == Membership.tenant_id)
        .where(Membership.user_id == identity.user.id)
        .order_by(Tenant.name)
    )
    return s.MeOut(
        id=identity.user.id,
        email=identity.user.email,
        name=identity.user.name,
        memberships=[
            s.MyMembership(tenant_id=t.id, tenant_name=t.name, tenant_slug=t.slug, role=m.role)
            for m, t in rows
        ],
    )


@router.post("/tenants", status_code=201)
async def onboard(body: s.TenantIn, db: DB, identity: CurrentIdentity) -> s.TenantOut:
    claims = identity.claims
    if claims is None:  # an MCP credential never reaches here (not in MCP_ROUTES); defence in depth
        raise HTTPException(403, "Not available to MCP credentials")
    if claims.clerk_org_id and claims.clerk_org_role not in ("admin", "org:admin"):
        raise HTTPException(403, "Only a Clerk organization admin can set up this organization")
    tenant = await create_tenant(
        db,
        user_id=identity.user.id,
        name=body.name,
        slug=body.slug,
        clerk_org_id=claims.clerk_org_id,
    )
    await db.refresh(tenant)
    return s.TenantOut.model_validate(tenant)


async def _tenant(db: DB, principal: Principal) -> Tenant:
    tenant = await db.get(Tenant, principal.tenant_id)
    if tenant is None:
        raise HTTPException(404, "Organization not found")
    return tenant


@router.get("/tenant")
async def get_tenant(db: DB, principal: CurrentPrincipal) -> s.TenantOut:
    return s.TenantOut.model_validate(await _tenant(db, principal))


@router.patch("/tenant")
async def update_tenant(body: s.TenantPatch, db: DB, principal: Admin) -> s.TenantOut:
    tenant = await _tenant(db, principal)
    tenant.name = body.name
    audit(db, principal.tenant_id, "user", principal.user_id, "tenant.updated", tenant.id)
    return s.TenantOut.model_validate(tenant)


def _member_out(membership: Membership, user: User) -> s.MemberOut:
    return s.MemberOut(
        id=membership.id, user_id=user.id, email=user.email, name=user.name, role=membership.role
    )


@router.get("/members")
async def list_members(db: DB, principal: AdminOrManager) -> list[s.MemberOut]:
    rows = await db.execute(
        select(Membership, User)
        .join(User, User.id == Membership.user_id)
        .where(Membership.tenant_id == principal.tenant_id)
        .order_by(User.email)
    )
    return [_member_out(m, u) for m, u in rows]


@router.post("/members", status_code=201)
async def add_member(body: s.MemberIn, db: DB, principal: Admin) -> s.MemberOut:
    user = await db.scalar(select(User).where(User.email == body.email))
    if user is None:
        user = User(email=body.email, name=body.name)
        db.add(user)
        await db.flush()
    membership = Membership(tenant_id=principal.tenant_id, user_id=user.id, role=body.role)
    db.add(membership)
    await db.flush()  # a duplicate membership raises IntegrityError -> 409
    audit(
        db,
        principal.tenant_id,
        "user",
        principal.user_id,
        "member.added",
        membership.id,
        {"role": body.role},
    )
    # Echo the submitted name: don't disclose the stored profile of a user from another tenant.
    return s.MemberOut(
        id=membership.id, user_id=user.id, email=user.email, name=body.name, role=body.role
    )


async def _member(db: DB, principal: Principal, member_id: UUID) -> Membership:
    membership = await db.scalar(
        select(Membership).where(
            Membership.id == member_id, Membership.tenant_id == principal.tenant_id
        )
    )
    if membership is None:
        raise HTTPException(404, "Member not found")
    return membership


@router.patch("/members/{member_id}")
async def change_role(
    member_id: UUID, body: s.MemberPatch, db: DB, principal: Admin
) -> s.MemberOut:
    membership = await _member(db, principal, member_id)
    if body.role != "admin":
        await ensure_not_last_admin(db, principal.tenant_id, membership)
    membership.role = body.role
    audit(
        db,
        principal.tenant_id,
        "user",
        principal.user_id,
        "member.role_changed",
        member_id,
        {"role": body.role},
    )
    user = await db.get_one(User, membership.user_id)
    return _member_out(membership, user)


@router.delete("/members/{member_id}", status_code=204)
async def remove_member(member_id: UUID, db: DB, principal: Admin) -> Response:
    membership = await _member(db, principal, member_id)
    await ensure_not_last_admin(db, principal.tenant_id, membership)
    await db.delete(membership)
    audit(db, principal.tenant_id, "user", principal.user_id, "member.removed", member_id)
    return Response(status_code=204)
