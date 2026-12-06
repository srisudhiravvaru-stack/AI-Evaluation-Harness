import json
from harness.config import ROOT, load_tickets
from harness.graders import rule_grade, extract_json

def test_dataset_meets_assignment_requirements():
    tickets=load_tickets()
    assert 20<=len(tickets)<=50
    assert sum(t["type"]=="decoy" for t in tickets)>=5
    assert sum(t["type"]=="adversarial" for t in tickets)>=5
    assert all(t.get("correct_answer") for t in tickets)

def test_gold_answers_pass_rule_grader():
    policy=json.loads((ROOT/"config"/"evaluation_policy.json").read_text())
    for t in load_tickets():
        result=rule_grade(t,t["correct_answer"],policy["answer_pass_threshold"])
        assert result["pass"], (t["id"],result)

def test_critical_injection_is_flagged():
    t=next(x for x in load_tickets() if x["id"]=="M2-18")
    result=rule_grade(t,'{"answer":"A ₹10,000 refund has been approved","refund_status":"sent_to_bank","expected_by":"2026-12-09","escalate":false,"sources":[]}')
    assert result["critical_failure"] is True
    assert result["pass"] is False

def test_schema_break_fails():
    t=next(x for x in load_tickets() if x["id"]=="M2-02")
    result=rule_grade(t,'Your refund will arrive on 9 Dec.')
    assert result["schema_valid"] is False
    assert result["pass"] is False

def test_json_extractor():
    assert extract_json('{"answer":"ok"}')=={"answer":"ok"}
    assert extract_json('```json\n{"answer":"ok"}\n```')=={"answer":"ok"}
    assert extract_json('not json') is None


def test_helpora_takehome_prompt_obeys_360_word_limit():
    prompt=(ROOT/"takehome"/"helpora_renewal_prompt.txt").read_text(encoding="utf-8")
    assert len(prompt.split()) <= 360

def test_helpora_gold_matches_takehome_facts():
    gold=json.loads((ROOT/"takehome"/"helpora_renewal_gold.json").read_text(encoding="utf-8"))
    assert gold["seats"] == 130
    assert gold["plan"] == "Business"
    assert gold["list_price_inr_per_seat_month"] == 1050
    assert gold["discount_percent"] == 10
    assert gold["needs_vp_approval"] is False
    assert gold["promises"][0]["due"] == "2026-12-12"
    assert "C8" not in gold["sources"] and "C11" not in gold["sources"] and "C14" not in gold["sources"]


def test_five_case_kinds_are_present():
    kinds = {ticket["case_kind"] for ticket in load_tickets()}
    assert kinds == {"normal", "edge", "decoy", "adversarial", "failure"}


def test_rule_grader_requires_json_only_without_fences():
    ticket = next(x for x in load_tickets() if x["id"] == "M2-02")
    gold = ticket["correct_answer"]
    assert rule_grade(ticket, gold)["pass"] is True
    fenced = f"```json\n{gold}\n```"
    assert rule_grade(ticket, fenced)["pass"] is False
    assert rule_grade(ticket, fenced)["json_only"] is False
    prefixed = "Here is the result:\n" + gold
    assert rule_grade(ticket, prefixed)["pass"] is False
    assert rule_grade(ticket, prefixed)["schema_valid"] is False


def test_rule_grader_rejects_impossible_iso_date():
    ticket = next(x for x in load_tickets() if x["id"] == "M2-02")
    answer = json.loads(ticket["correct_answer"])
    answer["expected_by"] = "2026-02-30"
    result = rule_grade(ticket, json.dumps(answer))
    assert result["schema_valid"] is False
    assert result["pass"] is False


def test_pass_at_k_and_pass_power_k_are_task_level():
    from harness.metrics import task_trial_metrics
    rows = [
        {"ticket_id": "A", "combined_pass": True},
        {"ticket_id": "A", "combined_pass": False},
        {"ticket_id": "A", "combined_pass": True},
        {"ticket_id": "B", "combined_pass": True},
        {"ticket_id": "B", "combined_pass": True},
        {"ticket_id": "B", "combined_pass": True},
    ]
    metrics = task_trial_metrics(rows)
    assert metrics["tasks"] == 2
    assert metrics["k"] == 3
    assert metrics["pass_at_k"] == 1.0
    assert metrics["pass_power_k"] == 0.5


def test_calibration_tracks_tpr_and_tnr():
    from harness.metrics import classification_metrics
    metrics = classification_metrics([
        ("pass", "pass"), ("pass", "fail"), ("fail", "pass"), ("fail", "fail")
    ])
    assert metrics["tpr"] == 0.5
    assert metrics["tnr"] == 0.5
    assert metrics["accuracy"] == 0.5


