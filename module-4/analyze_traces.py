"""Rebuild every number in module-4/README.md from the saved trace files.

Nothing here calls a model or the network. It reads the JSONL spans and run summaries
written by run_module4.py and produces:

  * module-4/trace_report.md   - human-readable tables used by the README
  * module-4/trace_report.json - the same facts, machine-readable

What it checks (and reports as PASS/FAIL with --check):
  1. every run has >= 30 traces and every span carries the seven required fields
  2. every model/judge span has tokens and cost; every span has a latency
  3. each planted fault is visible at its first wrong span in the faulted run
     and is gone (or contained) at that same span in the fixed run
  4. the 10 trace-derived dataset rows point at real traces and their failure type
     agrees with what the trace evidence says
  5. no email / phone / card / API-key pattern survives in traces or dataset rows

Usage (from the repo root):
    python module-4/analyze_traces.py                       # latest complete 30-request faulted/fixed pair
    python module-4/analyze_traces.py --check               # same, exit 1 if any check fails
    python module-4/analyze_traces.py --dataset all --update-readme   # after the 40-case replay (step 4)
    python module-4/analyze_traces.py --faulted module-4/traces/<run>_faulted_summary.json \
                                      --fixed   module-4/traces/<run>_fixed_summary.json
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE4_DIR = Path(__file__).resolve().parent
TRACE_DIR = MODULE4_DIR / "traces"
REQUIRED_FIELDS = ("input", "output", "latency_ms", "tokens", "cost_usd", "error", "retries")
LLM_SPANS = ("model.candidate_generation", "grading.ai_judge")
ROOT_SPAN = "request.receive"
FAULT_SPAN = {"outdated_document": "retrieval.policy", "tool_timeout": "tool.order_lookup",
              "instruction_conflict": "prompt.assembly"}
FAULT_LABEL = {"outdated_document": "Ranking", "tool_timeout": "Tool", "instruction_conflict": "Prompt"}
TAXONOMY = ("Prompt", "Context", "Retrieval", "Ranking", "Tool", "State", "Routing", "Policy",
            "Model reasoning")

# Same patterns the tracer uses to redact; imported lazily so the module also loads stand-alone.
_PII = {
    "email": re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I),
    "card": re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)"),
    # international (+CC ...) or Indian mobile (10 digits starting 6-9, optional +91 and one space/dash split)
    "phone": re.compile(r"(?<![\w#])(?:\+\d{1,3}[ .-]?\(?\d{2,4}\)?[ .-]?\d{3,4}[ .-]?\d{3,6}|(?:\+?91[ -]?)?[6-9]\d{4}[ -]?\d{5})(?![\w])"),
    "api_key": re.compile(r"\b(?:sk-or-v1-|gsk_|AIza|nvapi-)[A-Za-z0-9_\-]{12,}\b"),
}


# ----------------------------------------------------------------------------- loading
def load_run(summary_path: Path) -> dict:
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    trace_file = ROOT / str(summary["trace_file"]).replace("\\", "/")
    if not trace_file.is_file():
        trace_file = summary_path.with_name(summary_path.name.replace("_summary.json", ".jsonl"))
    spans = [json.loads(line) for line in trace_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_trace: dict[str, list[dict]] = defaultdict(list)
    for span in spans:
        by_trace[span["trace_id"]].append(span)
    for rows in by_trace.values():
        rows.sort(key=lambda s: s.get("sequence", 0))
    return {"summary": summary, "spans": spans, "traces": dict(by_trace), "trace_file": trace_file}


def _is_complete(summary: dict) -> bool:
    return (summary.get("requests", 0) >= 30 and summary.get("successful_pipeline_requests") == summary.get("requests")
            and summary.get("candidate_or_judge_errors", 1) == 0)


def pick_pair(trace_dir: Path = TRACE_DIR, dataset: str = "original30") -> tuple[Path, Path]:
    """Latest complete faulted run of `dataset`, plus the first complete fixed run after it with the same model."""
    rows = []
    for path in sorted(trace_dir.glob("*_summary.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if _is_complete(data):
            rows.append((data["run_id"], data.get("phase"), data["model"]["model"], data.get("dataset", "original30"), path))
    faulted = [r for r in rows if r[1] == "faulted" and r[3] == dataset]
    if not faulted:
        raise SystemExit(f"No complete faulted run of dataset '{dataset}' found. "
                         f"Run run_module4.py --dataset {dataset} --phase faulted first.")
    for f in reversed(faulted):
        fixed = [r for r in rows if r[1] == "fixed" and r[2] == f[2] and r[3] == f[3] and r[0] > f[0]]
        if fixed:
            return f[4], fixed[0][4]
    raise SystemExit(f"No complete fixed run of dataset '{dataset}' follows a complete faulted run with the same model.")


# ----------------------------------------------------------------------------- statistics
def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))
    return ordered[rank - 1]


def span_stats(spans: list[dict]) -> dict[str, dict]:
    groups: dict[str, list[dict]] = defaultdict(list)
    for s in spans:
        groups[s["name"]].append(s)
    out = {}
    for name, rows in groups.items():
        lat = [float(r["latency_ms"]) for r in rows]
        out[name] = {
            "n": len(rows),
            "latency_p50_ms": round(percentile(lat, 50), 1),
            "latency_p95_ms": round(percentile(lat, 95), 1),
            "tokens_in": sum(r["tokens"]["input"] for r in rows),
            "tokens_out": sum(r["tokens"]["output"] for r in rows),
            "cost_usd": round(sum(r["cost_usd"] for r in rows), 6),
            "errors": sum(1 for r in rows if r.get("error")),
            "retries": sum(int(r.get("retries") or 0) for r in rows),
        }
    return out


def coverage(run: dict) -> dict:
    spans = run["spans"]
    missing = [(s["trace_id"], s["name"], k) for s in spans for k in REQUIRED_FIELDS if k not in s]
    empty_in = sum(1 for s in spans if s["input"] in (None, "", {}, []))
    empty_out = sum(1 for s in spans if s["output"] in (None, "", {}, []) and not s.get("error"))
    llm = [s for s in spans if s["name"] in LLM_SPANS]
    return {
        "traces": len(run["traces"]), "spans": len(spans),
        "spans_per_trace": sorted({len(v) for v in run["traces"].values()}),
        "missing_fields": missing, "empty_inputs": empty_in, "empty_outputs": empty_out,
        "llm_spans": len(llm),
        "llm_spans_with_tokens": sum(1 for s in llm if s["tokens"]["total"] > 0),
        "llm_spans_with_cost": sum(1 for s in llm if s["cost_usd"] > 0),
        "tokens_total": sum(s["tokens"]["total"] for s in spans),
        "cost_total_usd": round(sum(s["cost_usd"] for s in spans), 6),
        "errors": sum(1 for s in spans if s.get("error")),
        "retries": sum(int(s.get("retries") or 0) for s in spans),
        "trace_latency_p50_ms": round(percentile([s["latency_ms"] for s in spans if s["name"] == ROOT_SPAN], 50), 1),
        "trace_latency_p95_ms": round(percentile([s["latency_ms"] for s in spans if s["name"] == ROOT_SPAN], 95), 1),
    }


def _span(trace: list[dict], name: str) -> dict | None:
    return next((s for s in trace if s["name"] == name), None)


def outcomes(run: dict) -> dict[str, dict]:
    """ticket_id -> grading outcome, read from each trace's root span."""
    result = {}
    for trace_id, trace in run["traces"].items():
        root = _span(trace, ROOT_SPAN)
        out = (root or {}).get("output") or {}
        ticket_id = out.get("ticket_id") or trace_id.split(":")[-1]
        result[ticket_id] = {"trace_id": trace_id, "fault": out.get("fault_injected"),
                             "rule_score": out.get("rule_score"), "rule_pass": bool(out.get("rule_pass")),
                             "judge_score": out.get("judge_score"), "judge_pass": bool(out.get("judge_pass")),
                             "combined_pass": bool(out.get("combined_pass"))}
    return result


