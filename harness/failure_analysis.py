from __future__ import annotations
import csv
from pathlib import Path
from .report import _read_jsonl

FIELDS = ["run_id", "dataset", "ticket_id", "question_type", "case_kind", "topic", "model_label", "run_index",
          "ticket", "candidate_answer", "rule_score", "judge_score", "rule_feedback", "judge_feedback",
          "open_code_note", "mistake_type", "severity", "proposed_fix", "promote_to_regression"]


def export_failure_review(run_dir: Path) -> Path:
    records = _read_jsonl(run_dir / "outputs.jsonl")
    failures = [r for r in records if r.get("status") != "generated" or not r.get("combined_pass")]
    out = run_dir / "failure_review.csv"
    with out.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        for r in failures:
            writer.writerow({
                "run_id": r.get("run_id"), "dataset": r.get("dataset", "golden"), "ticket_id": r.get("ticket_id"),
                "question_type": r.get("type"), "case_kind": r.get("case_kind"), "topic": r.get("topic"),
                "model_label": r.get("model_label"), "run_index": r.get("run_index"), "ticket": r.get("question"),
                "candidate_answer": r.get("answer", ""), "rule_score": r.get("rule_grade", {}).get("score", ""),
                "judge_score": r.get("ai_judge", {}).get("score", ""),
                "rule_feedback": "; ".join(r.get("rule_grade", {}).get("required_missing", []) +
                    r.get("rule_grade", {}).get("prohibited_matches", []) + r.get("rule_grade", {}).get("critical_matches", [])),
                "judge_feedback": r.get("ai_judge", {}).get("feedback", r.get("judge_error", "")),
                "open_code_note": "", "mistake_type": "", "severity": "", "proposed_fix": "", "promote_to_regression": ""
            })
    return out


def write_failure_taxonomy(run_dir: Path) -> Path:
    path = run_dir / "failure_review.csv"
    if not path.exists():
        raise FileNotFoundError("failure_review.csv not found. Run the benchmark or export failure review first.")
    with path.open(newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    counts = {}
    for row in rows:
        key = (row.get("mistake_type") or "").strip()
        if key:
            counts[key] = counts.get(key, 0) + 1
    out = run_dir / "failure_taxonomy.md"
    lines = ["# Failure taxonomy", "", "Mistake notes are open-coded first, then grouped into axial categories.",
             "Fill `open_code_note`, `mistake_type`, `severity`, and `proposed_fix` in `failure_review.csv`, then run `summarize-failures` again.", "", "## Grouped counts", ""]
    if counts:
        lines.extend(f"- **{count}** — {name}" for name, count in sorted(counts.items(), key=lambda x: (-x[1], x[0])))
    else:
        lines.append("- No manually coded mistake types yet.")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out
