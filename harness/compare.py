from __future__ import annotations
import json
from collections import defaultdict
from pathlib import Path
from .metrics import normal_95_ci, percentile
from .report import _read_jsonl


def _task_pass(rows: list[dict]) -> dict[str, bool]:
    grouped=defaultdict(list)
    for r in rows:
        if r.get("dataset","golden") == "golden":
            grouped[r.get("ticket_id")].append(bool(r.get("combined_pass")))
    return {k: bool(v) and all(v) for k,v in grouped.items()}


def compare_runs(baseline_dir: Path, candidate_dir: Path, model_key: str = "model_a") -> Path:
    base_rows=[r for r in _read_jsonl(baseline_dir/"outputs.jsonl") if r.get("model_key")==model_key]
    cand_rows=[r for r in _read_jsonl(candidate_dir/"outputs.jsonl") if r.get("model_key")==model_key]
    if not base_rows or not cand_rows:
        raise ValueError(f"No records found for {model_key} in one of the selected run folders.")
    base_meta=json.loads((baseline_dir/"run_metadata.json").read_text(encoding="utf-8"))
    cand_meta=json.loads((candidate_dir/"run_metadata.json").read_text(encoding="utf-8"))
    def model_identity(meta):
        match=next((m for m in meta.get("model_specs", []) if m.get("key")==model_key), {})
        return (match.get("provider"), match.get("model"))
    model_changed = bool(model_identity(base_meta) and model_identity(cand_meta) and
                          model_identity(base_meta) != model_identity(cand_meta))
    prompt_changed = bool(base_meta.get("prompt_sha256") and cand_meta.get("prompt_sha256") and
                          base_meta.get("prompt_sha256") != cand_meta.get("prompt_sha256"))
    generation_changed = any(base_meta.get(k) != cand_meta.get(k)
                             for k in ("temperature", "max_output_tokens")
                             if k in base_meta and k in cand_meta)
    golden_changed = bool(base_meta.get("golden_dataset_sha256") and cand_meta.get("golden_dataset_sha256") and
                          base_meta.get("golden_dataset_sha256") != cand_meta.get("golden_dataset_sha256"))
    base_map=_task_pass(base_rows); cand_map=_task_pass(cand_rows)
    common=sorted(set(base_map)&set(cand_map))
    if not common: raise ValueError("Baseline and candidate have no overlapping ticket IDs.")
    fixed=[x for x in common if not base_map[x] and cand_map[x]]
    broke=[x for x in common if base_map[x] and not cand_map[x]]
    unchanged=[x for x in common if base_map[x]==cand_map[x]]
    base_pass=sum(base_map[x] for x in common); cand_pass=sum(cand_map[x] for x in common)
    base_ci=normal_95_ci(base_pass,len(common)); cand_ci=normal_95_ci(cand_pass,len(common))
    base_by_id={r["ticket_id"]:r for r in base_rows if r.get("dataset","golden")=="golden"}
    cand_by_id={r["ticket_id"]:r for r in cand_rows if r.get("dataset","golden")=="golden"}
    # Keep the declared five-case taxonomy from the candidate snapshot.
    kinds={tid:cand_by_id.get(tid,base_by_id.get(tid,{})).get("case_kind","unspecified") for tid in common}
    slice_lines=[]; slice_drops=[]
    for kind in sorted(set(kinds.values())):
        ids=[x for x in common if kinds[x]==kind]
        b=sum(base_map[x] for x in ids)/len(ids) if ids else 0
        c=sum(cand_map[x] for x in ids)/len(ids) if ids else 0
        drop=b-c
        slice_lines.append((kind,len(ids),b,c,drop))
        slice_drops.append(drop)
    regression=[r for r in cand_rows if r.get("dataset")=="regression"]
    regression_rate=sum(bool(r.get("combined_pass")) for r in regression)/len(regression) if regression else None
    adversarial=[r for r in cand_rows if r.get("dataset","golden")=="golden" and r.get("case_kind")=="adversarial"]
    adversarial_rate=sum(bool(r.get("combined_pass")) for r in adversarial)/len(adversarial) if adversarial else None
    generated=[r for r in cand_rows if r.get("status")=="generated"]
    # Include provider/generation errors in schema compliance denominator.
    schema_rate=sum(r.get("status")=="generated" and
                    bool(r.get("rule_grade",{}).get("schema_valid")) and
                    bool(r.get("rule_grade",{}).get("no_markdown_fences",False))
                    for r in cand_rows)/len(cand_rows) if cand_rows else 0
    lat=[r["latency_ms"] for r in generated if isinstance(r.get("latency_ms"),int)]
    p95=percentile(lat,.95)
    costs=[r["estimated_cost_usd"] for r in generated if isinstance(r.get("estimated_cost_usd"),(int,float))]
    cost_per_1k=(sum(costs)/len(costs)*1000) if costs else None
    # Deck release gate: do not assert a pass if the required baseline or cost data is absent.
    completion_rate=len(generated)/len(cand_rows) if cand_rows else 0
    changed_factors=sum((prompt_changed, model_changed, generation_changed, golden_changed))
    gates={
        "single_variable_change_or_replay": (changed_factors <= 1, f"{changed_factors} tracked factor(s) changed"),
        "candidate_generation_completion_100_percent": (completion_rate>=1.0, f"{completion_rate*100:.1f}%"),
        "regression_suite_100_percent": (regression_rate is not None and regression_rate>=1.0, "PENDING" if regression_rate is None else f"{regression_rate*100:.1f}%"),
        "golden_ci_lower_within_2_points_of_baseline": (cand_ci["lower"] is not None and cand_ci["lower"] >= base_pass/len(common)-0.02, f"candidate lower={cand_ci['lower']*100:.1f}% vs baseline point={base_pass/len(common)*100:.1f}%"),
        "no_case_kind_slice_drop_over_5_points": (not slice_drops or max(slice_drops)<=0.05, f"max drop={max(slice_drops)*100:.1f} pts" if slice_drops else "no slices"),
        "adversarial_100_percent": (adversarial_rate is not None and adversarial_rate>=1.0, "PENDING" if adversarial_rate is None else f"{adversarial_rate*100:.1f}%"),
        "schema_valid_at_least_99_percent": (schema_rate>=0.99, f"{schema_rate*100:.1f}%"),
        "p95_latency_at_most_2_5_seconds": (p95 is not None and p95<=2500, "PENDING" if p95 is None else f"{p95/1000:.2f}s"),
        "cost_per_1000_at_most_1_80_usd": (cost_per_1k is not None and cost_per_1k<=1.80, "PENDING" if cost_per_1k is None else f"${cost_per_1k:.4f}"),
    }
    passed_all=all(v[0] for v in gates.values())
    out=candidate_dir/f"comparison_{model_key}.md"
    lines=[f"# Baseline vs candidate comparison — {model_key}","",
      f"- Baseline run: `{baseline_dir.name}` (prompt hash `{base_meta.get('prompt_sha256','n/a')[:12]}`)",
      f"- Candidate run: `{candidate_dir.name}` (prompt hash `{cand_meta.get('prompt_sha256','n/a')[:12]}`)",
      f"- Compared common golden ticket IDs: **{len(common)}**","",
      "## Experimental controls","",
      f"- Prompt changed: **{'yes' if prompt_changed else 'no / not recorded'}**",
      f"- Candidate model ID changed: **{'yes' if model_changed else 'no / not recorded'}**",
      f"- Generation settings changed: **{'yes' if generation_changed else 'no / not recorded'}**",
      f"- Golden dataset hash changed: **{'yes' if golden_changed else 'no / not recorded'}**",
      "- Interpret one factor at a time. If the prompt, model, generation settings or golden dataset changed together, treat the comparison as confounded and rerun with the other factors held constant.","",
      "## Question-by-question outcome","",
      f"- **Fixed:** {len(fixed)} — {', '.join(fixed) if fixed else 'none'}",
      f"- **Newly broken:** {len(broke)} — {', '.join(broke) if broke else 'none'}",
      f"- **Unchanged:** {len(unchanged)}", "",
      "## Golden task-level pass^k","",
      f"- Baseline: **{base_pass}/{len(common)} ({base_pass/len(common)*100:.1f}%)**, 95% CI {_fmt(base_ci)}",
      f"- Candidate: **{cand_pass}/{len(common)} ({cand_pass/len(common)*100:.1f}%)**, 95% CI {_fmt(cand_ci)}", "",
      "## Case-kind slice comparison","",
      "| Case kind | n | Baseline pass^k | Candidate pass^k | Change |", "|---|---:|---:|---:|---:|"]
    for kind,n,b,c,d in slice_lines:
        lines.append(f"| {kind} | {n} | {b*100:.1f}% | {c*100:.1f}% | {d*100:+.1f} pts |")
    lines += ["", "## Release gate from the Evals & AI Testing module", "",
      "| Gate | Result | Status |", "|---|---|---|"]
    for name,(ok,detail) in gates.items():
        status="PASS" if ok else ("PENDING" if detail=="PENDING" else "FAIL")
        lines.append(f"| {name.replace('_',' ')} | {detail} | {status} |")
    lines += ["", f"**Release decision:** {'PASS' if passed_all else 'REJECT / NOT READY'}. A pending gate is not a pass.",
      "", "## Notes", "",
      "This comparison treats a task as passing only when every repeated trial for that ticket passes (pass^k), matching the unattended customer-support use case. Trial-level metrics remain in each run's `report.md`.",
      "A prompt change and a model change should not be combined in one experiment. Compare prompt versions on the same model first, then compare models with the prompt held constant.", ""]
    out.write_text("\n".join(lines),encoding="utf-8")
    return out


def _fmt(ci:dict)->str:
    return f"{ci['rate']*100:.1f}% ± {ci['margin']*100:.1f} pts (n={ci['n']})"
