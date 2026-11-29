"""The operator inbox. Every route is scoped to the staff principal's tenant (and RLS), and
every permission is decided here, never by what the browser shows.

Reading: any staff role. Replying: only the person the conversation is assigned to.
Assigning others' work: manager or admin.
"""

import re
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from pydantic import Field, StringConstraints
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from app.api.v1.actions import ActionOut, present
from app.api.v1.conversations import ConversationState, _locked
from app.api.v1.schemas import CitationPublic, Out, Strict
from app.auth import mcp as mcp_auth
from app.auth.deps import (
    DB,
    Bearer,
    Config,
    CurrentPrincipal,
    Principal,
    get_identity,
    get_principal,
)
from app.db import set_context
from app.models import (
    Action,
    AgentRun,
    AuditLog,
    Conversation,
    ConversationNote,
    ConversationRead,
    Customer,
    CustomerSession,
    Handoff,
    Membership,
    Message,
    NotificationRead,
    OperatorSuggestion,
    User,
)
from app.modules.actions.store import Actor, utcnow
from app.modules.agents.runtime import Runtime
from app.modules.integrations.commerce import (
    CommerceError,
    CommerceNotFound,
    CustomerScope,
    Order,
)
from app.modules.support import copilot, ownership
from app.modules.support.disclosure import copied_internal_titles

router = APIRouter(tags=["inbox"])
Content = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
View = Literal[
    "all", "ai", "human", "escalated", "resolved", "open", "mine", "unassigned", "approvals"
]
Priority = Literal["low", "normal", "high", "urgent"]
# Replies that look like they hold account data are withheld from later model prompts.
_ACCOUNT_DATA = re.compile(
    r"\b[A-Z]{1,4}-\d{3,12}\b|[\w.+-]+@[\w-]+\.[\w.]+|[$€£]\s?\d|\b\d{6,}\b", re.I
)
ORDER_REF = re.compile(r"\b[A-Z]{1,4}-\d{3,12}\b")


class InboxItem(Out):
    id: UUID
    status: str
    owner_type: str
    owner_user_id: UUID | None
    owner_name: str | None
    priority: str
    last_message_at: datetime
    created_at: datetime
    customer_name: str | None
    customer_email: str | None
    verified: bool
    last_message: str | None
    last_message_role: str | None
    unread: int
    pending_approvals: int
    problem_actions: int


class StaffMessage(Out):
    id: UUID
    role: str
    content: str
    citations: list[CitationPublic] = []
    author_name: str | None = None
    sensitive: bool
    created_at: datetime


class NoteOut(Out):
    id: UUID
    content: str
    author_name: str
    created_at: datetime


class HandoffItem(Out):
    id: UUID
    summary: dict[str, Any]
    reason: str
    category: str
    priority: str
    created_at: datetime
    accepted_at: datetime | None
    accepted_by_name: str | None = None
    run_id: UUID | None


class RunLink(Out):
    id: UUID
    status: str
    outcome: str | None
    created_at: datetime


class SuppressedDraft(Out):
    content: str
    suppressed_reason: str
    created_at: datetime


class ConversationDetail(Out):
    conversation: InboxItem
    version: int
    verified_until: datetime | None
    messages: list[StaffMessage]
    actions: list[ActionOut]
    handoffs: list[HandoffItem]
    notes: list[NoteOut]
    runs: list[RunLink]
    suppressed: list[SuppressedDraft]


class Assignee(Out):
    user_id: UUID
    name: str
    role: str


