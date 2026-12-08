from __future__ import annotations

import json

import pytest

from harness import graders
from harness.graders import CRITERIA, _parse_judge_json, _strict_json_object, ai_judge


def _judge_payload(verdict: str = "pass") -> dict:
    return {
        "criteria": {
            name: {"verdict": verdict, "reason": "Supported by the supplied benchmark evidence."}
            for name in CRITERIA
        },
        "critical_failure": False,
        "feedback": "The answer is grounded and follows the output contract.",
        "missed_points": [],
    }


def test_parse_raw_judge_json():
    expected = _judge_payload()
    assert _parse_judge_json(json.dumps(expected)) == expected


@pytest.mark.parametrize("label", ["json", "JSON", ""])
def test_parse_one_complete_markdown_fence(label: str):
    expected = _judge_payload()
    label_part = f"{label}" if label else ""
    raw = f"```{label_part}\n{json.dumps(expected, indent=2)}\n```"
    assert _parse_judge_json(raw) == expected


def test_parse_fenced_json_with_surrounding_whitespace():
    expected = _judge_payload()
    raw = f" \n```json\n{json.dumps(expected)}\n```\n "
    assert _parse_judge_json(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "Here is the result:\n```json\n{}\n```",
        "```json\n{}\n```\nThat is the result.",
        "```json\n{\"incomplete\":\n```",
        "```xml\n{}\n```",
        "{}\n```",
        "```json\n{}",
        "",
        "not JSON",
        "[]",
    ],
)
def test_rejects_prose_malformed_fences_and_non_objects(raw: str):
    assert _parse_judge_json(raw) is None


def test_candidate_parser_remains_strict_about_markdown_fences():
    fenced_candidate = '```json\n{"answer":"ok"}\n```'
    assert _strict_json_object(fenced_candidate) is None


def test_ai_judge_accepts_fenced_json_and_scores_all_five_criteria(monkeypatch):
    expected = _judge_payload("pass")
    raw = f"```json\n{json.dumps(expected, indent=2)}\n```"

    def fake_call_text(*args, **kwargs):
        return raw

    monkeypatch.setattr(graders, "call_text", fake_call_text)

    ticket = {
        "type": "normal",
        "case_kind": "normal",
        "topic": "parser regression",
        "title": "Fenced JSON judge output",
        "ticket": "Synthetic parser regression input.",
        "correct_answer": "{}",
        "expected_fields": {},
    }

    result = ai_judge(
        ticket=ticket,
        answer='{"answer":"grounded"}',
        rubric="Evaluate the answer against the benchmark.",
        reference_policy="Synthetic reference facts.",
        provider="gemini",
        model="gemini-test-model",
        api_key="test-key",
    )

    assert result["score"] == 10.0
    assert result["pass"] is True
    assert result["critical_failure"] is False
    assert result["criteria_passed"] == 5
    assert set(result["criteria"]) == set(CRITERIA)
    assert result["raw"] == raw


def test_ai_judge_still_rejects_prose_wrapped_json(monkeypatch):
    payload = _judge_payload()
    raw = f"Judge result follows:\n```json\n{json.dumps(payload)}\n```"
    monkeypatch.setattr(graders, "call_text", lambda *args, **kwargs: raw)

    ticket = {
        "type": "normal",
        "title": "Invalid wrapper",
        "ticket": "Synthetic input.",
        "correct_answer": "{}",
    }

    with pytest.raises(ValueError, match="valid JSON object"):
        ai_judge(
            ticket=ticket,
            answer="candidate",
            rubric="rubric",
            reference_policy="reference",
            provider="gemini",
            model="gemini-test-model",
            api_key="test-key",
        )
