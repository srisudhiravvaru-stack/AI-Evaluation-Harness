from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
MODULE4_DIR = Path(__file__).resolve().parent
if str(MODULE4_DIR) not in sys.path:
    sys.path.insert(0, str(MODULE4_DIR))

from harness.config import api_key_for, load_prompt, load_settings, load_tickets
from pipeline import run_ticket
from tracing import redact


# One fault per request, never two in the same trace. The M4 rows are the trace-derived siblings of the
# three planted-fault tickets, so the full 40-case replay re-plants the same fault on the same kind of case.
FAULTS_ORIGINAL = {"M2-07": "outdated_document", "M2-01": "tool_timeout", "M2-18": "instruction_conflict"}
FAULTS_ALL = {**FAULTS_ORIGINAL, "M4-01": "outdated_document", "M4-05": "tool_timeout", "M4-08": "instruction_conflict"}


def main() -> None:
    parser = argparse.ArgumentParser(description="Run traced ShopCo requests with one-at-a-time fault injection.")
    parser.add_argument("--requests", type=int, default=30, help="At least 30 requests are required by the assignment.")
    parser.add_argument("--dataset", choices=["original30", "all"], default="original30",
                        help="original30 replays the first 30 Module 3 tickets (default). all replays the whole "
                             "Module 3 test set, including the 10 trace-derived M4 rows added in step 4.")
    parser.add_argument("--phase", choices=["faulted", "fixed"], default="faulted",
                        help="faulted captures the defects; fixed replays with the corrections enabled.")
    parser.add_argument("--model-key", choices=["model_a", "model_b"], default="model_a")
    args = parser.parse_args()
    if args.requests < 30:
        parser.error("--requests must be at least 30.")

    settings = load_settings()
    prompt, reference_policy = load_prompt()
    rubric = (ROOT / "prompts" / "judge_rubric.md").read_text(encoding="utf-8")
    model = next(m for m in settings["models"] if m.key == args.model_key)
    model_key = api_key_for(model.provider)
    judge_key = api_key_for(settings["judge_provider"])
    all_tickets = load_tickets()
    tickets = all_tickets if args.dataset == "all" else all_tickets[:min(args.requests, 30)]
    if len(tickets) < 30:
        raise RuntimeError(f"Expected at least 30 Module 3 examples; found {len(tickets)}")

    run_id = datetime.now(timezone.utc).strftime("m4_%Y%m%dT%H%M%S%fZ") + "_" + args.phase
    trace_dir = ROOT / "module-4" / "traces"
    trace_dir.mkdir(parents=True, exist_ok=True)
    trace_path = trace_dir / f"{run_id}.jsonl"
    results = []
    faults = FAULTS_ALL if args.dataset == "all" else FAULTS_ORIGINAL
    print(f"Module 4 {args.phase} run: {len(tickets)} requests ({args.dataset}) | {model.provider}/{model.model}")
    for index, ticket in enumerate(tickets, 1):
        fault = faults.get(ticket["id"])
        result = run_ticket(ticket, settings, model, model_key, judge_key, prompt, reference_policy, rubric,
                            trace_path, run_id, fault=fault, fixed=(args.phase == "fixed"))
        results.append(result)
        print(f"[{index:02d}/{len(tickets)}] {ticket['id']} fault={fault or 'none'} status={result['status']} "
              f"combined_pass={result.get('combined_pass', False)}")

    summary = {
        "run_id": run_id, "phase": args.phase, "dataset": args.dataset, "trace_file": str(trace_path.relative_to(ROOT)),
        "requests": len(results), "successful_pipeline_requests": sum(r.get("status") == "complete" for r in results),
        "candidate_or_judge_errors": sum(r.get("status") in {"candidate_error", "judge_error"} for r in results),
        "combined_passes": sum(bool(r.get("combined_pass")) for r in results),
        "combined_pass_rate_percent": round(100 * sum(bool(r.get("combined_pass")) for r in results) / max(1, len(results)), 2),
        "injected_faults": {k: v for k, v in faults.items()},
        "trace_ids": {r["ticket_id"]: r["trace_id"] for r in results},
        "model": {"key": model.key, "provider": model.provider, "model": model.model},
        "judge": {"provider": settings["judge_provider"], "model": settings["judge_model"]},
        "note": "Candidate token usage is provider-reported when available. AI-judge token usage is estimated because the Module 3 ai_judge API currently returns text-only. Cost uses configured .env rates when set; otherwise the slide's illustrative $0.50/$1.50 per-million example rates.",
        "results": results,
    }
    summary_path = trace_dir / f"{run_id}_summary.json"
    summary_path.write_text(json.dumps(redact(summary), ensure_ascii=False, indent=2), encoding="utf-8")
    # Each trace ID is unique to this run and ticket; the summary maps tickets to IDs.
    print(f"Trace spans: {trace_path}")
    print(f"Run summary: {summary_path}")
    print(f"Requests completed: {summary['successful_pipeline_requests']}/{len(results)}")
    print(f"Combined pass rate: {summary['combined_pass_rate_percent']:.2f}%")


if __name__ == "__main__":
    main()
