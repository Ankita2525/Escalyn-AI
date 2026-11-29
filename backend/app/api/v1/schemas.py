from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.auth.deps import Role

Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_lower=True, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
    ),
]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")  # e.g. a client-supplied tenant_id is rejected


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class DevLoginIn(Strict):
    email: Email


class TokenOut(BaseModel):
    token: str


class TenantIn(Strict):
    name: Name
    slug: Slug


class TenantPatch(Strict):
    name: Name


class TenantOut(Out):
    id: UUID
    name: str
    slug: str
    widget_public_key: str


class MyMembership(BaseModel):
    tenant_id: UUID
    tenant_name: str
    tenant_slug: str
    role: Role


class MeOut(BaseModel):
    id: UUID
    email: str
    name: str
    memberships: list[MyMembership]


class MemberIn(Strict):
    email: Email
    name: Name
    role: Role


class MemberPatch(Strict):
    role: Role


class MemberOut(BaseModel):
    id: UUID
    user_id: UUID
    email: str
    name: str
    role: Role


class SessionIn(Strict):
    widget_public_key: Annotated[str, StringConstraints(min_length=4, max_length=100)]


class SessionOut(BaseModel):
    token: str
    expires_at: datetime


class ConversationOut(Out):
    id: UUID
    status: str
    owner_type: str
    last_message_at: datetime
    created_at: datetime


class MessageIn(Strict):
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    client_id: UUID | None = None  # resend the same id to retry safely


class ConversationStatus(Out):
    """What a customer may know. No operator identity, priority or internal state."""

    id: UUID
    status: str
    owner_type: str
    assistant_working: bool
    last_message_at: datetime


class CitationPublic(Out):
    """What a customer sees of a citation snapshot: no internal ids."""

    ref: int
    document_title: str
    version: int
    section_path: str
    page: int | None
    row: int | None
    quote: str


class MessageOut(Out):
    id: UUID
    role: str
    content: str
    citations: list[CitationPublic] = []
    client_id: UUID | None = None
    created_at: datetime
    # For an AI reply written by a model turn: whether that turn ran on the mock (from the
    # recorded run). None for customer, staff and code-written (action result) messages.
    simulated_turn: bool | None = None
    # Phase 8C: may this message be read aloud? A hint for the widget; the speech route
    # enforces the same rule itself.
    speakable: bool = False


AiStatus = Literal["replied", "handed_off", "human_owned", "suppressed", "interrupted", "duplicate"]


class PostMessageOut(MessageOut):
    """The stored customer message, plus what the AI did with it."""

    ai_status: AiStatus
    reply: MessageOut | None = None
    simulated: bool  # true = MOCK MODEL, a deterministic simulation
