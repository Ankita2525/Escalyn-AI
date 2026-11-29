"""One safe way to call a model: budgeted, time-limited, retried, validated, traced."""

import asyncio
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ValidationError

from app.modules.agents.budget import BudgetExceeded
from app.modules.agents.deps import TurnDeps
from app.modules.agents.llm.base import (
    LLMRequest,
    MalformedOutput,
    ProviderUnavailable,
    RateLimited,
)
from app.modules.agents.prompts import system_prompt, wrap_untrusted


async def call_structured[T: BaseModel](
    deps: TurnDeps,
    role: str,
    schema: type[T],
    payload: dict[str, Any],
    *,
    documents: str = "",
) -> T:
    """Transient errors: up to `llm_max_retries` retries with backoff (honouring
    Retry-After when it fits the deadline). Invalid output: exactly one repair attempt."""
    settings, budget = deps.settings, deps.budget
    # `documents` is the already-wrapped evidence block; keep raw passages out of the JSON.
    visible = {k: v for k, v in payload.items() if not (documents and k == "passages")}
    base_user = wrap_untrusted(visible) + (f"\n\n{documents}" if documents else "")
    model = settings.model_for(role) or getattr(deps.provider, "model", "")
    transient = 0
    repaired = False
    repair_note = ""
    while True:
        budget.llm_call()
        request = LLMRequest(
            role=role,
            model=model,
            system=system_prompt(role),
            user=base_user + repair_note,
            payload=payload,
            schema_name=schema.__name__,
            json_schema=schema.model_json_schema(),
            max_output_tokens=settings.llm_max_output_tokens,
        )
        started = datetime.now(UTC)
        meta: dict[str, Any] = {
            "provider": deps.provider.name,
            "simulated": deps.provider.simulated,
        }
        try:
            timeout = max(0.01, min(settings.llm_timeout_seconds, budget.remaining_seconds()))
            try:
                async with asyncio.timeout(timeout):
                    response = await deps.provider.complete(request)
            except TimeoutError:
                raise ProviderUnavailable("Model call timed out") from None
        except (RateLimited, ProviderUnavailable) as exc:
            await deps.tracer.record(
                "llm", role, schema.__name__, exc.code, started=started, model=model, **meta
            )
            if transient >= settings.llm_max_retries:
                raise
            delay = settings.llm_retry_backoff_seconds * 2**transient
            if isinstance(exc, RateLimited) and exc.retry_after is not None:
                delay = exc.retry_after
            if delay >= budget.remaining_seconds():
                raise  # waiting would blow the deadline: fail now and escalate
            transient += 1
            await deps.tracer.record(
                "retry", role, exc.code, "retrying", attempt=transient, delay_s=round(delay, 2)
            )
            await asyncio.sleep(delay)
            continue
        except Exception as exc:
            code = getattr(exc, "code", type(exc).__name__)
            await deps.tracer.record(
                "llm", role, schema.__name__, code, started=started, model=model, **meta
            )
            if isinstance(exc, MalformedOutput) and not repaired:
                repaired = True
                await deps.tracer.record("retry", role, "repair", "retrying")
                continue
            raise
        budget.add_tokens(response.tokens_in, response.tokens_out)
        try:
            parsed = schema.model_validate_json(response.content)
        except ValidationError as exc:
            await deps.tracer.record(
                "llm", role, schema.__name__, "malformed_output", started=started,
                tokens_in=response.tokens_in, tokens_out=response.tokens_out,
                model=response.model, **meta,
            )  # fmt: skip
            if repaired:
                raise MalformedOutput(f"{schema.__name__} failed validation twice") from None
            repaired = True
            # Field paths and error types only: never feed rejected values back.
            problems = "; ".join(
                f"{'.'.join(map(str, e['loc'])) or 'object'}: {e['type']}" for e in exc.errors()[:5]
            )
            repair_note = (
                f"\n\nYour previous reply did not match the schema ({problems}). "
                "Reply again with JSON that matches it exactly."
            )
            await deps.tracer.record("retry", role, "repair", "retrying")
            continue
        await deps.tracer.record(
            "llm", role, schema.__name__, "ok", started=started,
            tokens_in=response.tokens_in, tokens_out=response.tokens_out,
            model=response.model, **meta,
        )  # fmt: skip
        if budget.remaining_seconds() <= 0:
            raise BudgetExceeded("deadline")
        return parsed