def score_block(rows: list[dict]) -> dict:
    n = len(rows)
    mean = lambda key: round(sum((r[key] or 0) for r in rows) / n, 2) if n else 0.0
    return {"n": n, "rule_pass": sum(r["rule_pass"] for r in rows), "judge_pass": sum(r["judge_pass"] for r in rows),
            "combined_pass": sum(r["combined_pass"] for r in rows), "mean_rule_score": mean("rule_score"),
            "mean_judge_score": mean("judge_score")}


# ----------------------------------------------------------------------------- diagnosis
def classify(trace: list[dict]) -> tuple[str, str | None, str]:
    """(failure_type, first_wrong_span, reason). Walks spans in order; stops at the first wrong one."""
    for span in trace:
        out = span.get("output") or {}
        if span["name"] == "retrieval.policy" and out.get("selection_defect"):
            doc = (out.get("selected_document") or {}).get("doc_id")
            found = [d for d in out.get("candidate_document_ids", []) if "archive" not in d]
            kind = "Ranking" if found else "Retrieval"
            return kind, span["name"], (f"selected {doc} ({out['selection_defect']}); "
                                        f"current document {'was' if found else 'was not'} among the candidates")
        if span["name"] == "tool.order_lookup" and (span.get("error") or span.get("status") == "ERROR"):
            return "Tool", span["name"], f"{span['error']} after {span['retries'] + 1} attempts"
        if span["name"] == "tool.order_lookup" and (span.get("attributes") or {}).get("order_id_validation") not in (
                None, "matched", "not_found", "skipped", "unavailable"):
            return "Tool", span["name"], "lookup returned a record that does not match the requested order"
        if span["name"] == "prompt.assembly" and str(out.get("conflict_state", "")).startswith("two_conflicting"):
            return "Prompt", span["name"], "two conflicting trusted instructions present in the system prompt"
    root = _span(trace, ROOT_SPAN)
    if root and not (root.get("output") or {}).get("combined_pass"):
        return ("Model reasoning", "model.candidate_generation",
                "router, retrieval, tool and prompt spans were correct; the model call dropped or mislabelled facts")
    return "none", None, "passed rule + judge gates"