_ITEMS = """
SELECT v.id, v.status, v.owner_type, v.owner_user_id, o.name AS owner_name, v.priority,
  v.last_message_at, v.created_at, c.name AS customer_name, c.email AS customer_email,
  COALESCE(s.verified AND s.verified_until > now() AND s.revoked_at IS NULL
           AND s.expires_at > now(), false) AS verified,
  CASE WHEN m.content IS NULL THEN NULL ELSE left(m.content, 160) END AS last_message,
  m.role AS last_message_role,
  (SELECT count(*) FROM messages u WHERE u.tenant_id = v.tenant_id AND u.conversation_id = v.id
     AND u.role = 'customer' AND u.created_at > COALESCE(r.last_read_at, '-infinity')) AS unread,
  (SELECT count(*) FROM actions a WHERE a.tenant_id = v.tenant_id AND a.conversation_id = v.id
     AND a.state = 'awaiting_approval') AS pending_approvals,
  (SELECT count(*) FROM actions a WHERE a.tenant_id = v.tenant_id AND a.conversation_id = v.id
     AND a.state = 'unknown_outcome') AS problem_actions
FROM conversations v
JOIN customer_sessions s ON s.tenant_id = v.tenant_id AND s.id = v.session_id
LEFT JOIN customers c ON c.tenant_id = v.tenant_id
  AND c.id = COALESCE(v.customer_id, s.customer_id)
LEFT JOIN users o ON o.id = v.owner_user_id
LEFT JOIN conversation_reads r ON r.tenant_id = v.tenant_id AND r.conversation_id = v.id
  AND r.user_id = :user
JOIN LATERAL (SELECT content, role FROM messages x
  WHERE x.tenant_id = v.tenant_id AND x.conversation_id = v.id
  ORDER BY x.created_at DESC, x.id LIMIT 1) m ON true
WHERE v.tenant_id = :tenant
"""

_VIEWS: dict[str, str] = {
    "all": "",
    "open": "AND v.status <> 'resolved'",
    "ai": "AND v.owner_type = 'ai' AND v.status <> 'resolved'",
    "human": "AND v.owner_type = 'human' AND v.status <> 'resolved'",
    "escalated": "AND v.status = 'escalated'",
    "resolved": "AND v.status = 'resolved'",
    "mine": "AND v.owner_user_id = :user AND v.status <> 'resolved'",
    "unassigned": (
        "AND v.owner_type = 'human' AND v.owner_user_id IS NULL AND v.status <> 'resolved'"
    ),
    "approvals": (
        "AND EXISTS (SELECT 1 FROM actions p WHERE p.tenant_id = v.tenant_id "
        "AND p.conversation_id = v.id AND p.state = 'awaiting_approval')"
    ),
}


async def _items(
    db: DB, principal: Principal, *, view: str = "all", q: str = "",
    priority: str | None = None, conversation_id: UUID | None = None, limit: int = 100,
) -> list[InboxItem]:  # fmt: skip
    params: dict[str, Any] = {
        "tenant": principal.tenant_id, "user": principal.user_id, "limit": limit,
    }  # fmt: skip
    clauses = [_VIEWS[view]]  # fixed SQL fragments; every value below is a bound parameter
    if priority:
        clauses.append("AND v.priority = :priority")
        params["priority"] = priority
    if conversation_id:
        clauses.append("AND v.id = :conversation")
        params["conversation"] = conversation_id
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        clauses.append(
            "AND (c.name ILIKE :q OR c.email ILIKE :q OR EXISTS (SELECT 1 FROM messages f "
            "WHERE f.tenant_id = v.tenant_id AND f.conversation_id = v.id "
            "AND f.content ILIKE :q))"
        )
        params["q"] = f"%{escaped}%"
    sql = f"{_ITEMS} {' '.join(clauses)} ORDER BY v.last_message_at DESC, v.id LIMIT :limit"  # noqa: S608
    rows = await db.execute(text(sql), params)
    return [InboxItem.model_validate(dict(r._mapping)) for r in rows]


@router.get("/inbox")
async def inbox(
    db: DB,
    principal: CurrentPrincipal,
    view: View = "open",
    q: Annotated[str, Query(max_length=100)] = "",
    priority: Priority | None = None,
) -> list[InboxItem]:
    items = await _items(db, principal, view=view, q=q.strip(), priority=priority)
    return [_for_mcp(i) for i in items] if principal.mcp else items


def _for_mcp(item: InboxItem) -> InboxItem:
    """MCP credentials never receive customer contact details or unmasked previews."""
    return item.model_copy(
        update={"customer_email": None, "last_message": mcp_auth.mask_text(item.last_message)}
    )


@router.get("/assignees")
async def assignees(db: DB, principal: CurrentPrincipal) -> list[Assignee]:
    rows = await db.execute(
        select(User.id, User.name, Membership.role)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.tenant_id == principal.tenant_id)
        .order_by(User.name)
    )
    return [Assignee(user_id=i, name=n, role=r) for i, n, r in rows]


