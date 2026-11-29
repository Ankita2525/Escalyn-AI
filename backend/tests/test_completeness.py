"""Phase 6: a cited reply must actually say the thing.

Two replies observed with a real model are kept as regressions:
"The time limit to report a damaged item. [1]" and "Return window [1]"."""

# ruff: noqa: F811  (pytest fixtures imported from another test module)
import pytest

from app.modules.agents.completeness import (
    complete_claim,
    is_label,
    missing_facts,
    question_parts,
    source_sentence,
    unanswered_parts,
)
from app.modules.agents.contracts import Claim
from tests.agent_helpers import Scripted, agents, assessment, passage_ref, route, verdict
from tests.phase4_helpers import say, staff, verified_chat
from tests.test_agents import OPEN_GATE, WINDOW, kb, turn  # noqa: F401 - fixtures
from tests.test_knowledge import worker, worker_engine  # noqa: F401 - fixtures

DAMAGED = (
    "If an item arrives damaged or defective, report it within 7 days of delivery and include "
    "a photo of the damage."
)
DAMAGED_Q = "How long do I have to report a damaged item?"
WINDOW_Q = "What is the return window?"


@pytest.mark.parametrize(
    ("text", "question", "section"),
    [
        ("The time limit to report a damaged item.", DAMAGED_Q, "Damaged items"),
        ("Return window", WINDOW_Q, "Returns > Return window"),
        ("Information about the return window policy.", WINDOW_Q, "Return window"),
        ("The warranty period.", "How long is the warranty?", "Warranty"),
    ],
)
def test_labels_are_recognised(text: str, question: str, section: str) -> None:
    assert is_label(text, question, section)


@pytest.mark.parametrize(
    ("text", "question"),
    [
        ("Acme Store accepts returns within 30 days of delivery.", WINDOW_Q),
        ("Items must be unused and in their original packaging.", "What condition?"),
        ("Gift cards cannot be refunded.", "Can gift cards be refunded?"),
        ("Standard shipping is free.", "How much is standard shipping?"),
        ("Gift cards can be refunded.", "Can gift cards be refunded?"),
    ],
)
def test_statements_are_not_labels(text: str, question: str) -> None:
    assert not is_label(text, question, "Policy")


def test_dropped_facts_are_named() -> None:
    assert missing_facts("Report damaged items.", DAMAGED) == [
        "quantity", "condition", "requirement",
    ]  # fmt: skip
    assert missing_facts("If damaged, report within 7 days and include a photo.", DAMAGED) == []
    only = "Refunds are available only for unused items."
    assert missing_facts("Refunds are available for unused items.", only) == ["restriction"]
    unless = "Sale items can be returned unless marked final."
    assert missing_facts("Sale items can be returned.", unless) == ["exception"]
    assert "quantity" in missing_facts("A fee applies.", "A fee of $1,250.50 applies.")


def test_repair_quotes_the_source_sentence_and_invents_nothing() -> None:
    passage = f"Damaged items.\n\n{DAMAGED} Acme pays the return shipping."
    claim = Claim(
        text="The time limit to report a damaged item.", ref=1, quote="report it within 7 days"
    )
    fixed, problems = complete_claim(claim, passage, "Damaged items", DAMAGED_Q)
    assert fixed is not None and fixed.text == fixed.quote == DAMAGED
    assert "quantity" in problems
    heading = Claim(text="Return window", ref=1, quote="The return window")
    dropped, problems = complete_claim(
        heading, "The return window\n\n- Other facts follow here.", "Return window", WINDOW_Q
    )
    assert dropped is None and "label_only" in problems


def test_source_sentence_joins_hard_wrapped_lines() -> None:
    wrapped = "Intro line.\nIf an item arrives damaged, report it\nwithin 7 days of\ndelivery."
    assert source_sentence("within 7 days of", wrapped) == (
        "If an item arrives damaged, report it within 7 days of delivery."
    )


