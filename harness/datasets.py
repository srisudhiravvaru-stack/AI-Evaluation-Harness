from __future__ import annotations
import json
from pathlib import Path
from .config import ROOT, load_tickets


def load_regression_tickets() -> list[dict]:
    path = ROOT / "datasets" / "regression.jsonl"
    if not path.exists():
        return []
    rows=[]
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            item=json.loads(line)
            item["dataset"]="regression"
            rows.append(item)
    return rows


def sync_golden_jsonl() -> Path:
    out=ROOT/"datasets"/"golden.jsonl"
    with out.open("w",encoding="utf-8") as f:
        for item in load_tickets():
            row={**item,"input":item["ticket"],"expected":item["correct_answer"],
                 "slice":item["case_kind"],"dataset":"golden"}
            f.write(json.dumps(row,ensure_ascii=False)+"\n")
    return out


def promote_reviewed_failures(run_dir: Path) -> tuple[Path, int]:
    import csv
    review=run_dir/"failure_review.csv"
    if not review.exists():
        raise FileNotFoundError(f"No failure review sheet found at {review}")
    with review.open(newline="",encoding="utf-8-sig") as f:
        rows=list(csv.DictReader(f))
    approved={r.get("ticket_id") for r in rows if (r.get("promote_to_regression") or "").strip().lower() in {"yes","y","1","true"}}
    if not approved:
        return ROOT/"datasets"/"regression.jsonl", 0
    canonical={t["id"]:t for t in load_tickets()}
    existing=load_regression_tickets()
    known={x["id"] for x in existing}
    added=0
    path=ROOT/"datasets"/"regression.jsonl"
    with path.open("a",encoding="utf-8") as f:
        for tid in sorted(approved):
            if tid in canonical and tid not in known:
                item={**canonical[tid],"input":canonical[tid]["ticket"],"expected":canonical[tid]["correct_answer"],
                      "slice":canonical[tid]["case_kind"],"dataset":"regression","promoted_from_run":run_dir.name}
                f.write(json.dumps(item,ensure_ascii=False)+"\n")
                known.add(tid); added+=1
    return path, added