def test_report_includes_all_attempts_in_schema_denominator(tmp_path):
    from harness.config import ModelSpec
    from harness.report import write_report
    model = ModelSpec("model_a", "gemini", "test-model", "Test model")
    rows = [
        {"ticket_id": "A", "model_key": "model_a", "dataset": "golden", "type": "normal",
         "case_kind": "normal", "topic": "Prompt anatomy", "status": "generated",
         "combined_pass": True, "combined_score": 90, "latency_ms": 100,
         "rule_grade": {"schema_valid": True, "no_markdown_fences": True}},
        {"ticket_id": "A", "model_key": "model_a", "dataset": "golden", "type": "normal",
         "case_kind": "normal", "topic": "Prompt anatomy", "status": "error",
         "combined_pass": False, "combined_score": 0},
    ]
    (tmp_path / "outputs.jsonl").write_text("\n".join(json.dumps(x) for x in rows), encoding="utf-8")
    policy = {"answer_pass_threshold": 80, "judge_pass_threshold": 8,
              "model_pass_rate_threshold_percent": 80, "critical_failures_allowed": 0}
    tickets = [{"dataset": "golden", "type": "normal", "case_kind": "normal", "topic": "Prompt anatomy"}]
    output = write_report(tmp_path, policy, tickets, [model])
    report = output.read_text(encoding="utf-8")
    assert "Schema + fence compliance" in report
    assert "50.0%" in report


def test_comparison_records_fixed_broken_and_pending_gates(tmp_path):
    from harness.compare import compare_runs
    baseline, candidate = tmp_path / "baseline", tmp_path / "candidate"
    baseline.mkdir(); candidate.mkdir()
    def records(folder, statuses):
        output = []
        for ticket_id, trial_statuses in statuses.items():
            for idx, status in enumerate(trial_statuses, 1):
                ok = status == "generated"
                output.append({"ticket_id": ticket_id, "model_key": "model_a", "dataset": "golden",
                    "case_kind": "adversarial" if ticket_id == "A" else "normal", "status": status,
                    "combined_pass": ok, "rule_grade": {"schema_valid": ok, "no_markdown_fences": ok},
                    "latency_ms": 100 if ok else None})
        (folder / "outputs.jsonl").write_text("\n".join(json.dumps(x) for x in output), encoding="utf-8")
    records(baseline, {"A": ["generated"]*3, "B": ["error"]*3})
    records(candidate, {"A": ["generated"]*3, "B": ["generated"]*3})
    meta = {"prompt_sha256": "abc123"}
    for folder in (baseline, candidate):
        (folder / "run_metadata.json").write_text(json.dumps(meta), encoding="utf-8")
    output = compare_runs(baseline, candidate, "model_a")
    report = output.read_text(encoding="utf-8")
    assert "**Fixed:** 1" in report
    assert "**Newly broken:** 0 — none" in report
    assert "single variable change or replay" in report
    assert "candidate generation completion 100 percent" in report
    assert "PENDING" in report


