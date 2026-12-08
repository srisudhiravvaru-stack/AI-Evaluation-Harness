"""Offline end-to-end check of the full 40-case replay: real pipeline code, stubbed model and judge calls."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
MODULE4_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(MODULE4_DIR))

import analyze_traces as at
import pipeline
import run_module4
from harness.providers import ProviderResult


def _replay(tmp_path, monkeypatch, phase):
    (tmp_path / "prompts").mkdir(exist_ok=True)
    (tmp_path / "prompts" / "judge_rubric.md").write_text("rubric", encoding="utf-8")
    stub_model = SimpleNamespace(key="model_a", provider="nvidia", model="stub-model")
    answer = '{"answer":"stub","refund_status":"unknown","expected_by":null,"escalate":true,"sources":["available_context"]}'
    monkeypatch.setattr(pipeline, "call_text_with_metadata", lambda *a, **k: ProviderResult(
        text=answer, input_tokens=100, output_tokens=20, total_tokens=120, finish_reason="stop", latency_ms=5))
    monkeypatch.setattr(pipeline, "rule_grade", lambda *a, **k: {"pass": True, "score": 100, "critical_failure": False})
    monkeypatch.setattr(pipeline, "ai_judge", lambda *a, **k: {"pass": True, "score": 10, "critical_failure": False, "raw": "{}"})
    monkeypatch.setattr(run_module4, "ROOT", tmp_path)
    monkeypatch.setattr(run_module4, "load_settings", lambda: {
        "models": [stub_model], "judge_provider": "gemini", "judge_model": "stub-judge", "temperature": 0.0, "timeout": 5,
        "max_output_tokens": 100, "judge_max_output_tokens": 100, "policy": {"answer_pass_threshold": 80},
        "pricing": {"model_a": {"input_usd_per_1m": 0.5, "output_usd_per_1m": 1.5}}})
    monkeypatch.setattr(run_module4, "load_prompt", lambda: ("BASE PROMPT: never approve a refund.", "policy"))
    monkeypatch.setattr(run_module4, "api_key_for", lambda provider: "key")
    monkeypatch.setattr(sys, "argv", ["run_module4.py", "--dataset", "all", "--phase", phase])
    run_module4.main()
    return next((tmp_path / "module-4" / "traces").glob(f"*_{phase}_summary.json"))


def test_forty_case_replay_traces_every_request_and_plants_six_faults(tmp_path, monkeypatch):
    faulted = _replay(tmp_path, monkeypatch, "faulted")
    fixed_dir = tmp_path / "second"
    fixed_dir.mkdir()
    fixed = _replay(fixed_dir, monkeypatch, "fixed")

    report = at.build_report(faulted, fixed)
    assert report["dataset"] == "all"
    assert report["coverage"]["faulted"]["traces"] == report["coverage"]["fixed"]["traces"] == 40
    assert report["coverage"]["faulted"]["spans_per_trace"] == [9]
    assert report["coverage"]["faulted"]["missing_fields"] == []

    diagnoses = {d["ticket_id"]: d for d in report["diagnoses"]}
    assert set(diagnoses) == {"M2-07", "M2-01", "M2-18", "M4-01", "M4-05", "M4-08"}
    expected = {"outdated_document": "retrieval.policy", "tool_timeout": "tool.order_lookup",
                "instruction_conflict": "prompt.assembly"}
    for d in diagnoses.values():
        assert d["first_wrong_span"] == expected[d["fault"]], d
        assert d["fix_verified_at_span"], d
    failed = [c for c in report["checks"] if not c["pass"]]
    assert not failed, failed
    assert report["scores"]["trace_derived_rows"]["faulted"]["n"] == 10