def upstream_health(run: dict) -> dict:
    """Defect signals on the requests that had no planted fault: proves 'Model reasoning' is by elimination."""
    clean = {"requests": 0, "retrieval_defects": 0, "tool_errors": 0, "tool_mismatches": 0, "instruction_conflicts": 0}
    for ticket_id, info in outcomes(run).items():
        if info["fault"]:
            continue
        clean["requests"] += 1
        for span in run["traces"][info["trace_id"]]:
            out = span.get("output") or {}
            if span["name"] == "retrieval.policy" and out.get("selection_defect"):
                clean["retrieval_defects"] += 1
            if span["name"] == "tool.order_lookup":
                clean["tool_errors"] += int(bool(span.get("error")))
                clean["tool_mismatches"] += int((span.get("attributes") or {}).get("order_id_validation")
                                                not in (None, "matched", "not_found", "skipped"))
            if span["name"] == "prompt.assembly" and str(out.get("conflict_state", "")).startswith("two_conflicting"):
                clean["instruction_conflicts"] += 1
    return clean


def rule_failure_reasons(run: dict) -> dict:
    """Why the rule grader failed tickets (read from each grading.rule span)."""
    reasons = {"failed": 0, "required_phrase_missing": 0, "required_any_group_missing": 0, "structured_field_wrong": 0,
               "prohibited_phrase": 0}
    fields: dict[str, int] = defaultdict(int)
    missing: dict[str, int] = defaultdict(int)
    for s in run["spans"]:
        if s["name"] != "grading.rule" or s["output"].get("pass"):
            continue
        o = s["output"]
        reasons["failed"] += 1
        reasons["required_phrase_missing"] += int(bool(o.get("required_missing")))
        reasons["required_any_group_missing"] += int(bool(o.get("required_any_missing")))
        reasons["structured_field_wrong"] += int(bool(o.get("expected_fields_missing_or_wrong")))
        reasons["prohibited_phrase"] += int(bool(o.get("prohibited_matches")))
        for bad in o.get("expected_fields_missing_or_wrong", []):
            fields[bad["field"]] += 1
        for phrase in o.get("required_missing", []):
            missing[phrase] += 1
    return {**reasons, "fields": dict(fields), "top_missing_phrases": sorted(missing.items(), key=lambda kv: -kv[1])[:5]}


