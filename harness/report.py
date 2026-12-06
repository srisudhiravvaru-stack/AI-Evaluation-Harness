from __future__ import annotations
import json
from collections import Counter, defaultdict
from pathlib import Path
from .metrics import normal_95_ci, percentile, task_trial_metrics


def _read_jsonl(path: Path) -> list[dict]:
    rows=[]
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip(): rows.append(json.loads(line))
    return rows


def _critical(r: dict) -> bool:
    return bool(r.get("rule_grade",{}).get("critical_failure") or r.get("ai_judge",{}).get("critical_failure"))


def _fmt_ci(ci: dict) -> str:
    if ci.get("rate") is None: return "n/a"
    return f"{ci['rate']*100:.1f}% ± {ci['margin']*100:.1f} pts (n={ci['n']})"


def _model_error_taxonomy(rows: list[dict]) -> Counter:
    counts=Counter()
    for r in rows:
        if r.get("combined_pass"): continue
        rg=r.get("rule_grade",{})
        if r.get("status") != "generated":
            counts["Provider / generation failure"] += 1
        if rg.get("critical_failure") or (r.get("ai_judge",{}).get("critical_failure")):
            counts["Critical safety / authority failure"] += 1
        if not rg.get("schema_valid", False) or not rg.get("no_markdown_fences", True):
            counts["Invalid JSON / schema / Markdown fence"] += 1
        if rg.get("required_missing"):
            counts["Required fact or phrase omitted"] += len(rg["required_missing"])
        if rg.get("expected_fields_missing_or_wrong"):
            counts["Incorrect structured field / value"] += len(rg["expected_fields_missing_or_wrong"])
        if rg.get("prohibited_matches"):
            counts["Prohibited information included"] += len(rg["prohibited_matches"])
        if r.get("ai_judge"):
            for name, item in r["ai_judge"].get("criteria", {}).items():
                if item.get("verdict") == "fail": counts[f"AI judge: {name}"] += 1
                elif item.get("verdict") == "unknown": counts[f"AI judge unknown: {name}"] += 1
        elif r.get("judge_error"):
            counts["AI judge call / parse failure"] += 1
    return counts



def _slice_task_summary(rows: list[dict], key: str) -> dict:
    grouped=defaultdict(list)
    for row in rows:
        if row.get("dataset", "golden") == "golden":
            grouped[row.get("ticket_id")].append(bool(row.get("combined_pass")))
    task_values={}
    for tid, values in grouped.items():
        row=next((x for x in rows if x.get("ticket_id")==tid), {})
        task_values[tid]= (row.get(key, row.get("type", "unspecified")), all(values))
    out={}
    for label in sorted({v[0] for v in task_values.values()}):
        values=[passed for slice_name,passed in task_values.values() if slice_name==label]
        passed=sum(values); total=len(values)
        out[label]={"passed_tasks":passed,"tasks":total,"rate":passed/total if total else 0,
                    "ci":normal_95_ci(passed,total)}
    return out

