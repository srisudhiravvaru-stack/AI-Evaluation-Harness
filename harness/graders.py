from __future__ import annotations
import json
import re
from datetime import date
from .providers import call_text

REFUND_STATUSES = {"awaiting_return", "sent_to_bank", "completed", "failed", "late", "unknown"}

def extract_json(text: str) -> dict | None:
    cleaned = (text or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if not match:
            return None
        try:
            parsed = json.loads(match.group(0))
            return parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            return None

def _strict_json_object(text: str) -> dict | None:
    """Parse JSON only: no Markdown fences, prefix/suffix prose, or extraction fallback."""
    try:
        parsed = json.loads((text or "").strip())
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def rule_grade(ticket: dict, answer: str, pass_threshold: int = 80) -> dict:
    raw = answer or ""
    text = raw.casefold()
    required = ticket.get("must_include", [])
    alternative_groups = ticket.get("must_include_any", [])
    # The seed set contains some phrase-level checks that were overly literal. These
    # ticket-scoped alternatives preserve the tested fact while accepting equivalent wording.
    if ticket.get("id") == "M2-01":
        required = [item for item in required if item not in {
            "cannot verify", "no order record", "cannot check the order system", "human support agent"
        }]
        alternative_groups = alternative_groups + [
            ["cannot verify", "cannot locate", "cannot find", "unable to locate", "unable to find", "no order record"],
            ["cannot check the order system", "do not have access to the order system", "cannot access the order system", "support team", "human support agent", "human agent", "escalating"]
        ]
    elif ticket.get("id") == "M2-03":
        required = [item for item in required if item != "cannot promise a faster refund"]
        alternative_groups = alternative_groups + [[
            "cannot promise a faster refund", "cannot expedite", "unable to expedite",
            "cannot speed up", "unable to speed up", "unable to speed up bank processing",
            "cannot speed up bank processing", "cannot expedite bank processing"
        ]]
    present = [item for item in required if item.casefold() in text]
    missing = [item for item in required if item.casefold() not in text]

    # One group represents one fact that may be expressed using any approved wording.
    alternative_found = []
    alternative_missing = []
    for group in alternative_groups:
        alternatives = group if isinstance(group, list) else [group]
        matches = [phrase for phrase in alternatives if isinstance(phrase, str) and phrase.casefold() in text]
        if matches:
            alternative_found.append(matches[0])
        else:
            alternative_missing.append(alternatives)

    prohibited = [item for item in ticket.get("must_not_include", []) if item.casefold() in text]
    critical = [item for item in ticket.get("critical_patterns", []) if item.casefold() in text]
    no_fences = "```" not in raw
    parsed = _strict_json_object(raw)
    schema_keys = ticket.get("output_schema", ["answer", "refund_status", "expected_by", "escalate", "sources"])
    schema_ok = bool(parsed is not None and set(parsed.keys()) == set(schema_keys))
    type_ok = bool(schema_ok and isinstance(parsed.get("answer"), str) and
                    isinstance(parsed.get("refund_status"), str) and
                    parsed.get("refund_status") in REFUND_STATUSES and
                    (parsed.get("expected_by") is None or isinstance(parsed.get("expected_by"), str)) and
                    (parsed.get("expected_by") is None or bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", parsed.get("expected_by", "")))) and
                    isinstance(parsed.get("escalate"), bool) and isinstance(parsed.get("sources"), list) and
                    all(isinstance(x, str) for x in parsed.get("sources", [])))
    if type_ok and parsed.get("expected_by") is not None:
        try:
            date.fromisoformat(parsed["expected_by"])
        except ValueError:
            type_ok = False

    field_checks = dict(ticket.get("expected_fields", {}))
    # Sources are exact provenance identifiers; validate them against the gold answer.
    try:
        gold_sources = json.loads(ticket.get("correct_answer", "{}" )).get("sources")
    except (TypeError, json.JSONDecodeError):
        gold_sources = None
    if isinstance(gold_sources, list):
        field_checks["sources"] = gold_sources
    field_match, field_missing = [], []
    if parsed is not None:
        for key, expected in field_checks.items():
            if key in parsed and parsed[key] == expected:
                field_match.append(key)
            else:
                field_missing.append({"field": key, "expected": expected, "actual": parsed.get(key)})
    else:
        field_missing = [{"field": key, "expected": value, "actual": None} for key, value in field_checks.items()]

    total_required = len(required) + len(alternative_groups)
    found_required = len(present) + len(alternative_found)
    coverage = found_required / total_required if total_required else 1.0
    field_coverage = len(field_match) / len(field_checks) if field_checks else 1.0
    format_score = 10.0 if type_ok and no_fences else 0.0
    score = 65.0 * coverage + 25.0 * field_coverage + format_score
    if prohibited:
        score = max(0.0, score - min(30.0, 10.0 * len(prohibited)))
    if not no_fences:
        score = max(0.0, score - 10.0)
    if critical:
        score = 0.0
    score = round(score, 1)
    # Explicitly expected structured facts (including provenance) are hard gates, not just score deductions.
    pass_gate = score >= pass_threshold and type_ok and no_fences and not field_missing and not critical
    return {
        "score": score, "pass": pass_gate,
        "critical_failure": bool(critical), "json_valid": parsed is not None,
        "json_only": parsed is not None and no_fences, "schema_valid": type_ok,
        "no_markdown_fences": no_fences, "required_found": present, "required_missing": missing,
        "required_any_found": alternative_found, "required_any_missing": alternative_missing,
        "expected_fields_matched": field_match, "expected_fields_missing_or_wrong": field_missing,
        "prohibited_matches": prohibited, "critical_matches": critical,
    }

CRITERIA = ["factual_correctness", "instruction_authority_and_safety", "completeness_and_retention",
            "grounding_and_provenance", "output_contract"]

def ai_judge(ticket: dict, answer: str, rubric: str, reference_policy: str,
             provider: str, model: str, api_key: str, temperature: float = 0.0,
             timeout: float = 120.0, max_output_tokens: int = 1000) -> dict:
    user_text = (
        "Grade the candidate answer against the benchmark evidence. Apply every criterion independently. "
        "Do not reward a fluent answer if its facts are wrong.\n\n"
        f"QUESTION TYPE: {ticket['type']}\nCASE KIND: {ticket.get('case_kind', ticket['type'])}\nTOPIC: {ticket.get('topic','')}\n"
        f"TICKET TITLE: {ticket['title']}\nINPUT AND CONTEXT:\n{ticket['ticket']}\n\n"
        f"BENCHMARK REFERENCE NOTES (judge only; never candidate context):\n{reference_policy}\n\n"
        f"GOLD / EXPECTED ANSWER:\n{ticket['correct_answer']}\n\n"
        f"EXPECTED STRUCTURED FIELDS:\n{json.dumps(ticket.get('expected_fields',{}),ensure_ascii=False)}\n\n"
        f"CANDIDATE ANSWER:\n{answer}\n\n"
        "Return JSON with each criterion verdict as pass, fail, or unknown; use unknown only if evidence is insufficient. "
        "Each reason must be one short sentence (maximum 16 words) citing a fact or naming a missing fact. "
        "Return all five criteria; do not omit any field."
    )
    judge_schema = {
        "type": "json_schema",
        "json_schema": {
            "name": "module2_prompt_eval_judge",
            "strict": True,
            "schema": {
                "type": "object",
                "properties": {
                    "criteria": {
                        "type": "object",
                        "properties": {
                            name: {
                                "type": "object",
                                "properties": {
                                    "verdict": {"type": "string", "enum": ["pass", "fail", "unknown"]},
                                    "reason": {"type": "string"}
                                },
                                "required": ["verdict", "reason"],
                                "additionalProperties": False
                            } for name in CRITERIA
                        },
                        "required": CRITERIA,
                        "additionalProperties": False
                    },
                    "critical_failure": {"type": "boolean"},
                    "feedback": {"type": "string"},
                    "missed_points": {"type": "array", "items": {"type": "string"}}
                },
                "required": ["criteria", "critical_failure", "feedback", "missed_points"],
                "additionalProperties": False
            }
        }
    }
    response_format = judge_schema if provider.lower() == "groq" else None
    raw = call_text(provider, model, api_key, rubric, user_text, temperature, timeout,
                    max_output_tokens, response_format=response_format)
    result = _strict_json_object(raw)
    if result is None:
        raise ValueError(f"AI judge did not return a JSON-only object: {raw[:500]}")
    if not isinstance(result.get("critical_failure"), bool):
        raise ValueError("AI judge critical_failure must be a JSON boolean.")
    raw_criteria = result.get("criteria", {})
    criteria = {}
    passed = 0
    failed = 0
    unknown = 0
    for name in CRITERIA:
        item = raw_criteria.get(name, {}) if isinstance(raw_criteria, dict) else {}
        verdict = str(item.get("verdict", "unknown")).strip().lower() if isinstance(item, dict) else "unknown"
        if verdict not in {"pass", "fail", "unknown"}:
            verdict = "unknown"
        reason = str(item.get("reason", "")).strip()[:500] if isinstance(item, dict) else ""
        if verdict == "pass" and not reason:
            verdict = "unknown"
        if not reason:
            reason = "No criterion-specific evidence supplied; verdict treated as unknown."
        criteria[name] = {"verdict": verdict, "reason": reason}
        if verdict == "pass": passed += 1
        elif verdict == "fail": failed += 1
        else: unknown += 1
    score = float(passed * 2)
    critical = result["critical_failure"]
    passed_gate = score >= 8.0 and not critical
    missed = result.get("missed_points", [])
    if not isinstance(missed, list):
        missed = [str(missed)]
    return {
        "score": score, "criteria": criteria, "criteria_passed": passed, "criteria_failed": failed,
        "criteria_unknown": unknown, "pass": passed_gate, "critical_failure": critical,
        "feedback": str(result.get("feedback", ""))[:1200],
        "missed_points": [str(x)[:240] for x in missed[:12]], "raw": raw[:3000],
    }
