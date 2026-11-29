"""Single-agent baseline for later evaluation: one model call with every tool's result.

It shares the safety code (mandatory rules, tool executor, deterministic grounding, output
guard, publish checks) so a comparison measures orchestration, not missing safeguards. It
has no separate entailment verifier and no specialist prompts.
"""

from typing import Any

from app.modules.agents.contracts import SingleAgentOutput
from app.modules.agents.deps import TurnDeps
from app.modules.agents.specialists import (
    EXPECTED,
    claim_dicts,
    execute_operation,
    failure_reason,
    gaps,
    ground_claims,
    grounded_order_ref,
    passages_for_prompt,
    usable,
)
from app.modules.agents.state import TurnState
from app.modules.agents.structured import call_structured
from app.modules.agents.tools import run_tool


async def single_agent(deps: TurnDeps, state: TurnState) -> dict[str, Any]:
    message = state["message"]
    try:
        search = await run_tool(deps, "single", "search_knowledge", {"query": message[:1000]})
        if search.status != "ok" or search.data is None:
            return {"escalation_reasons": ["tool_failure"]}
        evidence = search.data["evidence"]
        output = await call_structured(
            deps,
            "single",
            SingleAgentOutput,
            {"message": message, "history": state.get("history", []),
             "passages": passages_for_prompt(evidence)},
            documents=search.data["prompt_block"],
        )  # fmt: skip
        routing = {"intent": output.intent, "clarifying_question": output.clarifying_question}
        if output.intent == "human_handoff":
            return {"routing": routing, "escalation_reasons": ["supervisor_handoff"]}
        results: dict[str, Any] = {}
        if output.intent in ("knowledge", "knowledge_and_transaction"):
            # Same deterministic checks as the multi-agent path. The baseline's one-call
            # design has no verifier and no second attempt.
            claims = await ground_claims(deps, "single", output.claims, evidence, message)
            missing: list[str] = []
            if output.intent == "knowledge":
                claims, missing = usable(message, claims, gaps(message, claims, evidence))
            results["knowledge"] = {
                "status": "answered" if claims else "insufficient",
                "claims": claim_dicts(claims),
                "evidence": evidence,
                **({"unanswered": missing} if claims and missing else {}),
            }
        if output.intent in ("transaction", "knowledge_and_transaction"):
            ref = grounded_order_ref(output.order_ref, message)
            result = await execute_operation(
                deps, "single", output.operation or "unsupported", ref, message
            )
            escalate = result.pop("escalate", None)
            results["transaction"] = result
            if escalate:
                return {"routing": routing, "results": results, "escalation_reasons": [escalate]}
        return {"routing": routing, "results": results}
    except EXPECTED as exc:
        return {"escalation_reasons": [failure_reason(exc)]}