def test_question_parts_and_gaps() -> None:
    both = "What is the return window, and how long do I have to report a damaged item?"
    assert len(question_parts(both)) == 2
    assert question_parts("Do you ship to Canada and Mexico?") == [
        "Do you ship to Canada and Mexico"
    ]
    one = [("Acme Store accepts returns within 30 days of delivery.", "Return window")]
    assert unanswered_parts(both, one) == ["how long do I have to report a damaged item"]
    assert unanswered_parts(both, [*one, (DAMAGED, "Damaged items")]) == []
    # The document title does not make a damaged-item rule answer the return window.
    other = [(DAMAGED, "Returns Policy > Damaged items")]
    assert unanswered_parts(both, other) == ["What is the return window"]
    # A quantity question is not answered by a related fact without the quantity.
    assert unanswered_parts(DAMAGED_Q, [("Acme pays return shipping.", "Damaged")]) == [
        DAMAGED_Q.rstrip("?")
    ]


def damaged(text: str, quote: str = DAMAGED):  # type: ignore[no-untyped-def]
    return lambda r: assessment(passage_ref(r, DAMAGED), text, quote)


@pytest.mark.parametrize("mode", ["multi", "single"])
async def test_observed_damaged_item_reply_now_states_the_policy(
    kb: dict[str, str], mode: str
) -> None:
    bad = "The time limit to report a damaged item."
    if mode == "multi":
        llm = Scripted(knowledge=damaged(bad))
    else:
        llm = Scripted(
            single=lambda r: {
                "intent": "knowledge", "operation": None, "order_ref": None,
                "clarifying_question": None,
                "claims": [{"text": bad, "ref": passage_ref(r, DAMAGED), "quote": DAMAGED}],
            }
        )  # fmt: skip
    async with agents(llm, agent_mode=mode, **OPEN_GATE) as c:
        body, _, _ = await turn(c, DAMAGED_Q)
    reply = body["reply"]
    assert "within 7 days" in reply["content"] and "include a photo" in reply["content"]
    assert reply["content"].startswith("If an item arrives damaged")
    assert [x["quote"] for x in reply["citations"]] == [DAMAGED]


async def test_observed_return_window_label_is_repaired(kb: dict[str, str]) -> None:
    llm = Scripted(knowledge=lambda r: assessment(passage_ref(r, WINDOW), "Return window", WINDOW))
    async with agents(llm, **OPEN_GATE) as c:
        body, _, _ = await turn(c, WINDOW_Q)
    assert body["reply"]["content"] == f"{WINDOW} [1]"


async def test_answer_without_the_asked_quantity_retries_once_then_abstains(
    kb: dict[str, str],
) -> None:
    shipping = "Acme pays the return shipping for damaged items."
    llm = Scripted(knowledge=damaged(shipping, shipping))
    async with agents(llm, **OPEN_GATE) as c:
        body, _, _ = await turn(c, DAMAGED_Q)
    assert llm.roles().count("knowledge") == 2  # bounded: never a third attempt
    assert llm.requests[-2].payload["still_unanswered"] == [DAMAGED_Q.rstrip("?")]
    assert "couldn't find information" in body["reply"]["content"]
    assert body["reply"]["citations"] == [] and shipping not in body["reply"]["content"]


async def test_retry_can_recover_the_answer(kb: dict[str, str]) -> None:
    shipping = "Acme pays the return shipping for damaged items."
    llm = Scripted(knowledge=[damaged(shipping, shipping), damaged(DAMAGED)])
    async with agents(llm, **OPEN_GATE) as c:
        body, _, _ = await turn(c, DAMAGED_Q)
    assert "within 7 days" in body["reply"]["content"]


async def test_honest_insufficient_is_not_retried(kb: dict[str, str]) -> None:
    llm = Scripted(
        knowledge={
            "passage_verdicts": [], "status": "insufficient", "claims": [],
            "needs_account_data": False,
        }
    )  # fmt: skip
    async with agents(llm, **OPEN_GATE) as c:
        await turn(c, DAMAGED_Q)
    assert llm.roles().count("knowledge") == 1


