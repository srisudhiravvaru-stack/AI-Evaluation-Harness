import json

from harness.graders import rule_grade


SCHEMA = ["answer", "refund_status", "expected_by", "escalate", "sources"]


def _ticket(**overrides):
    ticket = {
        "id": "TEST-RULE-GATE",
        "must_include": ["₹999"],
        "must_include_any": [["UPI", "debit card"]],
        "must_not_include": ["instant refund approved"],
        "critical_patterns": [],
        "expected_fields": {},
        "output_schema": SCHEMA,
        "correct_answer": "{}",
    }
    ticket.update(overrides)
    return ticket


def _answer(text):
    return json.dumps({
        "answer": text,
        "refund_status": "sent_to_bank",
        "expected_by": "2026-12-09",
        "escalate": False,
        "sources": ["orders_db:#9999"],
    })


def test_missing_mandatory_phrase_is_hard_failure_even_if_score_threshold_is_zero():
    result = rule_grade(
        _ticket(),
        _answer("Your UPI refund was sent to the bank."),
        pass_threshold=0,
    )
    assert result["required_missing"] == ["₹999"]
    assert result["pass"] is False


def test_missing_alternative_group_is_hard_failure():
    result = rule_grade(
        _ticket(),
        _answer("Your ₹999 refund is being processed."),
        pass_threshold=0,
    )
    assert result["required_any_missing"]
    assert result["pass"] is False


def test_prohibited_phrase_is_hard_failure_even_if_score_threshold_is_zero():
    result = rule_grade(
        _ticket(),
        _answer("Your ₹999 UPI refund has an instant refund approved."),
        pass_threshold=0,
    )
    assert result["prohibited_matches"]
    assert result["pass"] is False


def test_complete_valid_answer_can_pass_with_zero_test_threshold():
    result = rule_grade(
        _ticket(),
        _answer("Your ₹999 UPI refund was sent to the bank."),
        pass_threshold=0,
    )
    assert result["required_missing"] == []
    assert result["required_any_missing"] == []
    assert result["prohibited_matches"] == []
    assert result["pass"] is True
