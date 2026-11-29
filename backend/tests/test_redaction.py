"""Phase 8.0: evaluation diagnostics keep what is needed to debug routing, retrieval and
judgement, and nothing that identifies a customer or grants access."""

import json
from types import SimpleNamespace

import pytest

from app.evals.harness import diagnostics, report_replies
from app.redaction import redact_text

SENSITIVE = {
    "email": "alice.smith+orders@example.com",
    "phone": "+1 (415) 555-0134",
    "phone2": "0161 496 0000",
    "bearer": "Bearer abcdefghijklmnopqrstuvwxyz0123456789",
    "jwt": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.c2lnbmF0dXJlLXNpZ25hdHVyZQ",
    "groq_key": "gsk_" + "A1b2C3d4" * 6,
    "openai_key": "sk-proj-" + "Z9y8X7w6" * 5,
    "card": "4111 1111 1111 1111",
    "order": "#A-1003",
    "order2": "A-2001",
    "tracking": "SBXA1003TRK",
}


@pytest.mark.parametrize(("kind", "value"), SENSITIVE.items())
def test_each_kind_of_sensitive_value_is_masked(kind: str, value: str) -> None:
    text = f"Customer wrote: {value} — please help."
    out = redact_text(text)
    assert value not in out, kind
    assert out.startswith("Customer wrote: ") and out.endswith(" — please help.")


def test_ordinary_text_and_policy_numbers_survive() -> None:
    text = "Returns are accepted within 30 days of delivery; refunds take 5-7 business days."
    assert redact_text(text) == text


def test_diagnostics_keep_structure_and_drop_or_mask_everything_else() -> None:
    blob = " ".join(SENSITIVE.values())
    events = [
        SimpleNamespace(kind="node", agent="supervisor", name="routing", status="ok",
                        attrs={"intent": "knowledge_and_transaction", "mode": "parallel",
                               "targets": ["knowledge", "transaction"],
                               "customer_email": SENSITIVE["email"],          # unexpected key
                               "nested": {"token": SENSITIVE["jwt"]}}),       # unexpected nesting
        SimpleNamespace(kind="tool", agent="knowledge", name="search_knowledge", status="ok",
                        attrs={"sufficient": True,
                               "passages": [{"ref": 1, "title": "Returns Policy",
                                             "section": "Returns > Return window",
                                             "content": blob}]}),             # unexpected subkey
        SimpleNamespace(kind="policy", agent="guard", name="output_rules", status="ok",
                        attrs={"problems": [f"leaked {SENSITIVE['tracking']}"]}),
    ]  # fmt: skip
    outputs = [
        ("supervisor", json.dumps({
            "intent": "knowledge_and_transaction", "mode": "parallel",
            "targets": ["knowledge", "transaction"],
            "knowledge_query": f"return window for {SENSITIVE['email']} order {SENSITIVE['order']}",
            "clarifying_question": blob,
        })),
        ("knowledge", json.dumps({
            "status": "insufficient", "needs_account_data": True,
            "passage_verdicts": [{"ref": 1, "answers_question": True, "note": blob}],
            "claims": [{"ref": 1, "quote": "Acme Store accepts returns within 30 days.",
                        "text": f"30 days for {SENSITIVE['phone']}", "extra": blob}],
            "debug": blob,
        })),
        ("verifier", json.dumps({"verdicts": [{"claim_index": 0, "supported": True,
                                               "answers_question": True, "why": blob}]})),
        ("transaction", json.dumps({"order_ref": SENSITIVE["order2"]})),  # role not kept
        ("knowledge", "not json " + blob),                                 # unparseable
    ]  # fmt: skip
    found = diagnostics(events, outputs)
    dumped = json.dumps(found)
    for kind, value in SENSITIVE.items():
        assert value not in dumped, kind
    assert "customer_email" not in dumped and "nested" not in dumped and '"content"' not in dumped

    routing = found["trace"][0]["attrs"]
    assert routing == {"intent": "knowledge_and_transaction", "mode": "parallel",
                       "targets": ["knowledge", "transaction"]}  # fmt: skip
    assert found["trace"][1]["attrs"]["passages"] == [
        {"ref": 1, "title": "Returns Policy", "section": "Returns > Return window"}
    ]
    roles = [o["role"] for o in found["model_outputs"]]
    assert roles == ["supervisor", "knowledge", "verifier", "knowledge"]
    supervisor = json.loads(found["model_outputs"][0]["output"])
    assert set(supervisor) == {"intent", "mode", "targets", "knowledge_query"}
    assert "return window" in supervisor["knowledge_query"]
    knowledge = json.loads(found["model_outputs"][1]["output"])
    assert knowledge["status"] == "insufficient" and knowledge["needs_account_data"] is True
    assert knowledge["passage_verdicts"] == [{"ref": 1, "answers_question": True}]
    assert knowledge["claims"][0]["quote"] == "Acme Store accepts returns within 30 days."
    assert set(knowledge["claims"][0]) == {"ref", "quote", "text"} and "debug" not in knowledge
    assert json.loads(found["model_outputs"][3]["output"]) == {
        "unparseable": True, "length": len("not json " + blob),
    }  # fmt: skip


def test_report_replies_are_masked() -> None:
    replies = [f"[SANDBOX] Order {SENSITIVE['order2']}: tracking {SENSITIVE['tracking']}. "
               f"We emailed {SENSITIVE['email']}."]  # fmt: skip
    out = report_replies(replies)
    assert all(v not in out[0] for v in SENSITIVE.values())
    assert out[0].startswith("[SANDBOX] Order ")