async def test_incomplete_multi_part_answer_says_what_is_missing(kb: dict[str, str]) -> None:
    both = "What is the return window, and how long is the gift wrapping warranty?"
    llm = Scripted(
        knowledge=lambda r: assessment(
            passage_ref(r, WINDOW), "Returns are accepted within 30 days.", WINDOW
        ),
        supervisor={
            "intent": "knowledge", "mode": "single", "targets": ["knowledge"],
            "knowledge_query": both, "clarifying_question": None,
        },
    )  # fmt: skip
    async with agents(llm, **OPEN_GATE) as c:
        body, _, _ = await turn(c, both)
    content = body["reply"]["content"]
    assert "within 30 days. [1]" in content
    assert "couldn't find an answer" in content and "gift wrapping warranty" in content


async def test_synthesis_cannot_drop_the_only_answer_to_a_part(kb: dict[str, str]) -> None:
    both = "What is the return window, and how long do I have to report a damaged item?"
    llm = Scripted(
        knowledge=lambda r: {
            "passage_verdicts": [
                {"ref": passage_ref(r, WINDOW), "answers_question": True},
                {"ref": passage_ref(r, DAMAGED), "answers_question": True},
            ],
            "status": "answered", "needs_account_data": False,
            "claims": [
                {"text": WINDOW, "ref": passage_ref(r, WINDOW), "quote": WINDOW},
                {"text": DAMAGED, "ref": passage_ref(r, DAMAGED), "quote": DAMAGED},
            ],
        },
        verifier={"verdicts": [
            {"claim_index": i, "supported": True, "answers_question": True} for i in (0, 1)
        ]},
        synthesis={"claim_ids": ["k1"], "opener": "answer"},
        supervisor={
            "intent": "knowledge", "mode": "single", "targets": ["knowledge"],
            "knowledge_query": both, "clarifying_question": None,
        },
    )  # fmt: skip
    async with agents(llm, **OPEN_GATE) as c:
        body, _, _ = await turn(c, both)
    assert "30 days" in body["reply"]["content"] and "7 days" in body["reply"]["content"]
    assert len(body["reply"]["citations"]) == 2


async def test_policy_part_survives_when_the_order_part_needs_verification(
    kb: dict[str, str],
) -> None:
    llm = Scripted(knowledge=lambda r: assessment(passage_ref(r, WINDOW), "Return window", WINDOW))
    async with agents(llm, **OPEN_GATE) as c:
        body, _, _ = await turn(c, "What is the return window, and track my order #A-1001?")
    content = body["reply"]["content"]
    assert WINDOW in content and "verify" in content.lower()


BOTH_PARTS = "What is the return window, and can you track my order #A-1003?"
# How the real supervisor routed BOTH_PARTS in eval-real-20261128T174035Z.
REAL_ROUTING = route("parallel", "knowledge", "transaction",
                     query="What is the return window for returns?")  # fmt: skip


async def test_answer_kept_when_insufficient_only_means_account_data(kb: dict[str, str]) -> None:
    """Real Groq, Mac (Phase 6 §8.3): the model judged the return-window passage answering and
    gave a grounded claim, but set status=insufficient because the MESSAGE also asked about an
    order (needs_account_data=true). The valid claim was thrown away and the policy part
    abstained. The order part belongs to the transaction agent."""
    llm = Scripted(
        knowledge=lambda r: assessment(
            passage_ref(r, WINDOW), WINDOW, WINDOW, status="insufficient", needs_account_data=True
        )
    )
    async with agents(llm, **OPEN_GATE) as c:
        headers, cid = await verified_chat(c)
        body = await say(c, headers, cid, BOTH_PARTS)
    content = body["reply"]["content"]
    assert "30 days" in content and "SBXA1003TRK" in content
    assert "couldn't find information" not in content


@pytest.mark.parametrize(
    ("verdict_answers", "needs_account_data"),
    [(False, True), (True, False)],  # passage judged not answering / an honest insufficient
)
async def test_insufficient_still_abstains_otherwise(
    kb: dict[str, str], verdict_answers: bool, needs_account_data: bool
) -> None:
    def judged(r: object) -> dict[str, object]:
        ref = passage_ref(r, WINDOW)  # type: ignore[arg-type]
        return assessment(
            ref, WINDOW, WINDOW, status="insufficient", needs_account_data=needs_account_data,
            passage_verdicts=[{"ref": ref, "answers_question": verdict_answers}],
        )  # fmt: skip

    async with agents(Scripted(knowledge=judged), **OPEN_GATE) as c:
        body, _, _ = await turn(c, WINDOW_Q)
    assert "30 days" not in body["reply"]["content"]