@router.get("/inbox/{conversation_id}")
async def inbox_detail(
    conversation_id: UUID, db: DB, principal: CurrentPrincipal
) -> ConversationDetail:
    items = await _items(db, principal, conversation_id=conversation_id)
    conversation = await db.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id, Conversation.tenant_id == principal.tenant_id
        )
    )
    if conversation is None or not items:
        raise HTTPException(404, "Conversation not found")
    session = await db.get(CustomerSession, conversation.session_id)
    messages = await db.execute(
        select(Message, User.name)
        .outerjoin(User, User.id == Message.author_user_id)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.desc(), Message.id)
        .limit(300)
    )
    notes = await db.execute(
        select(ConversationNote, User.name)
        .join(User, User.id == ConversationNote.author_user_id)
        .where(ConversationNote.conversation_id == conversation_id)
        .order_by(ConversationNote.created_at)
    )
    handoffs = await db.execute(
        select(Handoff, User.name)
        .outerjoin(User, User.id == Handoff.accepted_by)
        .where(Handoff.conversation_id == conversation_id)
        .order_by(Handoff.created_at.desc())
        .limit(10)
    )
    actions = await db.scalars(
        select(Action)
        .where(Action.conversation_id == conversation_id)
        .order_by(Action.created_at.desc())
        .limit(50)
    )
    runs = await db.scalars(
        select(AgentRun)
        .where(AgentRun.conversation_id == conversation_id)
        .order_by(AgentRun.created_at.desc())
        .limit(20)
    )
    suppressed = await db.scalars(
        select(OperatorSuggestion)
        .where(OperatorSuggestion.conversation_id == conversation_id)
        .order_by(OperatorSuggestion.created_at.desc())
        .limit(5)
    )
    detail = ConversationDetail(
        conversation=items[0],
        version=conversation.version,
        verified_until=session.verified_until if session and session.verified else None,
        messages=[
            StaffMessage(
                id=m.id,
                role=m.role,
                content=m.content,
                citations=m.citations,
                author_name=name,
                sensitive=m.sensitive,
                created_at=m.created_at,
            )
            for m, name in reversed(messages.all())
        ],  # fmt: skip
        actions=[present(a) for a in actions],
        handoffs=[
            HandoffItem(
                id=h.id,
                summary=h.summary,
                reason=h.reason,
                category=h.category,
                priority=h.priority,
                created_at=h.created_at,
                accepted_at=h.accepted_at,
                accepted_by_name=name,
                run_id=h.run_id,
            )
            for h, name in handoffs
        ],  # fmt: skip
        notes=[
            NoteOut(id=n.id, content=n.content, author_name=name, created_at=n.created_at)
            for n, name in notes
        ],
        runs=[RunLink.model_validate(r) for r in runs],
        suppressed=[SuppressedDraft.model_validate(s) for s in suppressed],
    )
    if principal.mcp is None:
        return detail
    # MCP credential: withhold verified account data and contact details in the API itself.
    return detail.model_copy(
        update={
            "conversation": _for_mcp(detail.conversation),
            "messages": [
                m.model_copy(update={"content": mcp_auth.WITHHELD, "citations": []})
                if m.sensitive else m
                for m in detail.messages
            ],
            "handoffs": [
                h.model_copy(update={"summary": mcp_auth.mask_text(h.summary)})
                for h in detail.handoffs
            ],
            "suppressed": [
                s.model_copy(update={"content": mcp_auth.mask_text(s.content)})
                for s in detail.suppressed
            ],
        }
    )  # fmt: skip


async def _staff(
    request: Request, settings: Config, credentials: Bearer, tenant_id: UUID | None
) -> Principal:
    """Own short transaction: nothing stays open across commerce or model calls."""
    runtime: Runtime = request.app.state.runtime
    async with runtime.sessions() as db, db.begin():
        identity = await get_identity(request, db, settings, credentials)
        return await get_principal(db, identity, tenant_id)


class OrderLookup(Out):
    order_ref: str
    order: Order | None
    problem: str | None
    sandbox: bool = True


