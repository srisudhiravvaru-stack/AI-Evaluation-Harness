from __future__ import annotations
import json, time, hashlib, os
from datetime import datetime, timezone
from pathlib import Path
from .config import ROOT, ModelSpec, api_key_for, load_prompt, load_settings, load_tickets
from .datasets import load_regression_tickets
from .failure_analysis import export_failure_review, write_failure_taxonomy
from .graders import ai_judge, rule_grade
from .providers import call_text_with_metadata
from .report import write_report


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _estimate_cost(input_tokens, output_tokens, pricing):
    if not isinstance(input_tokens, int) or not isinstance(output_tokens, int):
        return None
    ir, orate = pricing.get("input_usd_per_1m"), pricing.get("output_usd_per_1m")
    if ir is None or orate is None:
        return None
    return round(input_tokens * ir / 1_000_000 + output_tokens * orate / 1_000_000, 8)


def run_benchmark(runs: int = 3) -> Path:
    settings = load_settings()
    policy = settings["policy"]
    if runs < int(policy["minimum_runs_per_ticket"]):
        raise ValueError(f"At least {policy['minimum_runs_per_ticket']} runs per ticket are required by the pre-registered policy.")
    prompt, reference_policy = load_prompt()
    golden = load_tickets()
    regression = load_regression_tickets()
    tickets = [{**t, "dataset": "golden"} for t in golden] + regression
    rubric = (ROOT / "prompts" / "judge_rubric.md").read_text(encoding="utf-8")
    prompt_bytes = prompt.encode("utf-8")
    dataset_bytes = (ROOT / "data" / "tickets.json").read_bytes()
    regression_bytes = (ROOT / "datasets" / "regression.jsonl").read_bytes()
    policy_path = ROOT / "config" / "evaluation_policy.json"
    policy_bytes = policy_path.read_bytes()
    prompt_hash, dataset_hash, regression_hash, policy_hash = map(_sha, [prompt_bytes, dataset_bytes, regression_bytes, policy_bytes])
    judge_key = api_key_for(settings["judge_provider"])
    model_keys = {m.key: api_key_for(m.provider) for m in settings["models"]}
    lock_path = ROOT / "results" / "policy_lock.json"
    if lock_path.exists():
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        if lock.get("sha256") != policy_hash:
            raise ValueError("The pre-registered evaluation policy changed after the first run. Create a new policy version for a new experiment.")
    else:
        lock_path.write_text(json.dumps({"sha256": policy_hash, "locked_at_utc": datetime.now(timezone.utc).isoformat(), "policy": policy}, indent=2), encoding="utf-8")
    run_id = datetime.now().strftime("run_%Y%m%d_%H%M%S_%f")
    run_dir = ROOT / "results" / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    output_path = run_dir / "outputs.jsonl"
    transcript_path = run_dir / "transcripts.jsonl"
    (run_dir / "evaluation_policy_snapshot.json").write_bytes(policy_bytes)
    (run_dir / "prompt_snapshot.txt").write_bytes(prompt_bytes)
    (run_dir / "reference_policy_snapshot.md").write_text(reference_policy, encoding="utf-8")
    (run_dir / "judge_rubric_snapshot.md").write_text(rubric, encoding="utf-8")
    (run_dir / "dataset_snapshot.json").write_text(json.dumps(tickets, ensure_ascii=False, indent=2), encoding="utf-8")
    metadata = {
        "run_id": run_id, "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "prompt_sha256": prompt_hash, "golden_dataset_sha256": dataset_hash,
        "regression_dataset_sha256": regression_hash, "policy_sha256": policy_hash,
        "temperature": settings["temperature"], "max_output_tokens": settings["max_output_tokens"],
        "judge_max_output_tokens": settings["judge_max_output_tokens"],
        "provider_pacing": {"gemini": "GEMINI_MIN_REQUEST_INTERVAL_SECONDS", "groq": "GROQ_MIN_REQUEST_INTERVAL_SECONDS", "openrouter": "OPENROUTER_MIN_REQUEST_INTERVAL_SECONDS"},
        "runs_per_ticket": runs, "golden_ticket_count": len(golden), "regression_ticket_count": len(regression),
        "total_ticket_count": len(tickets), "model_specs": [m.__dict__ for m in settings["models"]],
        "judge_provider": settings["judge_provider"], "judge_model": settings["judge_model"],
        "judge_independent_of_candidates": True, "pricing_usd_per_1m_tokens": settings["pricing"],
        "dataset_layout": {"golden": "labelled cases for every experiment", "regression": "reviewed historical failures"}
    }
    (run_dir / "run_metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    total = len(tickets) * runs * len(settings["models"])
    completed = 0
    print(f"Starting {run_id}: {len(golden)} golden + {len(regression)} regression tickets x {runs} runs x {len(settings['models'])} models = {total} candidate answers.")
    print(f"Judge: independent {settings['judge_provider']} model {settings['judge_model']}; rule >= {policy['answer_pass_threshold']}/100; judge >= {policy['judge_pass_threshold']}/10.")
    with output_path.open("w", encoding="utf-8") as handle, transcript_path.open("w", encoding="utf-8") as transcripts:
        for model in settings["models"]:
            for item in tickets:
                for run_index in range(1, runs + 1):
                    record = {"run_id": run_id, "dataset": item.get("dataset", "golden"), "ticket_id": item["id"],
                              "type": item["type"], "case_kind": item.get("case_kind", item["type"]), "topic": item.get("topic"),
                              "title": item["title"], "model_key": model.key, "model_label": model.label,
                              "provider": model.provider, "model": model.model, "run_index": run_index,
                              "question": item["ticket"], "gold_answer": item["correct_answer"], "status": "started"}
                    try:
                        candidate = call_text_with_metadata(model.provider, model.model, model_keys[model.key],
                            prompt, item["ticket"], settings["temperature"], settings["timeout"], settings["max_output_tokens"])
                        record.update({"answer": candidate.text, "status": "generated", "input_tokens": candidate.input_tokens,
                            "output_tokens": candidate.output_tokens, "total_tokens": candidate.total_tokens,
                            "finish_reason": candidate.finish_reason, "latency_ms": candidate.latency_ms})
                        record["estimated_cost_usd"] = _estimate_cost(candidate.input_tokens, candidate.output_tokens, settings["pricing"][model.key])
                        record["rule_grade"] = rule_grade(item, candidate.text, int(policy["answer_pass_threshold"]))
                        try:
                            record["ai_judge"] = ai_judge(item, candidate.text, rubric, reference_policy,
                                settings["judge_provider"], settings["judge_model"], judge_key, 0.0, settings["timeout"],
                            settings["judge_max_output_tokens"])
                        except Exception as judge_exc:
                            record["judge_error"] = f"{type(judge_exc).__name__}: {judge_exc}"
                        if "ai_judge" in record:
                            record["combined_pass"] = bool(record["rule_grade"]["pass"] and record["ai_judge"]["pass"] and
                                not record["rule_grade"]["critical_failure"] and not record["ai_judge"]["critical_failure"])
                            record["combined_score"] = round((record["rule_grade"]["score"] + record["ai_judge"]["score"] * 10) / 2, 1)
                        else:
                            record["combined_pass"] = False
                            record["combined_score"] = 0.0
                    except Exception as exc:
                        record["status"] = "error"
                        record["error"] = f"{type(exc).__name__}: {exc}"
                        record["combined_pass"] = False
                        record["combined_score"] = 0.0
                    handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                    handle.flush()
                    transcript = {"run_id": run_id, "ticket_id": item["id"], "dataset": item.get("dataset", "golden"),
                        "model_key": model.key, "model": model.model, "run_index": run_index,
                        "system_prompt": prompt, "user_input": item["ticket"], "model_output": record.get("answer"),
                        "status": record["status"], "rule_grade": record.get("rule_grade"),
                        "ai_judge": record.get("ai_judge"), "judge_error": record.get("judge_error")}
                    transcripts.write(json.dumps(transcript, ensure_ascii=False) + "\n")
                    transcripts.flush()
                    completed += 1
                    status = "PASS" if record.get("combined_pass") else record["status"].upper()
                    print(f"[{completed:>3}/{total}] {model.label} {item['id']} [{item.get('dataset','golden')}] run {run_index}: {status}")
                    time.sleep(0.08)
    report_path = write_report(run_dir, policy, tickets, settings["models"])
    review_path = export_failure_review(run_dir)
    taxonomy_path = write_failure_taxonomy(run_dir)
    print(f"\nCompleted. Report: {report_path}")
    print(f"Transcripts: {transcript_path}")
    print(f"Failure review sheet: {review_path}")
    print(f"Failure taxonomy starter: {taxonomy_path}")
    print(f"Raw outputs: {output_path}")
    return run_dir



def _write_jsonl_atomic(path: Path, records: list[dict]) -> None:
    temp_path = path.with_suffix(path.suffix + ".tmp")
    with temp_path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        handle.flush()
    temp_path.replace(path)


def _transcript_for(record: dict, prompt: str) -> dict:
    return {
        "run_id": record.get("run_id"), "ticket_id": record.get("ticket_id"),
        "dataset": record.get("dataset", "golden"), "model_key": record.get("model_key"),
        "model": record.get("model"), "run_index": record.get("run_index"),
        "system_prompt": prompt, "user_input": record.get("question"),
        "model_output": record.get("answer"), "status": record.get("status"),
        "rule_grade": record.get("rule_grade"), "ai_judge": record.get("ai_judge"),
        "judge_error": record.get("judge_error"), "error": record.get("error"),
    }


def resume_benchmark(run_dir: Path) -> Path:
    """Retry failed candidate calls and failed judge calls without regenerating scored answers."""
    run_dir = Path(run_dir).resolve()
    output_path = run_dir / "outputs.jsonl"
    metadata_path = run_dir / "run_metadata.json"
    if not output_path.is_file() or not metadata_path.is_file():
        raise FileNotFoundError(f"Not a valid benchmark run folder: {run_dir}")

    settings = load_settings()
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    policy_bytes = (ROOT / "config" / "evaluation_policy.json").read_bytes()
    if _sha(policy_bytes) != metadata.get("policy_sha256"):
        raise ValueError("The evaluation policy differs from the original run. Restore the original policy before resuming.")
    policy = json.loads(policy_bytes)
    prompt = (run_dir / "prompt_snapshot.txt").read_text(encoding="utf-8")
    reference_policy = (run_dir / "reference_policy_snapshot.md").read_text(encoding="utf-8")
    rubric = (run_dir / "judge_rubric_snapshot.md").read_text(encoding="utf-8")
    tickets = json.loads((run_dir / "dataset_snapshot.json").read_text(encoding="utf-8"))
    models = [ModelSpec(**item) for item in metadata["model_specs"]]
    run_count = int(metadata["runs_per_ticket"])
    judge_provider = metadata["judge_provider"]
    judge_model = metadata["judge_model"]
    judge_key = api_key_for(judge_provider)
    model_keys = {model.key: api_key_for(model.provider) for model in models}

    records = [json.loads(line) for line in output_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    record_index = {
        (r.get("model_key"), r.get("ticket_id"), int(r.get("run_index", 0)), r.get("dataset", "golden")): i
        for i, r in enumerate(records)
    }
    total = len(models) * len(tickets) * run_count
    retry_count = 0
    skipped_count = 0
    print(f"Resuming {metadata['run_id']} in place. Existing successful candidate outputs are retained.")
    print(f"Retry policy: max retries={os.getenv('PROVIDER_MAX_RETRIES', '4')}; "
          f"Gemini interval={os.getenv('GEMINI_MIN_REQUEST_INTERVAL_SECONDS', '12')}s; "
          f"Groq interval={os.getenv('GROQ_MIN_REQUEST_INTERVAL_SECONDS', '20')}s; "
          f"OpenRouter interval={os.getenv('OPENROUTER_MIN_REQUEST_INTERVAL_SECONDS', '4')}s.")

    for model in models:
        for item in tickets:
            dataset_name = item.get("dataset", "golden")
            for run_index in range(1, run_count + 1):
                key = (model.key, item["id"], run_index, dataset_name)
                idx = record_index.get(key)
                if idx is None:
                    record = {"run_id": metadata["run_id"], "dataset": dataset_name,
                              "ticket_id": item["id"], "type": item["type"],
                              "case_kind": item.get("case_kind", item["type"]), "topic": item.get("topic"),
                              "title": item["title"], "model_key": model.key, "model_label": model.label,
                              "provider": model.provider, "model": model.model, "run_index": run_index,
                              "question": item["ticket"], "gold_answer": item["correct_answer"], "status": "started"}
                    records.append(record)
                    idx = len(records) - 1
                    record_index[key] = idx
                else:
                    record = records[idx]

                # Re-grade saved candidate text with this patched deterministic grader;
                # do not pay for candidate generation again. A valid judge result is reused.
                if record.get("status") == "generated" and record.get("answer"):
                    record["rule_grade"] = rule_grade(item, record["answer"], int(policy["answer_pass_threshold"]))
                    if isinstance(record.get("ai_judge"), dict):
                        judge = record["ai_judge"]
                        record["combined_pass"] = bool(
                            record["rule_grade"]["pass"] and judge.get("pass") and
                            not record["rule_grade"]["critical_failure"] and not judge.get("critical_failure")
                        )
                        record["combined_score"] = round((record["rule_grade"]["score"] + float(judge.get("score", 0)) * 10) / 2, 1)
                        skipped_count += 1
                        _write_jsonl_atomic(output_path, records)
                        _write_jsonl_atomic(run_dir / "transcripts.jsonl", [_transcript_for(r, prompt) for r in records])
                        continue

                retry_count += 1
                print(f"[resume {retry_count}] {model.label} {item['id']} run {run_index}: "
                      f"{'rejudge saved answer' if record.get('status') == 'generated' else 'retry candidate'}")

                if record.get("status") != "generated" or not record.get("answer"):
                    try:
                        candidate = call_text_with_metadata(
                            model.provider, model.model, model_keys[model.key], prompt, item["ticket"],
                            float(metadata["temperature"]), settings["timeout"], int(metadata["max_output_tokens"])
                        )
                        record.update({"answer": candidate.text, "status": "generated",
                                       "input_tokens": candidate.input_tokens, "output_tokens": candidate.output_tokens,
                                       "total_tokens": candidate.total_tokens, "finish_reason": candidate.finish_reason,
                                       "latency_ms": candidate.latency_ms})
                        record["estimated_cost_usd"] = _estimate_cost(
                            candidate.input_tokens, candidate.output_tokens, settings["pricing"].get(model.key, {}))
                        record["rule_grade"] = rule_grade(item, candidate.text, int(policy["answer_pass_threshold"]))
                        record.pop("error", None)
                    except Exception as exc:
                        record["status"] = "error"
                        record["error"] = f"{type(exc).__name__}: {exc}"
                        record["combined_pass"] = False
                        record["combined_score"] = 0.0
                        record.pop("ai_judge", None)
                        record["judge_error"] = "Not run because candidate generation failed."
                        _write_jsonl_atomic(output_path, records)
                        _write_jsonl_atomic(run_dir / "transcripts.jsonl", [_transcript_for(r, prompt) for r in records])
                        continue

                try:
                    judge = ai_judge(
                        item, record["answer"], rubric, reference_policy, judge_provider, judge_model,
                        judge_key, 0.0, settings["timeout"], settings["judge_max_output_tokens"]
                    )
                    record["ai_judge"] = judge
                    record.pop("judge_error", None)
                    record["combined_pass"] = bool(
                        record["rule_grade"]["pass"] and judge["pass"] and
                        not record["rule_grade"]["critical_failure"] and not judge["critical_failure"]
                    )
                    record["combined_score"] = round((record["rule_grade"]["score"] + judge["score"] * 10) / 2, 1)
                except Exception as judge_exc:
                    record.pop("ai_judge", None)
                    record["judge_error"] = f"{type(judge_exc).__name__}: {judge_exc}"
                    record["combined_pass"] = False
                    record["combined_score"] = 0.0

                _write_jsonl_atomic(output_path, records)
                _write_jsonl_atomic(run_dir / "transcripts.jsonl", [_transcript_for(r, prompt) for r in records])

    metadata["resumed_at_utc"] = datetime.now(timezone.utc).isoformat()
    metadata["grader_sha256_after_resume"] = _sha((ROOT / "harness" / "graders.py").read_bytes())
    metadata_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    report_path = write_report(run_dir, policy, tickets, models)
    export_failure_review(run_dir)
    write_failure_taxonomy(run_dir)
    print(f"\nResume complete. Retained {skipped_count} fully scored outputs; retried {retry_count} incomplete attempts.")
    print(f"Updated report: {report_path}")
    print(f"Updated outputs: {output_path}")
    return run_dir