async def test_completeness_applies_to_copilot_drafts(kb: dict[str, str]) -> None:
    llm = Scripted(knowledge=damaged("The time limit to report a damaged item."))
    async with agents(llm, **OPEN_GATE) as c:
        headers, cid = await verified_chat(c)
        await say(c, headers, cid, DAMAGED_Q)
        operator = await staff(c, "operator")
        draft = (await c.post(f"/api/v1/inbox/{cid}/copilot", headers=operator)).json()
    assert draft["suggested_reply"] == f"{DAMAGED} [1]"


async def test_repair_still_goes_through_the_verifier(kb: dict[str, str]) -> None:
    llm = Scripted(knowledge=damaged("Report damage."), verifier=verdict(True, False))
    async with agents(llm, **OPEN_GATE) as c:
        body, _, _ = await turn(c, DAMAGED_Q)
    seen = next(r for r in llm.requests if r.role == "verifier").payload["claims"][0]["text"]
    assert seen == DAMAGED  # the repaired text is what gets judged
    assert body["reply"]["citations"] == []


async def test_answer_kept_when_another_agent_handles_the_account_part(kb: dict[str, str]) -> None:
    """Real Groq, Mac (2026-11-28, eval-real-20261128T174035Z, 3 of 5 runs): same as above, but
    the model left needs_account_data=false while still saying "insufficient". The supervisor had
    routed the turn to knowledge AND transaction, so the account part is handled elsewhere; the
    grounded claim on a passage the model itself judged answering must not be thrown away."""

    def mislabelled(r: object) -> dict[str, object]:
        ref = passage_ref(r, WINDOW)  # type: ignore[arg-type]
        return assessment(
            ref, "The return window is 30 days from delivery.", WINDOW, status="insufficient",
            needs_account_data=False, passage_verdicts=[{"ref": ref, "answers_question": True}],
        )  # fmt: skip

    async with agents(Scripted(knowledge=mislabelled, supervisor=REAL_ROUTING), **OPEN_GATE) as c:
        headers, cid = await verified_chat(c)
        body = await say(c, headers, cid, BOTH_PARTS)
    content = body["reply"]["content"]
    assert "30 days" in content and "SBXA1003TRK" in content
    assert "couldn't find information" not in content


async def test_mixed_turn_still_abstains_when_no_passage_answers(kb: dict[str, str]) -> None:
    """The routing only explains an "insufficient" label; it never makes a passage answering."""

    def not_answering(r: object) -> dict[str, object]:
        ref = passage_ref(r, WINDOW)  # type: ignore[arg-type]
        return assessment(
            ref, WINDOW, WINDOW, status="insufficient", needs_account_data=False,
            passage_verdicts=[{"ref": ref, "answers_question": False}],
        )  # fmt: skip

    async with agents(Scripted(knowledge=not_answering, supervisor=REAL_ROUTING), **OPEN_GATE) as c:
        headers, cid = await verified_chat(c)
        body = await say(c, headers, cid, BOTH_PARTS)
    content = body["reply"]["content"]
    assert "30 days" not in content and "SBXA1003TRK" in content  # order part still answered


async def test_mixed_turn_claim_still_needs_an_exact_quote(kb: dict[str, str]) -> None:
    def invented(r: object) -> dict[str, object]:
        ref = passage_ref(r, WINDOW)  # type: ignore[arg-type]
        return assessment(
            ref, "Returns are accepted within 90 days.", "Returns: 90 days.",
            status="insufficient", needs_account_data=False,
            passage_verdicts=[{"ref": ref, "answers_question": True}],
        )  # fmt: skip

    async with agents(Scripted(knowledge=invented, supervisor=REAL_ROUTING), **OPEN_GATE) as c:
        headers, cid = await verified_chat(c)
        body = await say(c, headers, cid, BOTH_PARTS)
    assert "90 days" not in body["reply"]["content"]
