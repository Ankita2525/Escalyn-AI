"""SANDBOX one-time-code verification: proves the chat session controls the customer's inbox.

* The code is delivered out of band (the sandbox mailbox stands in for email). The API never
  returns it to the browser that asked.
* Outwardly identical for known and unknown emails, so it cannot be used to find accounts.
* Only an HMAC of the code and of the email is stored. Codes are single use, short lived,
  and limited in guesses; starting is rate limited per session, per email and per tenant.
* Success binds the customer to the SERVER-SIDE session row. A session can never switch to a
  different customer.
"""

import hashlib
import hmac
import secrets
from datetime import timedelta
from uuid import UUID, uuid4

import structlog
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db import set_context
from app.models import AuditLog, Conversation, Customer, CustomerSession, VerificationChallenge
from app.modules.actions.store import utcnow
from app.modules.integrations.commerce import CommerceError, HttpCommerceAdapter

MAX_FAILURES_PER_EMAIL_PER_HOUR = 10


class VerificationError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status, self.message = status, message


def _mac(settings: Settings, *parts: str) -> str:
    key = settings.customer_token_secret.get_secret_value().encode()
    return hmac.new(key, "|".join(("verify", *parts)).encode(), hashlib.sha256).hexdigest()


async def _lock(db: AsyncSession, key: str) -> None:
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": key})


async def start(
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    commerce: HttpCommerceAdapter,
    tenant_id: UUID,
    session_id: UUID,
    email: str,
) -> None:
    email = email.strip().lower()
    email_hash = _mac(settings, "email", str(tenant_id), email)
    try:  # no transaction open during the HTTP call
        customer = await commerce.find_customer(tenant_id, email)
    except CommerceError as exc:
        structlog.get_logger().warning("verification_lookup_failed", code=exc.code)
        raise VerificationError(503, "Verification is unavailable right now.") from None
    code = f"{secrets.randbelow(1_000_000):06d}"
    challenge_id = uuid4()
    async with sessions() as db, db.begin():
        await set_context(db, tenant_id=tenant_id)
        await _lock(db, f"verify:{tenant_id}")  # counts and insert cannot race
        now = utcnow()

        async def count(window: timedelta, *where: object) -> int:
            query = (
                select(func.count())
                .select_from(VerificationChallenge)
                .where(
                    VerificationChallenge.tenant_id == tenant_id,
                    VerificationChallenge.created_at > now - window,
                    *where,  # type: ignore[arg-type]
                )
            )
            return int(await db.scalar(query) or 0)

        limits = [
            (timedelta(minutes=10), settings.verification_starts_per_session,
             (VerificationChallenge.session_id == session_id,)),
            (timedelta(hours=1), settings.verification_starts_per_email,
             (VerificationChallenge.email_hash == email_hash,)),
            (timedelta(hours=1), settings.verification_starts_per_tenant, ()),
        ]  # fmt: skip
        for window, limit, where in limits:
            if await count(window, *where) >= limit:
                raise VerificationError(429, "Too many verification codes. Try again later.")
        db.add(
            VerificationChallenge(
                id=challenge_id,
                tenant_id=tenant_id,
                session_id=session_id,
                email_hash=email_hash,
                customer_ref=customer.ref if customer else None,
                customer_name=customer.name if customer else None,
                customer_email=customer.email if customer else None,
                code_hash=_mac(settings, "code", str(challenge_id), code),
                expires_at=now + timedelta(seconds=settings.verification_code_ttl_seconds),
            )  # fmt: skip
        )
    if customer is None:
        return
    try:
        await commerce.send_email(
            tenant_id, customer.email, "Your SANDBOX verification code",
            f"Your one-time code is {code}. It expires in "
            f"{settings.verification_code_ttl_seconds // 60} minutes.",
        )  # fmt: skip
    except CommerceError:
        structlog.get_logger().warning("verification_code_not_delivered")


async def complete(
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    tenant_id: UUID,
    session_id: UUID,
    code: str,
) -> str:
    """Returns the verified customer's name. Failed guesses are committed before raising."""
    invalid = VerificationError(400, "That code is not valid. Request a new one if needed.")
    problem: VerificationError | None = None
    name = ""
    async with sessions() as db, db.begin():
        await set_context(db, tenant_id=tenant_id)
        session = await db.scalar(
            select(CustomerSession).where(CustomerSession.id == session_id).with_for_update()
        )
        challenge = await db.scalar(
            select(VerificationChallenge)
            .where(VerificationChallenge.session_id == session_id)
            .order_by(VerificationChallenge.created_at.desc())
            .limit(1)
            .with_for_update()
        )
        if (
            session is None
            or challenge is None
            or challenge.consumed_at is not None
            or challenge.expires_at <= utcnow()
            or challenge.attempts >= settings.verification_max_attempts
        ):
            raise invalid
        await _lock(db, f"verify-guess:{tenant_id}:{challenge.email_hash}")
        failures = await db.scalar(
            select(func.coalesce(func.sum(VerificationChallenge.attempts), 0)).where(
                VerificationChallenge.tenant_id == tenant_id,
                VerificationChallenge.email_hash == challenge.email_hash,
                VerificationChallenge.consumed_at.is_(None),
                VerificationChallenge.created_at > utcnow() - timedelta(hours=1),
            )
        )
        if int(failures or 0) >= MAX_FAILURES_PER_EMAIL_PER_HOUR:
            raise VerificationError(429, "Too many wrong codes. Try again later.")
        right = hmac.compare_digest(
            challenge.code_hash, _mac(settings, "code", str(challenge.id), code)
        )
        if not right or challenge.customer_ref is None:
            challenge.attempts += 1
            problem = invalid
        else:
            customer = await db.scalar(
                select(Customer).where(
                    Customer.tenant_id == tenant_id,
                    Customer.external_ref == challenge.customer_ref,
                )
            )
            if customer is None:
                customer = Customer(
                    id=uuid4(), tenant_id=tenant_id, external_ref=challenge.customer_ref,
                    email=challenge.customer_email or "", name=challenge.customer_name or "",
                    verified_at=utcnow(),
                )  # fmt: skip
                db.add(customer)
                await db.flush()
            if session.customer_id not in (None, customer.id):
                raise VerificationError(
                    409, "This chat is already linked to another customer. Start a new chat."
                )
            challenge.consumed_at = utcnow()
            session.customer_id, session.verified = customer.id, True
            session.verified_until = utcnow() + timedelta(
                seconds=settings.verification_session_ttl_seconds
            )
            name = customer.name
            mine = await db.scalars(
                select(Conversation).where(
                    Conversation.session_id == session_id, Conversation.customer_id.is_(None)
                )
            )
            for conversation in mine:
                conversation.customer_id = customer.id
            db.add(
                AuditLog(
                    tenant_id=tenant_id,
                    actor_type="customer",
                    actor_id=str(customer.id),
                    action="customer.verified",
                    target=str(session_id),
                    detail={"method": "sandbox_one_time_code"},
                )  # fmt: skip
            )
    if problem:
        raise problem
    return name