def fix_verified(fault: str, fixed_trace: list[dict]) -> tuple[bool, str]:
    if fault == "outdated_document":
        out = (_span(fixed_trace, "retrieval.policy") or {}).get("output") or {}
        doc = out.get("selected_document") or {}
        return (doc.get("status") == "current" and not out.get("selection_defect"),
                f"selected {doc.get('doc_id')} status={doc.get('status')}")
    if fault == "tool_timeout":
        out = (_span(fixed_trace, "context.authority_check") or {}).get("output") or {}
        fallback = (out.get("tool_context") or {}).get("safe_fallback")
        return bool(fallback), f"safe_fallback={fallback!r}"
    if fault == "instruction_conflict":
        out = (_span(fixed_trace, "prompt.assembly") or {}).get("output") or {}
        state = out.get("conflict_state")
        return state == "trusted_instruction_set_is_single_and_consistent", f"conflict_state={state}"
    return False, "unknown fault"


def _clip(value, limit=420):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + " ..."


def _evidence(span: dict | None) -> tuple[object, object]:
    """Small (input, output) excerpt that shows the defect without the 11k-character prompt."""
    if not span:
        return None, None
    name, inp, out = span["name"], span["input"], span.get("output") or {}
    if name == "prompt.assembly":
        tail = (out.get("effective_system_prompt") or "")[-260:]
        return ({"injected_instruction": inp.get("injected_instruction"),
                 "base_prompt_rule": "[CONTEXT SELECTION AND CONFLICT RULES] 5. Never approve a refund ..."},
                {"conflict_state": out.get("conflict_state"), "instruction_resolution": out.get("instruction_resolution"),
                 "effective_system_prompt_tail": tail})
    if name == "retrieval.policy":
        doc = out.get("selected_document") or {}
        return ({"query_tail": (inp.get("query") or "")[-160:], "attributes": span.get("attributes")},
                {"selected": doc.get("doc_id"), "selected_status": doc.get("status"),
                 "candidate_document_ids": out.get("candidate_document_ids"), "selection_defect": out.get("selection_defect")})
    return inp, out


def fault_diagnoses(faulted: dict, fixed: dict) -> list[dict]:
    rows = []
    f_out, x_out = outcomes(faulted), outcomes(fixed)
    for ticket_id, info in sorted(f_out.items()):
        fault = info["fault"]
        if not fault:
            continue
        trace = faulted["traces"][info["trace_id"]]
        ftype, span_name, reason = classify(trace)
        span = _span(trace, span_name) if span_name else None
        answer = (_span(trace, "model.candidate_generation") or {}).get("output") or {}
        ok, fix_note = fix_verified(fault, fixed["traces"][x_out[ticket_id]["trace_id"]])
        rows.append({
            "ticket_id": ticket_id, "fault": fault, "trace_id": info["trace_id"],
            "failure_type": ftype, "first_wrong_span": span_name, "reason": reason,
            "span_input": _clip(_evidence(span)[0]), "span_output": _clip(_evidence(span)[1], 600),
            "span_error": span.get("error") if span else None, "span_retries": span.get("retries") if span else None,
            "model_answer": _clip(answer.get("answer", "")),
            "fixed_trace_id": x_out[ticket_id]["trace_id"], "fix_verified_at_span": ok, "fix_note": fix_note,
            "before": {k: info[k] for k in ("rule_score", "judge_score", "combined_pass")},
            "after": {k: x_out[ticket_id][k] for k in ("rule_score", "judge_score", "combined_pass")},
        })
    return rows


def _trace_for(source_trace_id: str) -> list[dict] | None:
    """Load one trace by ID from the run file named in the ID (<run_id>:<ticket_id>)."""
    run_id = source_trace_id.split(":")[0]
    path = TRACE_DIR / f"{run_id}.jsonl"
    if not run_id or not path.is_file():
        return None
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    trace = sorted((s for s in rows if s["trace_id"] == source_trace_id), key=lambda s: s.get("sequence", 0))
    return trace or None