@router.get("/inbox/{conversation_id}/orders")
async def related_orders(
    conversation_id: UUID,
    request: Request,
    settings: Config,
    credentials: Bearer,
    x_tenant_id: Annotated[UUID | None, Header()] = None,
) -> list[OrderLookup]:
    """SANDBOX orders mentioned in this conversation, read with the LINKED customer's
    scope, so the commerce service still enforces ownership."""
    principal = await _staff(request, settings, credentials, x_tenant_id)
    runtime: Runtime = request.app.state.runtime
    async with runtime.sessions() as db, db.begin():
        await set_context(db, tenant_id=principal.tenant_id, audience="staff")
        conversation = await db.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id, Conversation.tenant_id == principal.tenant_id
            )
        )
        if conversation is None:
            raise HTTPException(404, "Conversation not found")
        session = await db.get(CustomerSession, conversation.session_id)
        customer_id = conversation.customer_id or (session.customer_id if session else None)
        customer = await db.get(Customer, customer_id) if customer_id else None
        if customer is None:
            return []
        refs: list[str] = [
            str(a.params["order_ref"])
            for a in await db.scalars(
                select(Action).where(Action.conversation_id == conversation_id)
            )
            if a.params.get("order_ref")
        ]
        for content in await db.scalars(
            select(Message.content)
            .where(Message.conversation_id == conversation_id, Message.role == "customer")
            .order_by(Message.created_at.desc())
            .limit(30)
        ):
            refs += ORDER_REF.findall(content.upper())
        external = customer.external_ref
    scope = CustomerScope(tenant_id=principal.tenant_id, customer_ref=external)
    found = []
    for ref in list(dict.fromkeys(refs))[:5]:
        try:
            order = await runtime.commerce.get_order(scope, ref)
            found.append(OrderLookup(order_ref=ref, order=order, problem=None))
        except CommerceNotFound:
            problem = "Not on this customer's account"
            found.append(OrderLookup(order_ref=ref, order=None, problem=problem))
        except CommerceError:
            found.append(
                OrderLookup(order_ref=ref, order=None, problem="SANDBOX service unavailable")
            )
    return found


class ReplyIn(Strict):
    content: Content
    client_id: UUID
    contains_account_data: bool = False
    acknowledge_internal: bool = False
    copilot_draft_id: UUID | None = None


@router.post("/inbox/{conversation_id}/messages", status_code=201)
async def reply(
    conversation_id: UUID, body: ReplyIn, db: DB, principal: CurrentPrincipal
) -> StaffMessage:
    """A person's reply. Requires ownership, taken under the same row lock the AI's publish
    step uses, so the AI and a person can never both answer."""
    conversation = await _locked(db, principal.tenant_id, conversation_id)
    user = await db.get_one(User, principal.user_id)
    previous = await db.scalar(
        select(Message).where(
            Message.conversation_id == conversation_id,
            Message.role == "operator",
            Message.client_id == body.client_id,
        )
    )
    if previous is not None:
        if previous.content != body.content or previous.author_user_id != principal.user_id:
            raise HTTPException(409, "This message id was already used")
        return StaffMessage(
            id=previous.id, role=previous.role, content=previous.content, citations=[],
            author_name=user.name, sensitive=previous.sensitive,
            created_at=previous.created_at,
        )  # fmt: skip
    if conversation.status == "resolved":
        raise HTTPException(409, "This conversation is resolved. Reopen it first.")
    if conversation.owner_type != "human":
        raise HTTPException(409, "The AI owns this conversation. Take it over before replying.")
    if conversation.owner_user_id != principal.user_id:
        raise HTTPException(409, "Assign this conversation to yourself before replying.")
    copied = await copied_internal_titles(db, principal.tenant_id, body.content)
    if copied and not body.acknowledge_internal:
        raise HTTPException(
            409,
            "INTERNAL_CONTENT: this reply copies text from internal documents "
            f"({', '.join(copied)[:200]}). Rewrite it, or confirm that it may be shared.",
        )
    message = Message(
        id=uuid4(), tenant_id=principal.tenant_id, conversation_id=conversation_id,
        role="operator", author_user_id=principal.user_id, content=body.content, citations=[],
        client_id=body.client_id,
        sensitive=body.contains_account_data or bool(_ACCOUNT_DATA.search(body.content)),
    )  # fmt: skip
    db.add(message)
    conversation.version += 1
    conversation.last_message_at = utcnow()
    db.add(
        AuditLog(
            tenant_id=principal.tenant_id,
            actor_type="user",
            actor_id=str(principal.user_id),
            action="conversation.replied",
            target=str(conversation_id),
            detail={
                "message_id": str(message.id),
                "internal_content_acknowledged": bool(copied),
                "copilot_draft_id": str(body.copilot_draft_id) if body.copilot_draft_id else None,
            },
        )  # fmt: skip
    )
    await db.flush()
    await db.refresh(message)
    return StaffMessage(
        id=message.id, role=message.role, content=message.content, citations=[],
        author_name=user.name, sensitive=message.sensitive, created_at=message.created_at,
    )  # fmt: skip