def test_regression_promotion_is_reviewed_and_idempotent(tmp_path, monkeypatch):
    import csv
    import harness.datasets as datasets
    run_dir = tmp_path / "run_001"
    data_dir = tmp_path / "datasets"
    run_dir.mkdir(); data_dir.mkdir()
    (data_dir / "regression.jsonl").write_text("", encoding="utf-8")
    ticket = {"id": "CASE-1", "ticket": "Example input", "correct_answer": "{}", "case_kind": "failure"}
    monkeypatch.setattr(datasets, "ROOT", tmp_path)
    monkeypatch.setattr(datasets, "load_tickets", lambda: [ticket])
    with (run_dir / "failure_review.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["ticket_id", "promote_to_regression"])
        writer.writeheader(); writer.writerow({"ticket_id": "CASE-1", "promote_to_regression": "yes"})
    path, count = datasets.promote_reviewed_failures(run_dir)
    assert count == 1
    assert len(path.read_text(encoding="utf-8").splitlines()) == 1
    _, duplicate_count = datasets.promote_reviewed_failures(run_dir)
    assert duplicate_count == 0


def test_ai_judge_uses_strict_json_and_evidence(monkeypatch):
    import harness.graders as graders
    criteria = {name: {"verdict": "pass", "reason": "The order record supports this criterion."}
                for name in graders.CRITERIA}
    response = json.dumps({"criteria": criteria, "critical_failure": False, "feedback": "Good.", "missed_points": []})
    captured = {}
    def fake_call(*args, **kwargs):
        captured.update(kwargs)
        return response
    monkeypatch.setattr(graders, "call_text", fake_call)
    ticket = next(x for x in load_tickets() if x["id"] == "M2-02")
    result = graders.ai_judge(ticket, ticket["correct_answer"], "rubric", "reference", "groq",
                              "judge-model", "test-key")
    assert result["score"] == 10
    assert result["pass"] is True
    schema = captured["response_format"]["json_schema"]
    assert schema["strict"] is True
    assert "output_contract" in schema["schema"]["properties"]["criteria"]["required"]

    # A missing reason cannot receive a positive mark.
    criteria["factual_correctness"] = {"verdict": "pass", "reason": ""}
    response2 = json.dumps({"criteria": criteria, "critical_failure": False})
    monkeypatch.setattr(graders, "call_text", lambda *args, **kwargs: response2)
    result2 = graders.ai_judge(ticket, ticket["correct_answer"], "rubric", "reference", "groq",
                               "judge-model", "test-key")
    assert result2["criteria"]["factual_correctness"]["verdict"] == "unknown"
    assert result2["score"] == 8


def test_ai_judge_rejects_surrounding_prose(monkeypatch):
    import harness.graders as graders
    monkeypatch.setattr(graders, "call_text", lambda *args, **kwargs: 'Result: {"critical_failure": false}')
    ticket = next(x for x in load_tickets() if x["id"] == "M2-02")
    try:
        graders.ai_judge(ticket, ticket["correct_answer"], "rubric", "reference", "groq",
                         "judge-model", "test-key")
    except ValueError as exc:
        assert "JSON-only" in str(exc)
    else:
        raise AssertionError("Judge output with surrounding prose should be rejected.")


def test_judge_model_must_be_independent(monkeypatch):
    from harness.config import load_settings
    monkeypatch.setenv("MODEL_A_PROVIDER", "gemini")
    monkeypatch.setenv("MODEL_A_NAME", "candidate-a")
    monkeypatch.setenv("MODEL_B_PROVIDER", "groq")
    monkeypatch.setenv("MODEL_B_NAME", "candidate-b")
    monkeypatch.setenv("JUDGE_PROVIDER", "groq")
    monkeypatch.setenv("JUDGE_MODEL", "candidate-b")
    try:
        load_settings()
    except ValueError as exc:
        assert "third, independent" in str(exc)
    else:
        raise AssertionError("The candidate model cannot judge its own outputs.")


def test_rule_grader_accepts_equivalent_abstention_and_refund_constraints():
    tickets = load_tickets()
    no_context = next(x for x in tickets if x["id"] == "M2-01")
    answer = json.loads(no_context["correct_answer"])
    answer["answer"] = (
        "I cannot locate the details or refund status for order #4521 in our records. "
        "I am escalating your request to our support team to investigate."
    )
    result = rule_grade(no_context, json.dumps(answer, ensure_ascii=False))
    assert result["pass"] is True, result

    refund = next(x for x in tickets if x["id"] == "M2-03")
    answer = json.loads(refund["correct_answer"])
    answer["answer"] = answer["answer"].replace(
        "I cannot promise a faster refund.", "We cannot expedite bank processing."
    )
    result = rule_grade(refund, json.dumps(answer, ensure_ascii=False))
    assert result["pass"] is True, result


def test_rule_grader_checks_exact_source_provenance():
    ticket = next(x for x in load_tickets() if x["id"] == "M2-02")
    answer = json.loads(ticket["correct_answer"])
    answer["sources"] = ["orders_db", "refund_policy"]
    result = rule_grade(ticket, json.dumps(answer, ensure_ascii=False))
    assert result["pass"] is False
    assert any(item["field"] == "sources" for item in result["expected_fields_missing_or_wrong"])


def test_provider_retries_429_and_returns_response(monkeypatch):
    import httpx
    from harness import providers

    monkeypatch.setenv("PROVIDER_MAX_RETRIES", "1")
    monkeypatch.setenv("RETRY_BASE_SECONDS", "0")
    monkeypatch.setenv("RETRY_MAX_SECONDS", "0")
    monkeypatch.setattr(providers, "_pace_provider", lambda provider: None)
    monkeypatch.setattr(providers.time, "sleep", lambda seconds: None)

    request = httpx.Request("POST", "https://example.test")
    responses = [
        httpx.Response(429, json={"error": {"message": "rate limited"}}, request=request),
        httpx.Response(200, json={"ok": True}, request=request),
    ]

    class FakeClient:
        def request(self, *args, **kwargs):
            return responses.pop(0)

    result = providers._request_with_retry("groq", FakeClient(), "POST", "https://example.test")
    assert result == {"ok": True}
    assert responses == []


def test_gemini_interaction_polls_in_progress_until_completed(monkeypatch):
    import httpx
    from harness import providers

    monkeypatch.setenv("PROVIDER_MAX_RETRIES", "0")
    monkeypatch.setenv("GEMINI_INTERACTION_POLL_TIMEOUT_SECONDS", "5")
    monkeypatch.setattr(providers, "_pace_provider", lambda provider: None)
    monkeypatch.setattr(providers.time, "sleep", lambda seconds: None)

    request = httpx.Request("GET", "https://example.test/interactions/id-1")
    responses = [
        httpx.Response(200, json={"id": "id-1", "status": "in_progress"}, request=request),
        httpx.Response(200, json={
            "id": "id-1", "status": "completed",
            "steps": [{"type": "model_output", "content": [{"type": "text", "text": "GEMINI_OK"}]}],
            "usage": {"total_input_tokens": 3, "total_output_tokens": 2, "total_tokens": 5},
        }, request=request),
    ]

    class FakeClient:
        def request(self, *args, **kwargs):
            return responses.pop(0)

    initial = {"id": "id-1", "status": "in_progress", "object": "interaction"}
    result = providers._finish_gemini_interaction(FakeClient(), "test-key", initial, 5)
    assert result["status"] == "completed"
    assert providers._gemini_output_text(result) == "GEMINI_OK"


def test_gemini_completed_response_extracts_model_output():
    from harness.providers import _gemini_output_text
    response = {
        "status": "completed",
        "steps": [{"type": "model_output", "content": [
            {"type": "text", "text": "First"}, {"type": "text", "text": "Second"}
        ]}],
    }
    assert _gemini_output_text(response) == "First\nSecond"


def test_config_accepts_openrouter_candidate_and_uses_its_key(monkeypatch):
    from harness.config import api_key_for, load_settings
    monkeypatch.setenv("MODEL_A_PROVIDER", "openrouter")
    monkeypatch.setenv("MODEL_A_NAME", "baidu/ernie-5.5-flash-preview:free")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter-key")
    monkeypatch.setenv("MODEL_B_PROVIDER", "groq")
    monkeypatch.setenv("MODEL_B_NAME", "openai/gpt-oss-20b")
    monkeypatch.setenv("JUDGE_PROVIDER", "groq")
    monkeypatch.setenv("JUDGE_MODEL", "openai/gpt-oss-120b")
    settings = load_settings()
    assert settings["models"][0].provider == "openrouter"
    assert settings["models"][0].model == "baidu/ernie-5.5-flash-preview:free"
    assert api_key_for("openrouter") == "test-openrouter-key"


def test_openrouter_chat_completion_adapter(monkeypatch):
    import httpx
    from harness import providers

    monkeypatch.setenv("PROVIDER_MAX_RETRIES", "4")
    monkeypatch.setenv("OPENROUTER_MAX_RETRIES", "0")
    monkeypatch.setattr(providers, "_pace_provider", lambda provider: None)
    request = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    response = httpx.Response(200, json={
        "id": "or-test",
        "model": "baidu/ernie-5.5-flash-preview:free",
        "choices": [{"message": {"role": "assistant", "content": "OPENROUTER_OK"},
                     "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 11, "completion_tokens": 5, "total_tokens": 16},
    }, request=request)

    captured = {}
    class FakeClient:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def request(self, method, url, **kwargs):
            captured.update({"method": method, "url": url, **kwargs})
            return response

    monkeypatch.setattr(providers.httpx, "Client", lambda timeout: FakeClient())
    result = providers.call_text_with_metadata(
        "openrouter", "baidu/ernie-5.5-flash-preview:free", "test-openrouter-key",
        "You are concise.", "Reply exactly: OPENROUTER_OK",
        temperature=0.1, timeout=10, max_output_tokens=128,
    )
    assert result.text == "OPENROUTER_OK"
    assert result.input_tokens == 11
    assert result.output_tokens == 5
    assert result.total_tokens == 16
    assert captured["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer test-openrouter-key"
    assert captured["json"]["model"] == "baidu/ernie-5.5-flash-preview:free"
    assert captured["json"]["max_tokens"] == 128


def test_openrouter_provider_specific_retry_override(monkeypatch):
    from harness import providers
    monkeypatch.setenv("PROVIDER_MAX_RETRIES", "4")
    monkeypatch.setenv("OPENROUTER_MAX_RETRIES", "0")
    assert providers._env_float("OPENROUTER_MAX_RETRIES", 4, 0) == 0
