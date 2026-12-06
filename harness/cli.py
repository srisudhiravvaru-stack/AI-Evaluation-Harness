from __future__ import annotations
import argparse, json
from pathlib import Path
from .config import ROOT, load_settings, load_tickets, load_prompt
from .runner import run_benchmark, resume_benchmark
from .calibration import export_calibration, calibrate
from .compare import compare_runs
from .datasets import promote_reviewed_failures, sync_golden_jsonl
from .failure_analysis import write_failure_taxonomy
from .report import _read_jsonl


def _latest_run() -> Path:
    runs=sorted((ROOT/"results").glob("run_*"))
    if not runs: raise FileNotFoundError("No benchmark run is available yet.")
    return runs[-1]


def _resolve_run(value: str | None) -> Path:
    if not value or value.lower()=="latest": return _latest_run()
    path=Path(value).expanduser().resolve()
    if not path.is_dir(): raise FileNotFoundError(f"Run directory not found: {path}")
    return path


def self_check() -> None:
    tickets=load_tickets(); policy=json.loads((ROOT/"config"/"evaluation_policy.json").read_text(encoding="utf-8"))
    prompt,_=load_prompt()
    types={k:sum(t["type"]==k for t in tickets) for k in sorted({t["type"] for t in tickets})}
    kinds={k:sum(t["case_kind"]==k for t in tickets) for k in sorted({t["case_kind"] for t in tickets})}
    if len(prompt)<300: raise ValueError("Module 2 prompt is too short.")
    if any(not t.get("correct_answer") for t in tickets): raise ValueError("A ticket has no gold answer.")
    release=json.loads((ROOT/"config"/"release_gate.json").read_text(encoding="utf-8"))
    print("SELF-CHECK PASSED (no API request sent)")
    print(f"Golden tickets: {len(tickets)} | Legacy types: {types} | Five case kinds: {kinds}")
    print(f"Prompt chars: {len(prompt)}")
    print(f"Policy: rule >= {policy['answer_pass_threshold']}/100, judge >= {policy['judge_pass_threshold']}/10, model >= {policy['model_pass_rate_threshold_percent']:.0f}%, critical failures = {policy['critical_failures_allowed']}")
    print(f"Release gate version: {release['version']} | Required trials: {policy['minimum_runs_per_ticket']}")
    print("AI judge must be a third independent model ID, not either candidate.")


def main() -> None:
    p=argparse.ArgumentParser(prog="prompt-eval",description="Evaluate Module 2 prompts using the Evals & AI Testing workflow.")
    sub=p.add_subparsers(dest="command",required=True)
    rp=sub.add_parser("run",help="Run golden and regression tasks on both models."); rp.add_argument("--runs",type=int,default=3)
    rs=sub.add_parser("resume",help="Retry failed candidate/judge attempts in an existing run; retain completed work.")
    rs.add_argument("--run-dir",required=True,help="Existing results/run_... folder to resume")
    ep=sub.add_parser("export-calibration",help="Export exactly 25 answers for independent human marking."); ep.add_argument("--count",type=int,default=25)
    sub.add_parser("calibrate",help="Compare the AI judge with 25 human marks (includes TPR and TNR).")
    sub.add_parser("self-check",help="Validate project without API calls.")
    sub.add_parser("show-policy",help="Print pre-registered answer pass policy.")
    cp=sub.add_parser("compare",help="Compare baseline and candidate run folders question-by-question.")
    cp.add_argument("--baseline",required=True,help="Baseline run folder path")
    cp.add_argument("--candidate",default="latest",help="Candidate run folder path (default: latest)")
    cp.add_argument("--model-key",default="model_a",choices=["model_a","model_b"])
    sp=sub.add_parser("summarize-failures",help="Summarize manually coded failure categories.")
    sp.add_argument("--run-dir",default="latest")
    pr=sub.add_parser("promote-regressions",help="Promote failure-review rows marked yes to the regression suite.")
    pr.add_argument("--run-dir",default="latest")
    sub.add_parser("sync-datasets",help="Regenerate golden.jsonl from canonical data/tickets.json.")
    args=p.parse_args()
    if args.command=="run": run_benchmark(args.runs)
    elif args.command=="resume": resume_benchmark(_resolve_run(args.run_dir))
    elif args.command=="export-calibration": export_calibration(args.count)
    elif args.command=="calibrate": calibrate()
    elif args.command=="self-check": self_check()
    elif args.command=="show-policy": print(json.dumps(load_settings()["policy"],indent=2))
    elif args.command=="compare":
        out=compare_runs(_resolve_run(args.baseline),_resolve_run(args.candidate),args.model_key)
        print(f"Comparison report: {out}")
    elif args.command=="summarize-failures":
        out=write_failure_taxonomy(_resolve_run(args.run_dir)); print(f"Failure taxonomy: {out}")
    elif args.command=="promote-regressions":
        path,count=promote_reviewed_failures(_resolve_run(args.run_dir))
        print(f"Promoted {count} reviewed ticket(s) to {path}")
    elif args.command=="sync-datasets":
        print(f"Golden dataset regenerated: {sync_golden_jsonl()}")

if __name__=="__main__": main()