class AssignIn(Strict):
    user_id: UUID | None


async def _state_of(db: DB, conversation: Conversation) -> ConversationState:
    await db.flush()
    await db.refresh(conversation)
    return ConversationState.model_validate(conversation)


@router.post("/conversations/{conversation_id}/assign")
async def assign(
    conversation_id: UUID, body: AssignIn, db: DB, principal: CurrentPrincipal
) -> ConversationState:
    conversation = await _locked(db, principal.tenant_id, conversation_id)
    await ownership.assign(db, conversation, principal.user_id, principal.role, body.user_id)
    return await _state_of(db, conversation)


class PriorityIn(Strict):
    priority: Priority


@router.patch("/conversations/{conversation_id}/priority")
async def set_priority(
    conversation_id: UUID, body: PriorityIn, db: DB, principal: CurrentPrincipal
) -> ConversationState:
    """Internal triage only: it does not affect the AI, so the version is unchanged."""
    conversation = await _locked(db, principal.tenant_id, conversation_id)
    if conversation.priority != body.priority:
        conversation.priority = body.priority
        ownership.audit(
            db, conversation, Actor("user", str(principal.user_id)),
            "conversation.priority", {"priority": body.priority},
        )  # fmt: skip
    return await _state_of(db, conversation)


@router.post("/conversations/{conversation_id}/resolve")
async def resolve(conversation_id: UUID, db: DB, principal: CurrentPrincipal) -> ConversationState:
    conversation = await _locked(db, principal.tenant_id, conversation_id)
    await ownership.resolve(db, conversation, principal.user_id, principal.role)
    return await _state_of(db, conversation)


@router.post("/conversations/{conversation_id}/reopen")
async def reopen(conversation_id: UUID, db: DB, principal: CurrentPrincipal) -> ConversationState:
    conversation = await _locked(db, principal.tenant_id, conversation_id)
    await ownership.reopen(db, conversation, principal.user_id)
    return await _state_of(db, conversation)


class ReadIn(Strict):
    message_id: UUID


@router.post("/inbox/{conversation_id}/read", status_code=204)
async def mark_read(
    conversation_id: UUID, body: ReadIn, db: DB, principal: CurrentPrincipal
) -> Response:
    """Per person. Marks read up to the newest message that person's screen showed."""
    seen_at = await db.scalar(
        select(Message.created_at).where(
            Message.id == body.message_id,
            Message.conversation_id == conversation_id,
            Message.tenant_id == principal.tenant_id,
        )
    )
    if seen_at is None:
        raise HTTPException(404, "Message not found")
    statement = insert(ConversationRead).values(
        tenant_id=principal.tenant_id, conversation_id=conversation_id,
        user_id=principal.user_id, last_read_at=seen_at,
    )  # fmt: skip
    await db.execute(
        statement.on_conflict_do_update(
            index_elements=["tenant_id", "conversation_id", "user_id"],
            set_={"last_read_at": statement.excluded.last_read_at},
            where=ConversationRead.last_read_at < statement.excluded.last_read_at,
        )
    )
    return Response(status_code=204)


class NoteIn(Strict):
    content: Content


