"""Structured outputs. Every model response is validated against one of these; anything else
is treated as malformed. Models choose from enums wherever the choice has consequences."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


AgentName = Literal["knowledge", "transaction"]
Intent = Literal[
    "knowledge", "transaction", "knowledge_and_transaction",
    "human_handoff", "smalltalk", "clarify", "out_of_scope",
]  # fmt: skip
Mode = Literal["single", "sequential", "parallel", "direct", "escalate"]


class RoutingDecision(Contract):
    intent: Intent
    mode: Mode
    targets: list[AgentName] = Field(max_length=2)  # in execution order when sequential
    knowledge_query: str | None = Field(max_length=500)
    clarifying_question: str | None = Field(max_length=200)

    @model_validator(mode="after")
    def _consistent(self) -> "RoutingDecision":
        expected = {"single": 1, "sequential": 2, "parallel": 2, "direct": 0, "escalate": 0}
        if len(self.targets) != expected[self.mode] or len(set(self.targets)) != len(self.targets):
            raise ValueError(f"mode {self.mode} needs {expected[self.mode]} distinct targets")
        direct = {"smalltalk", "clarify", "out_of_scope"}
        if (self.mode == "direct") != (self.intent in direct):
            raise ValueError("direct mode is only for smalltalk, clarify and out_of_scope")
        if (self.mode == "escalate") != (self.intent == "human_handoff"):
            raise ValueError("escalate mode is only for human_handoff")
        return self


class PassageVerdict(Contract):
    ref: int
    answers_question: bool


class Claim(Contract):
    text: str = Field(min_length=1, max_length=400)
    ref: int
    quote: str = Field(min_length=1, max_length=500)  # copied verbatim from passage `ref`


class KnowledgeAssessment(Contract):
    passage_verdicts: list[PassageVerdict] = Field(max_length=20)
    status: Literal["answered", "insufficient"]
    claims: list[Claim] = Field(max_length=4)
    needs_account_data: bool


class ClaimVerdict(Contract):
    claim_index: int
    supported: bool  # the cited quote entails the claim
    answers_question: bool  # the claim answers what the customer asked


class GroundingVerdict(Contract):
    verdicts: list[ClaimVerdict] = Field(max_length=8)


ReadOperation = Literal["lookup_customer", "get_order", "track_order", "check_refund_eligibility"]
MutatingOperation = Literal["request_refund", "cancel_order", "create_support_ticket"]
Operation = Literal[
    "lookup_customer", "get_order", "track_order", "check_refund_eligibility",
    "request_refund", "cancel_order", "create_support_ticket", "unsupported",
]  # fmt: skip


class TransactionPlan(Contract):
    operation: Operation
    order_ref: str | None = Field(max_length=40)
    needs_policy: bool


Category = Literal["billing", "order", "product", "account", "complaint", "safety", "other"]
Priority = Literal["low", "normal", "high", "urgent"]


class HandoffDraft(Contract):
    customer_issue: str = Field(min_length=1, max_length=600)
    category: Category
    priority: Priority
    open_questions: list[str] = Field(max_length=5)
    suggested_next_step: str = Field(min_length=1, max_length=400)


class HandoffSummary(Contract):
    """Model-written fields come from HandoffDraft; the rest is set by code, never the model."""

    reasons: list[str]
    category: Category
    priority: Priority
    customer_issue: str
    evidence_refs: list[str]
    completed_actions: list[str]  # only verified successes, taken from the action records
    action_history: list[str] = []  # every action and its state, written by code
    unavailable_operations: list[str]
    open_questions: list[str]
    suggested_next_step: str
    drafted_by: Literal["model", "fallback_rules"]


class SynthesisPlan(Contract):
    """The supervisor selects and orders verified claims. It cannot write new facts."""

    claim_ids: list[str] = Field(min_length=1, max_length=4)
    opener: Literal["none", "answer", "partial"]


class SingleAgentOutput(Contract):
    intent: Intent
    claims: list[Claim] = Field(max_length=4)
    operation: Operation | None
    order_ref: str | None = Field(max_length=40)
    clarifying_question: str | None = Field(max_length=200)