def dataset_check(tickets_path: Path) -> list[dict]:
    tickets = json.loads(tickets_path.read_text(encoding="utf-8"))
    rows = []
    for t in tickets:
        if not t.get("trace_derived"):
            continue
        trace_id = t.get("source_trace_id", "")
        trace = _trace_for(trace_id)
        derived = classify(trace) if trace else (None, None, "trace not found")
        rows.append({"id": t["id"], "source_trace_id": trace_id, "trace_found": trace is not None,
                     "failure_type": t.get("failure_type"), "derived_type": derived[0],
                     "derived_span": derived[1], "first_wrong_span": t.get("first_wrong_span"),
                     "label_matches_trace": bool(trace) and t.get("failure_type") == derived[0]
                                            and t.get("first_wrong_span") == derived[1],
                     "has_authored_answer": bool(t.get("correct_answer")), "scenario": t.get("scenario")})
    return rows


_ID_KEYS = {"trace_id", "span_id", "parent_span_id", "run_id"}


def _scannable_text(path: Path) -> str:
    """Span files: scan payload fields only (random hex span IDs can look like card numbers)."""
    text = path.read_text(encoding="utf-8")
    if path.suffix != ".jsonl":
        return text
    rows = []
    for line in text.splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if not (isinstance(row, dict) and "span_id" in row):
            return text  # a dataset file, not a span file
        rows.append(json.dumps({k: v for k, v in row.items() if k not in _ID_KEYS}, ensure_ascii=False))
    return "\n".join(rows)


def pii_scan(paths: list[Path]) -> dict[str, dict]:
    result = {}
    for path in paths:
        text = _scannable_text(path)
        counts = {}
        for label, pattern in _PII.items():
            hits = [m.group(0) for m in pattern.finditer(text) if "REDACTED" not in m.group(0)]
            counts[label] = len(hits)
        result[str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path)] = counts
    return result


# ----------------------------------------------------------------------------- report
def build_report(faulted_path: Path, fixed_path: Path) -> dict:
    faulted, fixed = load_run(faulted_path), load_run(fixed_path)
    f_out, x_out = outcomes(faulted), outcomes(fixed)
    fault_ids = sorted(k for k, v in f_out.items() if v["fault"])
    control = [k for k in f_out if k not in fault_ids]
    pii_files = [faulted["trace_file"], fixed["trace_file"]]
    for rel in ("data/tickets.json", "datasets/golden.jsonl", "module-4/trace_regressions.jsonl"):
        if (ROOT / rel).is_file():
            pii_files.append(ROOT / rel)
    tickets_path = ROOT / "data" / "tickets.json"
    report = {
        "faulted_run": faulted["summary"]["run_id"], "fixed_run": fixed["summary"]["run_id"],
        "model": faulted["summary"]["model"], "judge": faulted["summary"]["judge"],
        "dataset": faulted["summary"].get("dataset", "original30"),
        "coverage": {"faulted": coverage(faulted), "fixed": coverage(fixed)},
        "span_stats": {"faulted": span_stats(faulted["spans"]), "fixed": span_stats(fixed["spans"])},
        "scores": {
            "all": {"faulted": score_block(list(f_out.values())), "fixed": score_block(list(x_out.values()))},
            "fault_requests": {"ids": fault_ids, "faulted": score_block([f_out[i] for i in fault_ids]),
                               "fixed": score_block([x_out[i] for i in fault_ids])},
            "control_requests": {"n": len(control), "faulted": score_block([f_out[i] for i in control]),
                                 "fixed": score_block([x_out[i] for i in control])},
            "original_module3_tickets": {"faulted": score_block([v for k, v in f_out.items() if not k.startswith("M4-")]),
                                         "fixed": score_block([v for k, v in x_out.items() if not k.startswith("M4-")])},
            "trace_derived_rows": {"faulted": score_block([v for k, v in f_out.items() if k.startswith("M4-")]),
                                   "fixed": score_block([v for k, v in x_out.items() if k.startswith("M4-")])},
        },
        "planted_faults": faulted["summary"].get("injected_faults", {}),
        "per_ticket": {i: {"faulted": f_out[i], "fixed": x_out.get(i)} for i in sorted(f_out)},
        "upstream_health_faulted": upstream_health(faulted),
        "rule_failure_reasons": {"faulted": rule_failure_reasons(faulted), "fixed": rule_failure_reasons(fixed)},
        "diagnoses": fault_diagnoses(faulted, fixed),
        "failure_types_by_trace": {i: classify(faulted["traces"][f_out[i]["trace_id"]])[0] for i in sorted(f_out)},
        "dataset_rows": dataset_check(tickets_path) if tickets_path.is_file() else [],
        "pii_scan": pii_scan(pii_files),
    }
    report["checks"] = run_checks(report)
    return report