@router.post("/inbox/{conversation_id}/notes", status_code=201)
async def add_note(
    conversation_id: UUID, body: NoteIn, db: DB, principal: CurrentPrincipal
) -> NoteOut:
    await _locked(db, principal.tenant_id, conversation_id)
    note = ConversationNote(
        id=uuid4(), tenant_id=principal.tenant_id, conversation_id=conversation_id,
        author_user_id=principal.user_id, content=body.content,
    )  # fmt: skip
    db.add(note)
    await db.flush()
    await db.refresh(note)
    user = await db.get_one(User, principal.user_id)
    return NoteOut(
        id=note.id, content=note.content, author_name=user.name, created_at=note.created_at
    )


@router.post("/inbox/{conversation_id}/copilot", status_code=201)
async def ask_copilot(
    conversation_id: UUID,
    request: Request,
    settings: Config,
    credentials: Bearer,
    x_tenant_id: Annotated[UUID | None, Header()] = None,
) -> dict[str, Any]:
    """Suggestions only. Nothing is sent, authorized or executed."""
    principal = await _staff(request, settings, credentials, x_tenant_id)
    return await copilot.generate(
        request.app.state.runtime, principal.tenant_id, principal.user_id, conversation_id
    )


# ---- notifications ------------------------------------------------------------------------


class NotificationOut(Out):
    id: UUID
    kind: str
    conversation_id: UUID
    action_id: UUID | None
    customer_name: str | None
    created_at: datetime
    read: bool


class NotificationList(Out):
    unread: int
    items: list[NotificationOut]


_NOTIFICATIONS = """
FROM notifications n
JOIN conversations v ON v.tenant_id = n.tenant_id AND v.id = n.conversation_id
JOIN customer_sessions s ON s.tenant_id = v.tenant_id AND s.id = v.session_id
LEFT JOIN customers c ON c.tenant_id = v.tenant_id
  AND c.id = COALESCE(v.customer_id, s.customer_id)
LEFT JOIN notification_reads r ON r.tenant_id = n.tenant_id AND r.notification_id = n.id
  AND r.user_id = :user
WHERE n.tenant_id = :tenant
  AND (n.recipient_user_id IS NULL OR n.recipient_user_id = :user)
  AND (NOT n.managers_only OR :manager)
"""


def _visible(principal: Principal) -> dict[str, Any]:
    return {
        "tenant": principal.tenant_id, "user": principal.user_id,
        "manager": principal.role in ownership.SUPERVISORS,
    }  # fmt: skip


@router.get("/notifications")
async def notifications(db: DB, principal: CurrentPrincipal) -> NotificationList:
    params = _visible(principal)
    unread = await db.scalar(
        text(f"SELECT count(*) {_NOTIFICATIONS} AND r.user_id IS NULL"),  # noqa: S608
        params,
    )
    rows = await db.execute(
        text(
            "SELECT n.id, n.kind, n.conversation_id, n.action_id, c.name AS customer_name, "  # noqa: S608
            f"n.created_at, r.user_id IS NOT NULL AS read {_NOTIFICATIONS} "
            "ORDER BY n.created_at DESC LIMIT 30"
        ),
        params,
    )
    return NotificationList(
        unread=int(unread or 0),
        items=[NotificationOut.model_validate(dict(r._mapping)) for r in rows],
    )


class MarkNotificationsIn(Strict):
    ids: list[UUID] = Field(min_length=1, max_length=100)


@router.post("/notifications/read", status_code=204)
async def read_notifications(
    body: MarkNotificationsIn, db: DB, principal: CurrentPrincipal
) -> Response:
    mine = (
        await db.execute(
            text(f"SELECT n.id {_NOTIFICATIONS} AND n.id = ANY(CAST(:ids AS uuid[]))"),  # noqa: S608
            {**_visible(principal), "ids": body.ids},
        )
    ).scalars()
    for notification_id in mine.all():
        await db.execute(
            insert(NotificationRead)
            .values(
                tenant_id=principal.tenant_id,
                notification_id=notification_id,
                user_id=principal.user_id,
                read_at=utcnow(),
            )  # fmt: skip
            .on_conflict_do_nothing()
        )
    return Response(status_code=204)
