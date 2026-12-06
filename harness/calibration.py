from __future__ import annotations
import csv, json
from pathlib import Path
from statistics import mean
from .config import ROOT, load_settings
from .report import _read_jsonl

def export_calibration(count: int = 25) -> Path:
    if count != 25: raise ValueError("The protocol is fixed at exactly 25 human-marked answers.")
    runs=sorted((ROOT/"results").glob("run_*"))
    if not runs: raise FileNotFoundError("Run the benchmark first.")
    latest=runs[-1]; records=_read_jsonl(latest/"outputs.jsonl")
    selected=[]
    # Select exactly the declared type quotas. Alternate model A/B and prefer
    # distinct ticket IDs, then use a second model output for the fifth/sixth
    # edge rows where that category has fewer than six distinct tickets.
    quotas={"normal":7,"decoy":5,"adversarial":7,"edge_case":6}
    for typ,quota in quotas.items():
        candidates=[r for r in records if r.get("type")==typ and r.get("status")=="generated" and "ai_judge" in r]
        candidates.sort(key=lambda r:(r["ticket_id"],r["model_key"],r["run_index"]))
        chosen=[]
        used=set()
        model_order=["model_a","model_b"]
        turn=0
        while len(chosen)<quota:
            preferred=model_order[turn%2]
            candidate=next((r for r in candidates if r["model_key"]==preferred and
                (r["ticket_id"],r["model_key"]) not in used and
                not any(x["ticket_id"]==r["ticket_id"] for x in chosen)),None)
            if candidate is None:
                candidate=next((r for r in candidates if (r["ticket_id"],r["model_key"]) not in used),None)
            if candidate is None:
                break
            chosen.append(candidate); used.add((candidate["ticket_id"],candidate["model_key"]))
            turn+=1
        if len(chosen)<quota:
            raise ValueError(f"Need {quota} judge-scored answers for type {typ}; found {len(chosen)}. Re-run evaluation if provider errors reduced the sample.")
        selected.extend(chosen)
    if len(selected)!=25: raise ValueError(f"Calibration selection must contain exactly 25 answers; found {len(selected)}.")
    out=ROOT/"results"/"calibration_review.csv"
    fields=["ticket_id","question_type","case_kind","module_topic","model_label","model_id","run_index","ticket","candidate_answer","ai_judge_score","ai_judge_pass","rule_score","human_score_0_10","human_pass_override","human_notes"]
    with out.open("w",newline="",encoding="utf-8-sig") as handle:
        writer=csv.DictWriter(handle,fieldnames=fields); writer.writeheader()
        for r in selected:
            writer.writerow({"ticket_id":r["ticket_id"],"question_type":r["type"],"case_kind":r.get("case_kind",r["type"]),"module_topic":r.get("topic",""),
              "model_label":r["model_label"],"model_id":r["model"],"run_index":r["run_index"],"ticket":r["question"],
              "candidate_answer":r.get("answer",""),"ai_judge_score":r["ai_judge"]["score"],
              "ai_judge_pass":int(bool(r["ai_judge"]["pass"])),"rule_score":r.get("rule_grade",{}).get("score",""),
              "human_score_0_10":"","human_pass_override":"","human_notes":""})
    print(f"Created {out} with exactly 25 sampled answers (7 normal, 5 decoy, 7 adversarial, 6 edge; balanced across models where possible).")
    print("Independently score every answer from 0-10 in human_score_0_10. Optional: set human_pass_override to 1 or 0 when policy-based pass differs from your qualitative mark.")
    return out

def calibrate() -> Path:
    settings=load_settings(); threshold=float(settings["policy"]["judge_pass_threshold"])
    path=ROOT/"results"/"calibration_review.csv"
    if not path.exists(): raise FileNotFoundError("Run export-calibration first.")
    with path.open(newline="",encoding="utf-8-sig") as f: rows=list(csv.DictReader(f))
    if len(rows)!=25: raise ValueError(f"Exactly 25 rows required; found {len(rows)}.")
    h_scores=[]; j_scores=[]; h_labels=[]; j_labels=[]
    for i,row in enumerate(rows,1):
        raw=(row.get("human_score_0_10") or "").strip()
        if not raw: raise ValueError(f"Row {i} has no human_score_0_10.")
        score=float(raw)
        if not 0<=score<=10: raise ValueError(f"Row {i} human score must be 0-10.")
        override=(row.get("human_pass_override") or "").strip().lower()
        human_pass=(override in {"1","true","yes"}) if override else score>=threshold
        h_scores.append(score); j_scores.append(float(row["ai_judge_score"]))
        h_labels.append(human_pass); j_labels.append(str(row["ai_judge_pass"]).lower() in {"1","true","yes"})
    tp=sum(a and h for a,h in zip(j_labels,h_labels)); tn=sum((not a) and (not h) for a,h in zip(j_labels,h_labels))
    fp=sum(a and (not h) for a,h in zip(j_labels,h_labels)); fn=sum((not a) and h for a,h in zip(j_labels,h_labels))
    accuracy=(tp+tn)/25; precision=tp/(tp+fp) if tp+fp else 0; recall=tp/(tp+fn) if tp+fn else 0
    tnr=tn/(tn+fp) if tn+fp else 0
    f1=2*precision*recall/(precision+recall) if precision+recall else 0; mae=mean(abs(a-h) for a,h in zip(j_scores,h_scores))
    summary={"sample_size":25,"pass_threshold":threshold,"pass_fail_accuracy":round(accuracy,4),
      "precision":round(precision,4),"recall":round(recall,4),"tpr":round(recall,4),"tnr":round(tnr,4),
      "f1":round(f1,4),"score_mae":round(mae,3),
      "confusion_matrix":{"true_positive":tp,"true_negative":tn,"false_positive":fp,"false_negative":fn},
      "interpretation":"Acceptable on this small sample; continue checking disagreements." if accuracy>=0.8 and mae<=1.5 and recall>=0.9 and tnr>=0.9 else "Weak on this sample; inspect false positives/negatives and revise the rubric before relying on the judge."}
    out_json=ROOT/"results"/"calibration_summary.json"; out_json.write_text(json.dumps(summary,indent=2),encoding="utf-8")
    out_md=ROOT/"results"/"calibration_report.md"
    out_md.write_text(f"# AI Judge Calibration Report\n\n- Human-marked sample: **25**\n- Pass threshold: **{threshold:.1f}/10**\n- Pass/fail agreement: **{accuracy*100:.1f}%**\n- Precision: **{precision*100:.1f}%**\n- TPR / human-pass recall: **{recall*100:.1f}%**\n- TNR / human-fail detection: **{tnr*100:.1f}%**\n- F1: **{f1:.3f}**\n- Mean absolute score error: **{mae:.2f}/10**\n\nConfusion matrix: TP={tp}, TN={tn}, FP={fp}, FN={fn}.\n\n**Interpretation:** {summary['interpretation']}\n\nThis calibration is a 25-answer diagnostic, not proof of judge reliability. Inspect all false positives and false negatives; do not rely on overall agreement alone.\n",encoding="utf-8")
    print(f"Calibration report written: {out_md}"); print(f"Pass/fail accuracy {accuracy*100:.1f}% | score MAE {mae:.2f}/10")
    return out_md