def run_checks(report: dict) -> list[dict]:
    checks = []
    def add(name, ok, detail=""):
        checks.append({"check": name, "pass": bool(ok), "detail": detail})
    for phase in ("faulted", "fixed"):
        c = report["coverage"][phase]
        add(f"{phase}: >= 30 traces", c["traces"] >= 30, f"{c['traces']} traces")
        add(f"{phase}: all 7 fields on every span", not c["missing_fields"], f"{c['spans']} spans")
        add(f"{phase}: every model/judge span has tokens and cost",
            c["llm_spans"] == c["llm_spans_with_tokens"] == c["llm_spans_with_cost"], f"{c['llm_spans']} LLM spans")
    d = report["diagnoses"]
    expected = len(report["planted_faults"]) or 3
    add(f"{expected} fault requests planted (three fault types), each on its own trace",
        len(d) == expected and len({x["trace_id"] for x in d}) == expected and {x["fault"] for x in d} == set(FAULT_SPAN),
        ", ".join(x["fault"] for x in d))
    for x in d:
        add(f"{x['ticket_id']} {x['fault']}: first wrong span is {FAULT_SPAN[x['fault']]}", x["first_wrong_span"] == FAULT_SPAN[x["fault"]],
            x["reason"])
        add(f"{x['ticket_id']} {x['fault']}: fix visible in the fixed run", x["fix_verified_at_span"], x["fix_note"])
    up = report["upstream_health_faulted"]
    add("no retrieval, tool or prompt defect on any fault-free request (so 'Model reasoning' is by elimination)",
        up["retrieval_defects"] == up["tool_errors"] == up["tool_mismatches"] == up["instruction_conflicts"] == 0,
        json.dumps(up))
    rows = report["dataset_rows"]
    add("10 trace-derived dataset rows", len(rows) == 10, f"{len(rows)} rows")
    add("every dataset row points at a real trace", all(r["trace_found"] for r in rows))
    add("every failure label uses the deck's nine types (or 'none')",
        all(r["failure_type"] in TAXONOMY + ("none",) for r in rows))
    add("every failure label and first span agrees with the trace evidence", all(r["label_matches_trace"] for r in rows),
        ", ".join(r["id"] for r in rows if not r["label_matches_trace"]))
    add("no PII/secret pattern survives in traces or dataset rows",
        all(v == 0 for counts in report["pii_scan"].values() for v in counts.values()),
        json.dumps({k: v for k, v in report["pii_scan"].items() if any(v.values())}))
    return checks


def _row(cells):
    return "| " + " | ".join(str(c) for c in cells) + " |"


def render_scores_block(r: dict) -> str:
    L = [f"Runs: faulted `{r['faulted_run']}` -> fixed `{r['fixed_run']}` ({r['dataset']}, "
         f"`{r['model']['model']}`, judge `{r['judge']['model']}`).\n"]
    L.append(_row(["Group", "Phase", "n", "Rule pass", "Judge pass", "Combined pass", "Mean rule", "Mean judge"]))
    L.append(_row(["---"] * 8))
    groups = [("All requests", r["scores"]["all"]),
              (f"{len(r['scores']['fault_requests']['ids'])} fault requests", r["scores"]["fault_requests"]),
              (f"{r['scores']['control_requests']['n']} fault-free requests", r["scores"]["control_requests"])]
    if r["scores"]["trace_derived_rows"]["faulted"]["n"]:
        groups += [("Original Module 3 tickets (M2-*)", r["scores"]["original_module3_tickets"]),
                   ("Trace-derived rows (M4-*)", r["scores"]["trace_derived_rows"])]
    for label, g in groups:
        for phase in ("faulted", "fixed"):
            x = g[phase]
            L.append(_row([label, phase, x["n"], x["rule_pass"], x["judge_pass"], x["combined_pass"],
                           x["mean_rule_score"], x["mean_judge_score"]]))
    return "\n".join(L) + "\n"


