"""Typed tools and the only code path that can run them.

Permission is decided here from a static allowlist, never from anything a model says.
A "mutate" tool only PROPOSES an action; see modules/actions for what may execute it.
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.db import set_context
from app.modules.agents import business_tools as business
from app.modules.agents.deps import TurnDeps
from app.modules.knowledge.retrieval import format_evidence_for_prompt, retrieve

EVIDENCE_TOP_K = 6  # the answering passage is not always ranked first


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")  # e.g. a smuggled tenant_id is rejected


class SearchKnowledgeInput(ToolInput):
    query: str = Field(min_length=1, max_length=1000)


class CustomerInput(ToolInput):
    pass  # identity comes from the session, never from arguments


class OrderInput(ToolInput):
    order_ref: str | None = Field(default=None, pattern=r"^[A-Za-z0-9\-]{1,40}$")


class ProposalInput(ToolInput):
    order_ref: str | None = Field(default=None, pattern=r"^[A-Za-z0-9\-]{1,40}$")
    # The customer's own words, passed by code. Used for item, reason and amount matching.
    customer_text: str = Field(default="", max_length=4000)
    agent: str = Field(default="", max_length=20)  # set by run_tool, never by a caller


class ToolResult(BaseModel):
    tool: str
    kind: Literal["read", "mutate"]
    status: Literal["ok", "unavailable", "not_permitted", "invalid_arguments", "failed"]
    data: dict[str, Any] | None = None
    message: str = ""


@dataclass(frozen=True)
class ToolSpec:
    kind: Literal["read", "mutate"]
    input_model: type[ToolInput]
    handler: Callable[[TurnDeps, Any], Awaitable[dict[str, Any]]]


async def _search_knowledge(deps: TurnDeps, args: SearchKnowledgeInput) -> dict[str, Any]:
    embedder = deps.embedder()
    async with deps.sessions() as db, db.begin():  # short; closed before any model call
        await set_context(db, tenant_id=deps.tenant_id, audience="public")
        result = await retrieve(
            db,
            tenant_id=deps.tenant_id,
            audience="public",  # hardcoded: customer-facing agents cannot ask for more
            query=args.query,
            embedder=embedder,
            settings=deps.settings,
            top_k=EVIDENCE_TOP_K,
        )
    if any(p.visibility != "public" for p in result.evidence):
        raise RuntimeError("Non-public passage reached a customer-facing agent")
    return {
        "sufficient": result.sufficient,
        "abstain_reason": result.abstain_reason,
        "evidence": [
            {
                "ref": c.ref,
                "chunk_id": str(c.chunk_id),
                "document_id": str(c.document_id),
                "document_title": c.document_title,
                "version": c.version,
                "section_path": c.section_path,
                "page": c.page,
                "row": c.row,
                "content": p.content,
                "visibility": p.visibility,
            }
            for c, p in zip(result.citations, result.evidence, strict=True)
        ],
        "prompt_block": format_evidence_for_prompt(result.evidence) if result.evidence else "",
    }


REGISTRY: dict[str, ToolSpec] = {
    "search_knowledge": ToolSpec("read", SearchKnowledgeInput, _search_knowledge),
    # Read-only: return verified commerce data for the verified customer.
    "lookup_customer": ToolSpec("read", CustomerInput, business.lookup_customer),
    "get_order": ToolSpec("read", OrderInput, business.get_order),
    "track_order": ToolSpec("read", OrderInput, business.track_order),
    "check_refund_eligibility": ToolSpec("read", OrderInput, business.check_refund_eligibility),
    # Mutating: these create a proposal. They cannot execute or authorize anything.
    "request_refund": ToolSpec("mutate", ProposalInput, business.request_refund),
    "cancel_order": ToolSpec("mutate", ProposalInput, business.cancel_order),
    "create_support_ticket": ToolSpec("mutate", ProposalInput, business.create_support_ticket),
}

_TRANSACTION_TOOLS = frozenset(set(REGISTRY) - {"search_knowledge"})
ALLOWLIST: dict[str, frozenset[str]] = {
    "supervisor": frozenset(),
    "knowledge": frozenset({"search_knowledge"}),
    "transaction": _TRANSACTION_TOOLS,
    "escalation": frozenset(),  # ownership transfer is done by the publish step, not a tool
    "single": frozenset(REGISTRY),
}


async def run_tool(deps: TurnDeps, agent: str, name: str, arguments: dict[str, Any]) -> ToolResult:
    deps.budget.tool_call()
    started = datetime.now(UTC)
    spec = REGISTRY.get(name)

    async def done(result: ToolResult, **attrs: Any) -> ToolResult:
        await deps.tracer.record("tool", agent, name, result.status, started=started, **attrs)
        return result

    if spec is None or name not in ALLOWLIST.get(agent, frozenset()):
        kind: Literal["read", "mutate"] = spec.kind if spec else "read"
        return await done(
            ToolResult(tool=name, kind=kind, status="not_permitted", message="Not allowed")
        )
    try:
        args = spec.input_model.model_validate(arguments)
    except ValidationError:
        return await done(ToolResult(tool=name, kind=spec.kind, status="invalid_arguments"))
    if isinstance(args, ProposalInput):
        args = args.model_copy(update={"agent": agent})
    try:
        async with asyncio.timeout(
            max(
                0.01, min(deps.settings.agent_tool_timeout_seconds, deps.budget.remaining_seconds())
            )
        ):
            data = await spec.handler(deps, args)
    except Exception as exc:  # timeouts, database or embedding failures
        return await done(
            ToolResult(tool=name, kind=spec.kind, status="failed"), error_type=type(exc).__name__
        )
    extra: dict[str, Any] = {}
    if name != "search_knowledge":  # statuses only: no account data in traces
        extra = {"tool_kind": spec.kind, "business_status": data["status"]}
    else:
        extra = {
            "sufficient": data["sufficient"],
            "passages": [
                {"ref": e["ref"], "title": e["document_title"], "section": e["section_path"]}
                for e in data["evidence"]
            ],
        }
    return await done(ToolResult(tool=name, kind=spec.kind, status="ok", data=data), **extra)
