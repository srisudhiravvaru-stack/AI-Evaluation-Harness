import json
import sys
from pathlib import Path
MODULE4_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE4_DIR))
from tracing import JSONLTracer, redact


def test_nested_spans_have_trace_and_parent_ids(tmp_path):
    path = tmp_path / "traces.jsonl"
    tracer = JSONLTracer("trace-1", "run-1", path)
    with tracer.span("root", "request", {"question": "hello"}) as root:
        with tracer.span("child", "tool", {"order_id": "4521"}) as child:
            child.set_output({"status": "ok"})
        root.set_output({"status": "ok"})
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert len(rows) == 2
    by_name = {r["name"]: r for r in rows}
    assert by_name["child"]["parent_span_id"] == by_name["root"]["span_id"]
    assert by_name["root"]["trace_id"] == by_name["child"]["trace_id"] == "trace-1"
    for row in rows:
        assert {"input", "output", "latency_ms", "tokens", "cost_usd", "error", "retries"} <= set(row)


def test_error_and_retries_are_recorded(tmp_path):
    path = tmp_path / "traces.jsonl"
    tracer = JSONLTracer("trace-2", "run-2", path)
    with tracer.span("tool", "tool") as span:
        span.set_retries(2)
        span.set_error(TimeoutError("timed out"))
        span.set_output({"status": "unavailable"})
    row = json.loads(path.read_text().splitlines()[0])
    assert row["status"] == "ERROR"
    assert row["retries"] == 2
    assert "TimeoutError" in row["error"]


def test_redaction_masks_emails_and_secrets():
    value = redact({"message": "email alice@example.com key gsk_123456789012345678901234"})
    assert "alice@example.com" not in value["message"]
    assert "gsk_123456789012345678901234" not in value["message"]


def test_redaction_does_not_mask_iso_dates_or_order_ids():
    value = redact("Order #4521 expected 2026-12-09; phone +1 415-555-2671")
    assert "2026-12-09" in value
    assert "#4521" in value
    assert "+1 415-555-2671" not in value
