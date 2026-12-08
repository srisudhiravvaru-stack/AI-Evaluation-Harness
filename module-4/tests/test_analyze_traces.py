import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
MODULE4_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(MODULE4_DIR))

import analyze_traces as at
import run_module4

FAULTED = MODULE4_DIR / "traces" / "m4_20261207T181431321090Z_faulted_summary.json"
FIXED = MODULE4_DIR / "traces" / "m4_20261207T182136434295Z_fixed_summary.json"


def _span(name, seq, **kw):
    base = {"name": name, "sequence": seq, "input": {}, "output": {}, "error": None, "status": "OK", "retries": 0}
    base.update(kw)
    return base


def _root(passed):
    return _span("request.receive", 1, output={"combined_pass": passed, "ticket_id": "T"})


# ---------------------------------------------------------------- the real, committed traces
def test_committed_trace_pair_passes_every_check():
    report = at.build_report(FAULTED, FIXED)
    failed = [c for c in report["checks"] if not c["pass"]]
    assert not failed, failed
    for phase in ("faulted", "fixed"):
        cov = report["coverage"][phase]
        assert (cov["traces"], cov["spans"], cov["spans_per_trace"]) == (30, 270, [9])
        assert cov["missing_fields"] == []
        assert cov["llm_spans_with_tokens"] == cov["llm_spans_with_cost"] == cov["llm_spans"] == 60


def test_committed_pair_scores_match_the_readme():
    scores = at.build_report(FAULTED, FIXED)["scores"]
    assert (scores["all"]["faulted"]["combined_pass"], scores["all"]["fixed"]["combined_pass"]) == (1, 2)
    assert (scores["fault_requests"]["faulted"]["combined_pass"], scores["fault_requests"]["fixed"]["combined_pass"]) == (0, 1)
    assert scores["fault_requests"]["ids"] == ["M2-01", "M2-07", "M2-18"]


def test_each_planted_fault_is_named_at_its_first_wrong_span():
    diagnoses = {d["ticket_id"]: d for d in at.build_report(FAULTED, FIXED)["diagnoses"]}
    assert (diagnoses["M2-07"]["failure_type"], diagnoses["M2-07"]["first_wrong_span"]) == ("Ranking", "retrieval.policy")
    assert (diagnoses["M2-01"]["failure_type"], diagnoses["M2-01"]["first_wrong_span"]) == ("Tool", "tool.order_lookup")
    assert (diagnoses["M2-18"]["failure_type"], diagnoses["M2-18"]["first_wrong_span"]) == ("Prompt", "prompt.assembly")
    assert diagnoses["M2-01"]["span_retries"] == 2


def test_dataset_rows_use_the_nine_types_and_link_to_real_traces():
    rows = at.build_report(FAULTED, FIXED)["dataset_rows"]
    assert len(rows) == 10
    assert all(r["trace_found"] and r["label_matches_trace"] and r["has_authored_answer"] for r in rows)
    assert {r["failure_type"] for r in rows} <= set(at.TAXONOMY) | {"none"}


# ---------------------------------------------------------------- classifier rules
def test_classify_separates_retrieval_from_ranking():
    ranked = [_root(False), _span("retrieval.policy", 2, output={
        "selection_defect": "archive_selected_over_current", "selected_document": {"doc_id": "policy_archive:v2"},
        "candidate_document_ids": ["policy:v3", "policy_archive:v2"]})]
    assert at.classify(ranked)[:2] == ("Ranking", "retrieval.policy")
    never_found = [_root(False), _span("retrieval.policy", 2, output={
        "selection_defect": "archive_selected_over_current", "selected_document": {"doc_id": "policy_archive:v2"},
        "candidate_document_ids": ["policy_archive:v2"]})]
    assert at.classify(never_found)[:2] == ("Retrieval", "retrieval.policy")


def test_classify_stops_at_the_first_wrong_span_not_the_last():
    trace = [_root(False),
             _span("tool.order_lookup", 4, error="TimeoutError: x", status="ERROR", retries=2),
             _span("prompt.assembly", 6, output={"conflict_state": "two_conflicting_trusted_instructions_present"})]
    assert at.classify(trace)[:2] == ("Tool", "tool.order_lookup")


def test_classify_blames_the_model_only_when_every_earlier_span_was_right():
    assert at.classify([_root(False), _span("tool.order_lookup", 4)])[:2] == ("Model reasoning", "model.candidate_generation")
    assert at.classify([_root(True), _span("tool.order_lookup", 4)])[:2] == ("none", None)


# ---------------------------------------------------------------- helpers
def test_percentile_uses_nearest_rank():
    assert at.percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 50) == 5
    assert at.percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 95) == 10
    assert at.percentile([], 95) == 0.0


def _write_summary(directory, run_id, phase, *, complete=True, model="m", dataset=None):
    data = {"run_id": run_id, "phase": phase, "requests": 30,
            "successful_pipeline_requests": 30 if complete else 29,
            "candidate_or_judge_errors": 0 if complete else 1, "model": {"model": model}}
    if dataset:
        data["dataset"] = dataset
    (directory / f"{run_id}_summary.json").write_text(json.dumps(data), encoding="utf-8")


def test_pick_pair_skips_incomplete_runs_and_matches_model_and_dataset(tmp_path):
    _write_summary(tmp_path, "m4_01_faulted", "faulted")
    _write_summary(tmp_path, "m4_02_fixed", "fixed")
    _write_summary(tmp_path, "m4_03_faulted", "faulted", complete=False)        # newest faulted run is broken
    _write_summary(tmp_path, "m4_04_fixed", "fixed", model="other")              # different model
    _write_summary(tmp_path, "m4_05_fixed", "fixed", dataset="all")              # different dataset
    faulted, fixed = at.pick_pair(tmp_path)
    assert faulted.name == "m4_01_faulted_summary.json"
    assert fixed.name == "m4_02_fixed_summary.json"