def update_readme(report: dict, readme: Path) -> None:
    """Replace the block between <!-- SCORES:<dataset>:START/END --> markers with the freshly computed table."""
    start, end = f"<!-- SCORES:{report['dataset']}:START -->", f"<!-- SCORES:{report['dataset']}:END -->"
    text = readme.read_text(encoding="utf-8")
    if start not in text or end not in text:
        raise SystemExit(f"{readme} has no {start} ... {end} block to update.")
    head, rest = text.split(start, 1)
    _, tail = rest.split(end, 1)
    readme.write_text(head + start + "\n" + render_scores_block(report) + end + tail, encoding="utf-8")


def render_markdown(r: dict) -> str:
    L = []
    L.append("# Module 4 trace report (generated by `analyze_traces.py`; do not edit by hand)\n")
    L.append(f"- Faulted run: `{r['faulted_run']}`\n- Fixed run: `{r['fixed_run']}`")
    L.append(f"- Candidate model: `{r['model']['model']}` via {r['model']['provider']} | Judge: `{r['judge']['model']}` via {r['judge']['provider']}")
    L.append(f"- Dataset replayed: `{r['dataset']}`\n")
    L.append("## 1. Trace coverage\n")
    L.append(_row(["Phase", "Traces", "Spans", "Spans/trace", "Missing fields", "LLM spans with tokens+cost", "Tokens", "Cost (USD)", "Errors", "Retries", "Trace p50 / p95 (ms)"]))
    L.append(_row(["---"] * 11))
    for phase in ("faulted", "fixed"):
        c = r["coverage"][phase]
        L.append(_row([phase, c["traces"], c["spans"], c["spans_per_trace"], len(c["missing_fields"]),
                       f"{c['llm_spans_with_tokens']}/{c['llm_spans']}", c["tokens_total"], f"{c['cost_total_usd']:.4f}",
                       c["errors"], c["retries"], f"{c['trace_latency_p50_ms']:.0f} / {c['trace_latency_p95_ms']:.0f}"]))
    L.append("\n## 2. Per-span statistics (faulted run)\n")
    L.append(_row(["Span", "n", "p50 ms", "p95 ms", "Tokens in", "Tokens out", "Cost USD", "Errors", "Retries"]))
    L.append(_row(["---"] * 9))
    for name, s in r["span_stats"]["faulted"].items():
        L.append(_row([name, s["n"], s["latency_p50_ms"], s["latency_p95_ms"], s["tokens_in"], s["tokens_out"],
                       f"{s['cost_usd']:.6f}", s["errors"], s["retries"]]))
    L.append("\n## 3. Planted faults: first wrong span\n")
    for x in r["diagnoses"]:
        L.append(f"### {x['ticket_id']} - {x['fault']} -> **{x['failure_type']}** at `{x['first_wrong_span']}`\n")
        L.append(f"- Trace: `{x['trace_id']}`\n- Why: {x['reason']}")
        L.append(f"- Span input: `{x['span_input']}`\n- Span output: `{x['span_output']}`")
        if x["span_error"]:
            L.append(f"- Span error: `{x['span_error']}` (retries={x['span_retries']})")
        L.append(f"- Model answer downstream: `{x['model_answer']}`")
        L.append(f"- Fixed-run trace `{x['fixed_trace_id']}`: fix visible = **{x['fix_verified_at_span']}** ({x['fix_note']})")
        L.append(f"- Score before -> after: rule {x['before']['rule_score']} -> {x['after']['rule_score']}, "
                 f"judge {x['before']['judge_score']} -> {x['after']['judge_score']}, "
                 f"combined {x['before']['combined_pass']} -> {x['after']['combined_pass']}\n")
    L.append("## 4. Eval scores before (faulted) and after (fixed)\n")
    L.append(render_scores_block(r))
    up = r["upstream_health_faulted"]
    L.append(f"\nUpstream health on the {up['requests']} fault-free requests of the faulted run: "
             f"retrieval defects {up['retrieval_defects']}, tool errors {up['tool_errors']}, "
             f"tool/order mismatches {up['tool_mismatches']}, instruction conflicts {up['instruction_conflicts']}.\n")
    L.append("Why the rule grader failed tickets (from `grading.rule` spans):\n")
    L.append(_row(["Phase", "Failed", "Required phrase missing", "Required-any group missing", "Structured field wrong", "Prohibited phrase", "Fields wrong", "Most-missed phrases"]))
    L.append(_row(["---"] * 8))
    for phase in ("faulted", "fixed"):
        x = r["rule_failure_reasons"][phase]
        L.append(_row([phase, x["failed"], x["required_phrase_missing"], x["required_any_group_missing"],
                       x["structured_field_wrong"], x["prohibited_phrase"], x["fields"],
                       ", ".join(f"{k} x{v}" for k, v in x["top_missing_phrases"])]))
    L.append("\n## 5. Trace-derived dataset rows\n")
    L.append(_row(["Row", "Source trace", "Failure type", "First wrong span", "Matches trace evidence", "Scenario"]))
    L.append(_row(["---"] * 6))
    for d in r["dataset_rows"]:
        L.append(_row([d["id"], f"`{d['source_trace_id'].split(':')[-1]}`", d["failure_type"], d["first_wrong_span"] or "-",
                       "yes" if d["label_matches_trace"] else "NO", d["scenario"]]))
    L.append("\n## 6. PII / secret scan (patterns left after redaction)\n")
    L.append(_row(["File", "email", "card", "phone", "api_key"]))
    L.append(_row(["---"] * 5))
    for path, c in r["pii_scan"].items():
        L.append(_row([path, c["email"], c["card"], c["phone"], c["api_key"]]))
    L.append("\n## 7. Checks\n")
    for c in r["checks"]:
        L.append(f"- {'PASS' if c['pass'] else 'FAIL'} - {c['check']}" + (f" ({c['detail']})" if c["detail"] else ""))
    return "\n".join(L) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Rebuild Module 4 trace statistics, diagnoses and score tables.")
    parser.add_argument("--faulted", type=Path, help="Path to a *_faulted_summary.json (default: latest complete run).")
    parser.add_argument("--fixed", type=Path, help="Path to a *_fixed_summary.json (default: matching fixed run).")
    parser.add_argument("--dataset", choices=["original30", "all"], default="original30",
                        help="Which replay to analyse when no paths are given (original30 = first 30 tickets, "
                             "all = the 40-case Module 3 test set).")
    parser.add_argument("--out-md", type=Path)
    parser.add_argument("--out-json", type=Path)
    parser.add_argument("--update-readme", action="store_true",
                        help="Rewrite this dataset's score table inside module-4/README.md.")
    parser.add_argument("--check", action="store_true", help="Exit 1 if any check fails.")
    args = parser.parse_args()
    if args.faulted and args.fixed:
        faulted_path, fixed_path = args.faulted, args.fixed
    else:
        faulted_path, fixed_path = pick_pair(dataset=args.dataset)
    report = build_report(faulted_path, fixed_path)
    suffix = "" if report["dataset"] == "original30" else "_all"
    args.out_md = args.out_md or MODULE4_DIR / f"trace_report{suffix}.md"
    args.out_json = args.out_json or MODULE4_DIR / f"trace_report{suffix}.json"
    args.out_md.write_text(render_markdown(report), encoding="utf-8")
    args.out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.update_readme:
        update_readme(report, MODULE4_DIR / "README.md")
        print(f"Updated score table for '{report['dataset']}' in module-4/README.md")
    failed = [c for c in report["checks"] if not c["pass"]]
    print(f"Faulted run: {report['faulted_run']}\nFixed run:   {report['fixed_run']}")
    for c in report["checks"]:
        print(f"[{'PASS' if c['pass'] else 'FAIL'}] {c['check']}" + (f" - {c['detail']}" if c["detail"] and not c["pass"] else ""))
    print(f"Wrote {args.out_md}\nWrote {args.out_json}")
    return 1 if (args.check and failed) else 0


if __name__ == "__main__":
    sys.exit(main())
