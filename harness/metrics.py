from __future__ import annotations
import math
from collections import defaultdict


def normal_95_ci(successes: int, total: int) -> dict:
    """Approximate normal 95% CI as taught in the Evals & AI Testing deck."""
    if total <= 0:
        return {"rate": None, "lower": None, "upper": None, "margin": None, "n": 0}
    p = successes / total
    margin = 1.96 * math.sqrt(max(0.0, p * (1.0 - p) / total))
    return {"rate": p, "lower": max(0.0, p - margin), "upper": min(1.0, p + margin), "margin": margin, "n": total}


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(float(v) for v in values)
    index = max(0, min(len(ordered) - 1, math.ceil(q * len(ordered)) - 1))
    return ordered[index]


def task_trial_metrics(rows: list[dict]) -> dict:
    """Calculate empirical pass@k/pass^k at the ticket/task level."""
    by_task: dict[str, list[bool]] = defaultdict(list)
    for row in rows:
        key = f"{row.get('dataset','golden')}::{row.get('ticket_id')}"
        by_task[key].append(bool(row.get('combined_pass')))
    if not by_task:
        return {"tasks": 0, "k": 0, "pass_at_k": None, "pass_power_k": None,
                "pass_at_k_ci": normal_95_ci(0, 0), "pass_power_k_ci": normal_95_ci(0, 0)}
    at = sum(any(v) for v in by_task.values())
    power = sum(all(v) for v in by_task.values())
    k = max(len(v) for v in by_task.values())
    return {"tasks": len(by_task), "k": k, "pass_at_k": at / len(by_task),
            "pass_power_k": power / len(by_task),
            "pass_at_k_ci": normal_95_ci(at, len(by_task)),
            "pass_power_k_ci": normal_95_ci(power, len(by_task))}


def classification_metrics(rows: list[dict], positive_labels: set[str] | None = None) -> dict:
    """Binary judge-v-human calibration metrics; positive means human says pass."""
    positive_labels = positive_labels or {"pass", "true", "1", "yes"}
    tp = tn = fp = fn = 0
    for human, judge in rows:
        h = str(human).strip().lower() in positive_labels
        j = str(judge).strip().lower() in positive_labels
        if h and j: tp += 1
        elif (not h) and (not j): tn += 1
        elif (not h) and j: fp += 1
        else: fn += 1
    div = lambda a, b: a / b if b else 0.0
    precision = div(tp, tp + fp)
    recall = div(tp, tp + fn)  # TPR
    tnr = div(tn, tn + fp)
    accuracy = div(tp + tn, tp + tn + fp + fn)
    f1 = div(2 * precision * recall, precision + recall)
    return {"tp": tp, "tn": tn, "fp": fp, "fn": fn, "accuracy": accuracy,
            "precision": precision, "recall": recall, "tpr": recall, "tnr": tnr,
            "f1": f1, "agreement": accuracy, "sample_size": tp + tn + fp + fn}


def grouped_pass_rates(rows: list[dict], group_key: str) -> dict[str, dict]:
    groups: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        groups[str(row.get(group_key, "unspecified"))].append(row)
    output = {}
    for label, group in sorted(groups.items()):
        passed = sum(bool(r.get("combined_pass")) for r in group)
        output[label] = {"passed": passed, "total": len(group), "rate": passed / len(group) if group else 0.0,
                         "ci": normal_95_ci(passed, len(group))}
    return output