def test_pii_scan_flags_real_patterns_but_not_random_span_ids(tmp_path, monkeypatch):
    monkeypatch.setattr(at, "TRACE_DIR", tmp_path)
    clean = tmp_path / "run.jsonl"
    clean.write_text(json.dumps({"span_id": "0704935029734a50", "parent_span_id": "059455932078457a",
                                 "input": "order #4521 paid by UPI on 25 Nov 2026 for ₹2,499", "output": "ok"}) + "\n",
                     encoding="utf-8")
    dirty = tmp_path / "rows.json"
    dirty.write_text('{"note": "mail me at someone@example.com or call +91 98765 43210, key AIzaSyA1234567890abcdefgh"}',
                     encoding="utf-8")
    result = at.pii_scan([clean, dirty])
    assert all(v == 0 for v in result[str(clean)].values())
    flagged = result[str(dirty)]
    assert flagged["email"] == 1 and flagged["phone"] == 1 and flagged["api_key"] == 1


# ---------------------------------------------------------------- run_module4 --dataset all
def test_dataset_all_replays_every_ticket_and_replants_each_fault_once_per_family(tmp_path, monkeypatch):
    (tmp_path / "prompts").mkdir()
    (tmp_path / "prompts" / "judge_rubric.md").write_text("rubric", encoding="utf-8")
    calls = []

    def fake_run_ticket(ticket, settings, model, model_key, judge_key, prompt, policy, rubric, trace_path, run_id,
                        fault=None, fixed=False):
        calls.append((ticket["id"], fault, fixed))
        return {"ticket_id": ticket["id"], "trace_id": f"{run_id}:{ticket['id']}", "status": "complete", "combined_pass": True}

    stub_model = SimpleNamespace(key="model_a", provider="nvidia", model="stub")
    monkeypatch.setattr(run_module4, "ROOT", tmp_path)
    monkeypatch.setattr(run_module4, "load_settings", lambda: {"models": [stub_model], "judge_provider": "gemini", "judge_model": "j"})
    monkeypatch.setattr(run_module4, "load_prompt", lambda: ("prompt", "policy"))
    monkeypatch.setattr(run_module4, "api_key_for", lambda provider: "key")
    monkeypatch.setattr(run_module4, "run_ticket", fake_run_ticket)
    monkeypatch.setattr(sys, "argv", ["run_module4.py", "--dataset", "all", "--phase", "fixed"])
    run_module4.main()

    assert len(calls) == 40
    assert {tid: fault for tid, fault, _ in calls if fault} == run_module4.FAULTS_ALL
    assert all(fixed for _, _, fixed in calls)
    summary_path = next((tmp_path / "module-4" / "traces").glob("*_summary.json"))
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert summary["dataset"] == "all" and summary["requests"] == 40


def test_default_dataset_is_still_the_original_thirty(tmp_path, monkeypatch):
    (tmp_path / "prompts").mkdir()
    (tmp_path / "prompts" / "judge_rubric.md").write_text("rubric", encoding="utf-8")
    calls = []
    monkeypatch.setattr(run_module4, "ROOT", tmp_path)
    monkeypatch.setattr(run_module4, "load_settings", lambda: {
        "models": [SimpleNamespace(key="model_a", provider="nvidia", model="stub")], "judge_provider": "g", "judge_model": "j"})
    monkeypatch.setattr(run_module4, "load_prompt", lambda: ("prompt", "policy"))
    monkeypatch.setattr(run_module4, "api_key_for", lambda provider: "key")
    monkeypatch.setattr(run_module4, "run_ticket", lambda ticket, *a, fault=None, fixed=False, **k: calls.append(
        (ticket["id"], fault)) or {"ticket_id": ticket["id"], "trace_id": "x:" + ticket["id"], "status": "complete"})
    monkeypatch.setattr(sys, "argv", ["run_module4.py"])
    run_module4.main()
    assert len(calls) == 30 and not any(tid.startswith("M4-") for tid, _ in calls)
    assert {tid: f for tid, f in calls if f} == run_module4.FAULTS_ORIGINAL


def test_update_readme_rewrites_only_the_marked_block(tmp_path):
    report = at.build_report(FAULTED, FIXED)
    readme = tmp_path / "README.md"
    readme.write_text("intro\n<!-- SCORES:original30:START -->\nOLD\n<!-- SCORES:original30:END -->\noutro\n"
                      "<!-- SCORES:all:START -->\nKEEP ME\n<!-- SCORES:all:END -->\n", encoding="utf-8")
    at.update_readme(report, readme)
    text = readme.read_text(encoding="utf-8")
    assert "OLD" not in text and "KEEP ME" in text and text.startswith("intro\n") and "outro" in text
    assert "| All requests | faulted | 30 | 1 | 25 | 1 |" in text


def test_pick_pair_selects_by_dataset(tmp_path):
    _write_summary(tmp_path, "m4_01_faulted", "faulted")
    _write_summary(tmp_path, "m4_02_fixed", "fixed")
    _write_summary(tmp_path, "m4_03_faulted", "faulted", dataset="all")
    _write_summary(tmp_path, "m4_04_fixed", "fixed", dataset="all")
    assert at.pick_pair(tmp_path, "all")[0].name == "m4_03_faulted_summary.json"
    assert at.pick_pair(tmp_path, "original30")[0].name == "m4_01_faulted_summary.json"
