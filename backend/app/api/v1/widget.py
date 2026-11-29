"""Widget appearance and embedding origins."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request
from sqlalchemy import func, select

from app.auth.deps import DB, CurrentPrincipal, Principal, require_role
from app.db import set_context
from app.models import Tenant
from app.modules.support.widget import WidgetConfig, config_for
from app.modules.tenancy.service import audit

router = APIRouter(tags=["widget"])


class PublicWidgetConfig(WidgetConfig):
    sandbox: bool = True
    # True when the running model provider is the rule-based mock. Taken from the provider the
    # API actually runs, so the widget can never present simulated answers as a real model's.
    simulated: bool
    # Phase 8C: voice is offered only if the tenant enabled it AND a speech service is
    # configured. speech_simulated = the test engine (labelled in the widget).
    voice_available: bool = False


class StaffWidgetConfig(WidgetConfig):
    widget_public_key: str


@router.get("/public/widget/{public_key}/config")
async def public_config(
    public_key: Annotated[str, Path(min_length=4, max_length=100)], db: DB, request: Request
) -> PublicWidgetConfig:
    """Unauthenticated: only what any visitor of an embedding page could see anyway."""
    tenant_id = await db.scalar(select(func.resolve_widget_key(public_key)))
    if tenant_id is None:
        raise HTTPException(404, "Unknown widget key")
    await set_context(db, tenant_id=tenant_id)
    tenant = await db.get(Tenant, tenant_id)
    assert tenant is not None  # noqa: S101
    config = config_for(tenant.name, tenant.settings)
    return PublicWidgetConfig(
        **config.model_dump(),
        simulated=request.app.state.runtime.provider.simulated,
        voice_available=config.voice_enabled and request.app.state.speech.configured,
    )


@router.get("/widget-config")
async def read_config(db: DB, principal: CurrentPrincipal) -> StaffWidgetConfig:
    tenant = await db.get(Tenant, principal.tenant_id)
    assert tenant is not None  # noqa: S101
    return StaffWidgetConfig(
        **config_for(tenant.name, tenant.settings).model_dump(),
        widget_public_key=tenant.widget_public_key,
    )


@router.put("/widget-config")
async def save_config(
    body: WidgetConfig,
    db: DB,
    principal: Annotated[Principal, Depends(require_role("admin"))],
) -> StaffWidgetConfig:
    tenant = await db.get(Tenant, principal.tenant_id, with_for_update=True)
    assert tenant is not None  # noqa: S101
    tenant.settings = {**(tenant.settings or {}), "widget": body.model_dump()}
    audit(
        db, principal.tenant_id, "user", principal.user_id, "widget.updated", tenant.id,
        {"allowed_origins": body.allowed_origins},
    )  # fmt: skip
    return StaffWidgetConfig(**body.model_dump(), widget_public_key=tenant.widget_public_key)
