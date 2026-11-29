"""A last check before a person's reply reaches a customer: does it copy internal text?

Staff may READ internal documents; that does not make them safe to send. This catches
verbatim copying only (a run of words found in an internal passage and in no public one).
Paraphrases pass. It is a seat belt, not data-loss prevention.
"""

import re
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

RUN = 8  # consecutive words
MAX_CHUNKS = 5000


def words(value: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", value.lower())


def runs(value: str, size: int = RUN) -> set[str]:
    tokens = words(value)
    return {" ".join(tokens[i : i + size]) for i in range(len(tokens) - size + 1)}


async def copied_internal_titles(db: AsyncSession, tenant_id: UUID, reply: str) -> list[str]:
    """Call in a staff context (public context cannot see internal chunks)."""
    candidates = runs(reply)
    if not candidates:
        return []
    rows = (
        await db.execute(
            text(
                "SELECT d.title, c.content, c.visibility FROM chunks c JOIN documents d "
                "ON d.tenant_id = c.tenant_id AND d.id = c.document_id "
                "WHERE c.tenant_id = :tenant AND d.deleted_at IS NULL "
                "AND d.current_version_id = c.version_id "
                "ORDER BY c.visibility, c.id LIMIT :limit"
            ),
            {"tenant": tenant_id, "limit": MAX_CHUNKS},
        )
    ).all()
    public: set[str] = set()
    internal: list[tuple[str, set[str]]] = []
    for title, content, visibility in rows:
        found = {r for r in candidates if f" {r} " in f" {' '.join(words(content))} "}
        if visibility == "public":
            public |= found
        elif found:
            internal.append((title, found))
    return sorted({title for title, found in internal if found - public})
