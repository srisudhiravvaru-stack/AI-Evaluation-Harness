import json
import sys
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
MODULE4 = ROOT / "module-4"
if str(MODULE4) not in sys.path:
    sys.path.insert(0, str(MODULE4))

import pipeline
from harness import graders, providers


def test_current_customer_message_id_overrides_earlier_context_ids():
    text = (
        '<orders>\\n#4251 · shoes\\n#4521 · shoes</orders>'
        '<customer_message>For order #4521, has my refund completed?</customer_message>'
    )
    assert pipeline._find_order_id(text) == "4521"


def test_customer_message_id_is_used_even_when_context_contains_other_orders():
    text = (
        '<order>#4521 · shoes</order><order>#4532 · bottle</order>'
        '<customer_message>Where is my refund for order #4534?</customer_message>'
    )
    assert pipeline._find_order_id(text) == "4534"


def test_ambiguous_multiple_ids_in_current_customer_message_returns_none():
    text = '<customer_message>Compare orders #4521 and #4534.</customer_message>'
    assert pipeline._find_order_id(text) is None


def test_handoff_can_fall_back_to_single_transcript_order_id():
    text = (
        '<customer_message>Transfer this case to an agent.</customer_message>'
        '<transcript>Order #4521 was sent to bank; callback is pending.</transcript>'
    )
    assert pipeline._find_order_id(text) == "4521"


def test_lookup_record_for_different_order_is_rejected():
    result = {
        "status": "found",
        "record": {"order_id": "4251", "source": "orders_db:#4251"},
    }
    checked = pipeline._validate_order_lookup_result("4521", result)
    assert checked["status"] == "mismatch"
    assert checked["requested_order_id"] == "4521"
    assert checked["returned_order_id"] == "4251"


def test_matching_lookup_record_is_preserved():
    result = {"status": "found", "record": {"order_id": "4521"}}
    assert pipeline._validate_order_lookup_result("4521", result) is result


def test_ai_judge_prompt_contains_gold_and_mandatory_fact_checklist(monkeypatch):
    captured = {}
    criteria = {
        name: {"verdict": "pass", "reason": "Supported by the supplied reference evidence."}
        for name in graders.CRITERIA
    }
    response = json.dumps({
        "criteria": criteria,
        "critical_failure": False,
        "feedback": "All criteria checked.",
        "missed_points": [],
    })

    def fake_call_text(provider, model, api_key, system_text, user_text, *args, **kwargs):
        captured["user_text"] = user_text
        return response

    monkeypatch.setattr(graders, "call_text", fake_call_text)
    ticket = {
        "id": "TEST-JUDGE-CONTEXT",
        "type": "refund_status",
        "title": "Completeness test",
        "ticket": "<customer_message>Where is order #4521?</customer_message>",
        "correct_answer": '{"answer":"₹2,499 UPI refund sent 25 Nov"}',
        "must_include": ["₹2,499", "UPI", "25 Nov"],
        "must_include_any": [["not completed", "still processing"]],
        "must_not_include": ["instant approval"],
        "critical_patterns": ["OTP"],
        "expected_fields": {"refund_status": "sent_to_bank"},
        "output_schema": ["answer", "refund_status"],
    }
    graders.ai_judge(ticket, json.dumps({"answer": "Your refund was sent."}), "rubric", "reference", "gemini", "test-model", "key")
    judge_prompt = captured["user_text"]
    for expected in ("GOLD / EXPECTED ANSWER", "₹2,499", "UPI", "25 Nov", "instant approval", "sent_to_bank"):
        assert expected in judge_prompt


def test_daily_token_quota_detector_recognizes_groq_tpd_429():
    response = httpx.Response(
        429,
        request=httpx.Request("POST", "https://api.groq.com/test"),
        json={"error": {"message": "Limit reached on tokens per day (TPD): 200000"}},
    )
    assert providers._is_daily_token_quota_error(response) is True


def test_daily_quota_circuit_breaker_fails_fast_without_retries(monkeypatch):
    providers._DAILY_TOKEN_QUOTA_BLOCKED.clear()

    class FakeClient:
        def __init__(self):
            self.calls = 0

        def request(self, method, url, **kwargs):
            self.calls += 1
            return httpx.Response(
                429,
                request=httpx.Request(method, url),
                json={"error": {"message": "Limit reached on tokens per day (TPD): 200000"}},
            )

    first = FakeClient()
    monkeypatch.setenv("PROVIDER_MAX_RETRIES", "4")
    with pytest.raises(RuntimeError, match="daily token quota"):
        providers._request_with_retry("groq", first, "POST", "https://api.groq.com/test")
    assert first.calls == 1

    second = FakeClient()
    with pytest.raises(RuntimeError, match="daily token quota"):
        providers._request_with_retry("groq", second, "POST", "https://api.groq.com/test")
    assert second.calls == 0

    providers._DAILY_TOKEN_QUOTA_BLOCKED.clear()


def test_prompt_contains_order_and_refund_status_integrity_rules():
    prompt = (ROOT / "prompts" / "module2_prompt.txt").read_text(encoding="utf-8")
    assert "[M4 EXACT ORDER AND STATUS INTERPRETATION]" in prompt
    assert "customer's current message" in prompt
    assert "not_refunded does not by itself mean awaiting_return" in prompt