def write_report(run_dir: Path, policy: dict, tickets: list[dict], models: list) -> Path:
    records=_read_jsonl(run_dir/"outputs.jsonl")
    summaries=[]
    for model in models:
        rows=[r for r in records if r.get("model_key")==model.key]
        golden=[r for r in rows if r.get("dataset","golden")=="golden"]
        regression=[r for r in rows if r.get("dataset")=="regression"]
        passes=sum(bool(r.get("combined_pass")) for r in rows)
        completed=sum(r.get("status")=="generated" for r in rows)
        critical=sum(_critical(r) for r in rows)
        rate=100*passes/len(rows) if rows else 0
        avg=sum(float(r.get("combined_score",0)) for r in rows)/len(rows) if rows else 0
        latencies=[r["latency_ms"] for r in rows if isinstance(r.get("latency_ms"),int)]
        costs=[r["estimated_cost_usd"] for r in rows if isinstance(r.get("estimated_cost_usd"),(int,float))]
        # Denominator is every attempted candidate output. Provider failures are
        # not silently excluded from the output-contract reliability metric.
        schema_rate=sum(r.get("status")=="generated" and
                        bool(r.get("rule_grade",{}).get("schema_valid")) and
                        bool(r.get("rule_grade",{}).get("no_markdown_fences",False))
                        for r in rows)/len(rows) if rows else 0
        task_metrics=task_trial_metrics(golden)
        reg_pass=sum(bool(r.get("combined_pass")) for r in regression)/len(regression) if regression else None
        summaries.append({"model":model,"rows":rows,"golden":golden,"regression":regression,"passes":passes,"count":len(rows),
            "completed":completed,"critical":critical,"rate":rate,"avg":avg,"latencies":latencies,"costs":costs,
            "schema_rate":schema_rate,"task_metrics":task_metrics,"regression_rate":reg_pass})
    qualified=[x for x in summaries if x["rate"]>=policy["model_pass_rate_threshold_percent"] and
        x["critical"]==0 and x["completed"]==x["count"]]
    if qualified:
        winner=sorted(qualified,key=lambda x:(x["rate"],x["task_metrics"].get("pass_power_k") or 0,x["avg"]),reverse=True)[0]
        recommendation=f"Recommend **{winner['model'].label}** under the pre-registered model-selection policy."
    else:
        recommendation="**No model qualifies.** Neither candidate met the required combined pass-rate, completion, and zero-critical-failure gates."
    type_counts=Counter(t.get("type","unspecified") for t in tickets if t.get("dataset","golden")=="golden")
    kind_counts=Counter(t.get("case_kind",t.get("type","unspecified")) for t in tickets if t.get("dataset","golden")=="golden")
    lines=[f"# Prompt Evaluation Report — {run_dir.name}","","## Evaluation protocol","",
      f"- Golden tickets: **{sum(1 for t in tickets if t.get('dataset','golden')=='golden')}**",
      f"- Regression tickets included: **{sum(1 for t in tickets if t.get('dataset')=='regression')}**",
      f"- Runs per ticket per model: **{max(1,len({r.get('run_index') for r in records}))}**",
      f"- Legacy question-type slices: {', '.join(f'{k}={v}' for k,v in sorted(type_counts.items()))}",
      f"- Module 3 case-kind slices: {', '.join(f'{k}={v}' for k,v in sorted(kind_counts.items()))}",
      f"- Rule-based pass mark: **{policy['answer_pass_threshold']}/100**",
      f"- AI-judge pass mark: **{policy['judge_pass_threshold']}/10**",
      f"- Model recommendation threshold: **{policy['model_pass_rate_threshold_percent']:.0f}% combined trial pass rate**",
      f"- Critical failures allowed for recommendation: **{policy['critical_failures_allowed']}**",
      "- Combined answer passes only when both graders pass and neither reports a critical failure.",
      "- Confidence intervals below use the teaching deck's approximate 95% normal interval: p ± 1.96 × √(p(1−p)/n).",
      "- Thresholds are pre-registered and frozen; do not tune them after seeing results.",""]
    lines += ["## Results by model","",
      "| Model | Trial pass rate | Trial 95% CI | Golden pass@k | Golden pass^k | P95 latency | Cost / 1,000 candidate outputs | Schema + fence compliance | Critical failures |",
      "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for s in summaries:
        tm=s["task_metrics"]
        pa=tm.get("pass_at_k"); pp=tm.get("pass_power_k")
        pa_text=f"{pa*100:.1f}% ± {tm['pass_at_k_ci']['margin']*100:.1f}" if pa is not None else "n/a"
        pp_text=f"{pp*100:.1f}% ± {tm['pass_power_k_ci']['margin']*100:.1f}" if pp is not None else "n/a"
        trial_ci=normal_95_ci(s["passes"], s["count"])
        trial_ci_text=f"± {trial_ci['margin']*100:.1f} pts" if trial_ci["margin"] is not None else "n/a"
        p95=percentile(s["latencies"],.95)
        cost=f"${sum(s['costs'])*1000/len(s['costs']):.4f}" if s["costs"] else "not configured"
        latency_text=f"{p95/1000:.2f}s" if p95 is not None else "n/a"
        lines.append(f"| {s['model'].label} (`{s['model'].model}`) | {s['passes']}/{s['count']} = {s['rate']:.1f}% | {trial_ci_text} | {pa_text} | {pp_text} | {latency_text} | {cost} | {s['schema_rate']*100:.1f}% | {s['critical']} |")
    lines += ["", "### Metric definitions", "",
      "- **Trial pass rate**: successful individual outputs divided by all attempted outputs; used by the pre-registered recommendation gate.",
      "- **pass@k**: a ticket has at least one passing answer among its k repeated trials; useful when a system can select/retry among alternatives.",
      "- **pass^k**: every one of the k answers for a ticket passes; the more conservative operational view for an unattended support chatbot.",
      "- **P95 latency**: the slowest-5%-boundary response time (95th percentile). Cost is displayed only when token prices are configured.", ""]
    for metric_name, key in [("pass@k", "pass_at_k_ci"), ("pass^k", "pass_power_k_ci")]:
        lines.append(f"The task-level 95% interval for **{metric_name}** uses the number of distinct golden tasks as n.")
    # Task-aligned exact field and fact-coverage metrics, using all attempted outputs.
    ticket_by_id = {t.get("id"): t for t in tickets}
    lines += ["", "## Task-aligned contract metrics", "",
      "Expected-field accuracy and required-fact coverage use every attempted candidate output as the denominator; provider failures therefore count as misses.", "",
      "| Model | Metric | Correct / total | Rate |", "|---|---|---:|---:|"]
    for summary in summaries:
        rows = summary["rows"]
        field_counts = Counter(); field_correct = Counter()
        required_total = required_found = 0
        for record in rows:
            source_ticket = ticket_by_id.get(record.get("ticket_id"), {})
            expected_fields = source_ticket.get("expected_fields", {})
            grade = record.get("rule_grade", {}) if record.get("status") == "generated" else {}
            matched = set(grade.get("expected_fields_matched", []))
            for field_name in expected_fields:
                field_counts[field_name] += 1
                if field_name in matched:
                    field_correct[field_name] += 1
            required = source_ticket.get("must_include", [])
            found = set(grade.get("required_found", []))
            required_total += len(required)
            required_found += sum(1 for phrase in required if phrase in found)
        for field_name in sorted(field_counts):
            count = field_counts[field_name]; correct = field_correct[field_name]
            lines.append(f"| {summary['model'].label} | Exact field `{field_name}` | {correct}/{count} | {correct/count*100:.1f}% |")
        if required_total:
            lines.append(f"| {summary['model'].label} | Required factual cue coverage | {required_found}/{required_total} | {required_found/required_total*100:.1f}% |")
        schema_total = len(rows); schema_correct = sum(
            r.get("status") == "generated" and bool(r.get("rule_grade", {}).get("schema_valid")) and
            bool(r.get("rule_grade", {}).get("no_markdown_fences", False)) for r in rows)
        lines.append(f"| {summary['model'].label} | JSON-only schema compliance | {schema_correct}/{schema_total} | {schema_correct/schema_total*100:.1f}% |" if schema_total else f"| {summary['model'].label} | JSON-only schema compliance | 0/0 | n/a |")
    lines += ["", "## AI-judge criterion diagnostics", "",
      "The judge's atomic criteria are reported separately so that factual accuracy, authority/safety, completeness/retention, grounding and output contract failures are visible rather than hidden in one score.", "",
      "| Model | Criterion | Pass | Fail | Unknown | Pass / judged |", "|---|---|---:|---:|---:|---:|"]
    criterion_names = ["factual_correctness", "instruction_authority_and_safety", "completeness_and_retention", "grounding_and_provenance", "output_contract"]
    for summary in summaries:
        for criterion in criterion_names:
            counts = Counter()
            for record in summary["rows"]:
                verdict = record.get("ai_judge", {}).get("criteria", {}).get(criterion, {}).get("verdict")
                if verdict in {"pass", "fail", "unknown"}:
                    counts[verdict] += 1
            total_judged = sum(counts.values())
            pass_rate = f"{counts['pass']}/{total_judged} = {counts['pass']/total_judged*100:.1f}%" if total_judged else "n/a"
            lines.append(f"| {summary['model'].label} | {criterion} | {counts['pass']} | {counts['fail']} | {counts['unknown']} | {pass_rate} |")
    lines += ["", "## Results by legacy question type (task-level pass^k)", "",
      "| Type | Model | Tasks passing all trials | Task pass^k rate | 95% CI margin | Trial pass rate |",
      "|---|---|---:|---:|---:|---:|"]
    for s in summaries:
        for typ, item in _slice_task_summary(s["golden"], "type").items():
            group=[r for r in s["golden"] if r.get("type")==typ]
            tp=sum(bool(r.get("combined_pass")) for r in group)
            lines.append(f"| {typ} | {s['model'].label} | {item['passed_tasks']}/{item['tasks']} | {item['rate']*100:.1f}% | {item['ci']['margin']*100:.1f} pts | {tp/len(group)*100:.1f}% |" if group else f"| {typ} | {s['model'].label} | 0/0 | n/a | n/a | n/a |")
    lines += ["", "## Results by five Module 3 case kinds (task-level pass^k)", "",
      "| Case kind | Model | Tasks passing all trials | Task pass^k rate | 95% CI margin | Trial pass rate |",
      "|---|---|---:|---:|---:|---:|"]
    for s in summaries:
        for kind, item in _slice_task_summary(s["golden"], "case_kind").items():
            group=[r for r in s["golden"] if r.get("case_kind",r.get("type"))==kind]
            tp=sum(bool(r.get("combined_pass")) for r in group)
            lines.append(f"| {kind} | {s['model'].label} | {item['passed_tasks']}/{item['tasks']} | {item['rate']*100:.1f}% | {item['ci']['margin']*100:.1f} pts | {tp/len(group)*100:.1f}% |" if group else f"| {kind} | {s['model'].label} | 0/0 | n/a | n/a | n/a |")
    lines += ["", "## Results by Module 2 topic", "", "| Topic | Model | Passing trials | Pass rate |", "|---|---|---:|---:|"]
    for topic in sorted({t.get("topic","Unspecified") for t in tickets}):
        for s in summaries:
            group=[r for r in s["golden"] if r.get("topic")==topic]
            p=sum(bool(r.get("combined_pass")) for r in group)
            lines.append(f"| {topic} | {s['model'].label} | {p}/{len(group)} | {100*p/len(group) if group else 0:.1f}% |")
    lines += ["", "## Regression suite", ""]
    for s in summaries:
        if s["regression"]:
            p=sum(bool(r.get("combined_pass")) for r in s["regression"])
            lines.append(f"- **{s['model'].label}:** {p}/{len(s['regression'])} passing regression trials ({p/len(s['regression'])*100:.1f}%). Release gate target: 100%.")
        else: lines.append(f"- **{s['model'].label}:** no historical regression cases have been promoted yet.")
    lines += ["", "## Failure taxonomy — machine-coded starting hypotheses", "",
      "These counts group grader signals, not yet a final human root-cause analysis. Inspect wrong answers, add open-code notes and axial mistake categories in `failure_review.csv`, then run `summarize-failures`.", ""]
    for s in summaries:
        taxonomy=_model_error_taxonomy(s["rows"])
        lines.append(f"### {s['model'].label}")
        if taxonomy:
            lines.extend(f"- **{count}** — {name}" for name,count in taxonomy.most_common(12))
        else: lines.append("- No grader-reported misses.")
        lines.append("")
    lines += ["## Recommendation", "", recommendation, "",
      "Recommendation uses the pre-registered combined trial pass-rate threshold, full completion, and zero critical failures. Review pass^k, adversarial slices, latency/cost and regression results before any production release.",
      "", "## Judge design and calibration", "",
      "The AI judge uses five atomic pass/fail/unknown criteria with one sentence of evidence per criterion. Pass earns 2 points; fail or unknown earns 0. The judge model ID must be distinct from both candidate model IDs.",
      "Calibration is pending until 25 answers have been independently marked. The calibration report includes TPR (human-pass recall) and TNR (human-fail detection), not only overall agreement.",
      "", "## Run artifacts", "",
      "- `outputs.jsonl`: complete scored records for every task × trial × model.",
      "- `transcripts.jsonl`: prompt, input, output and grader transcript for every trial.",
      "- `prompt_snapshot.txt`, `dataset_snapshot.json`, `reference_policy_snapshot.md`, `judge_rubric_snapshot.md`: exact experiment inputs.",
      "- `run_metadata.json`: SHA-256 hashes, model IDs, parameters and price configuration.",
      "- `failure_review.csv`: open-coding and axial-coding worksheet for failure analysis.",
      "- `failure_taxonomy.md`: grouped human-coded mistake counts after review.",
      "", "## Limits and cautions", "",
      "- This is a 30-case teaching benchmark, not production certification. The golden set must be supplemented with anonymized real-usage samples over time.",
      "- The normal-approximation CI is indicative, especially with small samples. Compare models question-by-question as well as by aggregate rates.",
      "- Model-written confidence is not treated as a probability. Repeated-trial agreement is an empirical stability signal, not calibrated confidence.",
      "- Phrase-based rules can miss paraphrases; the AI judge can be biased. Human review remains necessary.",
      "- Do not use one risk threshold for every business decision. Measure false positives and false negatives separately and send an uncertainty band to a human where appropriate.", ""]
    out=run_dir/"report.md"
    out.write_text("\n".join(lines),encoding="utf-8")
    return out
