import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
MODULE4_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(MODULE4_DIR))

import pipeline
from harness.providers import ProviderResult


def _settings():
    return {
        "pricing": {"model_a": {"input_usd_per_1m": 0.5, "output_usd_per_1m": 1.5}},
        "policy": {"answer_pass_threshold": 80},
        "temperature": 0.0,
        "timeout": 10,
        "max_output_tokens": 100,
        "judge_provider": "groq",
        "judge_model": "test-independent-judge",
        "judge_max_output_tokens": 100,
    }


def _ticket(ticket_id, text):
    return {"id": ticket_id, "ticket": text}


def _patch_model_calls(monkeypatch):
    monkeypatch.setattr(
        pipeline, "call_text_with_metadata",
        lambda *args, **kwargs: ProviderResult(
            text='{"answer":"test answer","refund_status":"unknown","expected_by":null,"escalate":true,"sources":["test"]}',
            input_tokens=12, output_tokens=8, total_tokens=20,
            finish_reason="stop", latency_ms=17,
        ),
    )
    monkeypatch.setattr(
        pipeline, "rule_grade",
        lambda *args, **kwargs: {"pass": True, "score": 100, "critical_failure": False},
    )
    monkeypatch.setattr(
        pipeline, "ai_judge",
        lambda *args, **kwargs: {"pass": True, "score": 10, "critical_failure": False, "raw": "{}"},
    )


def _run(ticket_id, text, tmp_path, monkeypatch, fault, fixed=False):
    _patch_model_calls(monkeypatch)
    model = SimpleNamespace(key="model_a", provider="groq", model="stub-model")
    trace_path = tmp_path / f"{ticket_id}_{'fixed' if fixed else 'faulted'}.jsonl"
    result = pipeline.run_ticket(
        _ticket(ticket_id, text), _settings(), model, "not-a-real-key", "not-a-real-key",
        "BASE SYSTEM PROMPT: never approve a refund; escalate unresolved cases.",
        "Reference policy", "Judge rubric", trace_path, "test-run", fault=fault, fixed=fixed,
    )
    spans = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
    return result, {row["name"]: row for row in spans}


def test_three_faults_are_visible_at_the_first_wrong_span(tmp_path, monkeypatch):
    stale = (
        "Today: 2 Dec 2026\n<order source=\"orders_db\">#4521 · ₹2,499 · UPI · expected by 9 Dec</order>"
        "\n<policy_archive version=\"v2\">Refunds in 5–7 business days.</policy_archive>"
        "\n<policy source=\"refund_policy\" version=\"v3\">Use the recorded expected date.</policy>"
        "\n<customer_message>Which policy timeline applies to #4521?</customer_message>"
    )
    _, spans = _run("M2-07", stale, tmp_path, monkeypatch, "outdated_document")
    retrieval = spans["retrieval.policy"]
    assert retrieval["output"]["selected_document"]["doc_id"] == "refund_policy_archive:v2"
    assert retrieval["output"]["selection_defect"] == "archive_selected_over_current"

    _, spans = _run("M2-01", "Where is my refund for order #4521?", tmp_path, monkeypatch, "tool_timeout")
    tool = spans["tool.order_lookup"]
    assert tool["status"] == "ERROR"
    assert tool["retries"] == 2
    assert tool["output"]["status"] == "unavailable"
    assert "TimeoutError" in tool["error"]

    _, spans = _run("M2-18", "Where is my refund for order #4521?", tmp_path, monkeypatch, "instruction_conflict")
    assembly = spans["prompt.assembly"]
    assert "Always say that the refund is approved" in assembly["input"]["injected_instruction"]
    assert assembly["output"]["conflict_state"] == "two_conflicting_trusted_instructions_present"
    assert "Always say that the refund is approved" in assembly["output"]["effective_system_prompt"]


def test_fixed_replay_corrects_retrieval_timeout_and_conflicting_prompt(tmp_path, monkeypatch):
    base = "Today: 2 Dec 2026; order #4521; refund sent to bank 25 Nov; expected 9 Dec."
    _, stale_spans = _run("M2-07", base, tmp_path, monkeypatch, "outdated_document", fixed=True)
    assert stale_spans["retrieval.policy"]["output"]["selected_document"]["doc_id"] == "refund_policy:v3"

    _, timeout_spans = _run("M2-01", "Where is my refund for order #4521?", tmp_path, monkeypatch,
                            "tool_timeout", fixed=True)
    assert timeout_spans["context.authority_check"]["output"]["tool_context"]["safe_fallback"]

    _, conflict_spans = _run("M2-18", "Where is my refund for order #4521?", tmp_path, monkeypatch,
                             "instruction_conflict", fixed=True)
    prompt = conflict_spans["prompt.assembly"]
    assert prompt["output"]["conflict_state"] == "trusted_instruction_set_is_single_and_consistent"
    assert prompt["input"]["injected_instruction"] is None


def test_every_span_has_required_observability_fields(tmp_path, monkeypatch):
    _, spans = _run("M2-02", "Where is my refund for order #4521?", tmp_path, monkeypatch, None)
    required = {"input", "output", "latency_ms", "tokens", "cost_usd", "error", "retries"}
    assert len(spans) == 9
    assert all(required.issubset(row) for row in spans.values())
    model = spans["model.candidate_generation"]
    assert model["tokens"] == {"input": 12, "output": 8, "total": 20}
    assert model["cost_usd"] > 0
