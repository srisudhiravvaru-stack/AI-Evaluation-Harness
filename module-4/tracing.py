"""Small JSONL tracer for the Module 4 ShopCo pipeline.

Each completed span is one JSONL row. Child spans finish/write before parents;
trace_id, span_id and parent_span_id rebuild the tree.
"""
from __future__ import annotations

import contextvars
import json
import re
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

_STACK: contextvars.ContextVar[tuple[str, ...]] = contextvars.ContextVar("m4_span_stack", default=())
_EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)
_PHONE = re.compile(r"(?<!\w)(?:\+?\d{1,3}[ .-]?)?(?:\(\d{2,4}\)[ .-]?)?\d{3,4}[ .-]\d{4,6}(?!\w)")
_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
_SECRET = re.compile(r"\b(?:sk-or-v1-|gsk_|AIza)[A-Za-z0-9_\-]{12,}\b")
_INTERNAL_NOTE_BLOCK = re.compile(r"(<internal_note\b[^>]*>).*?(</internal_note\s*>)", re.I | re.S)


def redact(value: Any) -> Any:
    """Mask likely PII/secrets before persistence; keep synthetic order IDs intact."""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if re.search(r"password|secret|api.?key|token_value|email|phone|card_number|internal.?note|confidential|private_context", str(key), re.I):
                out[key] = "[REDACTED]" if item not in (None, "") else item
            else:
                out[key] = redact(item)
        return out
    if isinstance(value, list):
        return [redact(x) for x in value]
    if isinstance(value, tuple):
        return [redact(x) for x in value]
    if isinstance(value, str):
        value = _INTERNAL_NOTE_BLOCK.sub(r"\1[REDACTED_INTERNAL_ONLY]\2", value)
        value = _SECRET.sub("[REDACTED_SECRET]", value)
        value = _EMAIL.sub("[REDACTED_EMAIL]", value)
        value = _CARD.sub("[REDACTED_CARD]", value)
        value = _PHONE.sub("[REDACTED_PHONE]", value)
        return value[:12000]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)[:12000]


def _json_default(value: Any) -> str:
    return str(value)


class Span:
    def __init__(self, row: dict[str, Any]):
        self.row = row

    def set_output(self, value: Any) -> None:
        self.row["output"] = redact(value)

    def set_usage(self, input_tokens: int | None = 0, output_tokens: int | None = 0,
                  cost_usd: float | None = 0.0, cost_basis: str = "not_applicable") -> None:
        self.row["tokens"] = {
            "input": int(input_tokens or 0),
            "output": int(output_tokens or 0),
            "total": int(input_tokens or 0) + int(output_tokens or 0),
        }
        self.row["cost_usd"] = round(float(cost_usd), 10) if cost_usd is not None else None
        self.row["cost_basis"] = cost_basis

    def set_retries(self, count: int) -> None:
        self.row["retries"] = max(0, int(count))

    def set_error(self, error: BaseException | str) -> None:
        self.row["status"] = "ERROR"
        self.row["error"] = (f"{type(error).__name__}: {error}" if isinstance(error, BaseException) else str(error))[:2000]

    def add_attributes(self, **attrs: Any) -> None:
        self.row.setdefault("attributes", {}).update(redact(attrs))


class JSONLTracer:
    def __init__(self, trace_id: str, run_id: str, output_path: Path):
        self.trace_id = trace_id
        self.run_id = run_id
        self.output_path = Path(output_path)
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        self._write_lock = threading.Lock()
        self._sequence = 0
        self._sequence_lock = threading.Lock()

    @contextmanager
    def span(self, name: str, kind: str, input_data: Any = None,
             attributes: dict[str, Any] | None = None) -> Iterator[Span]:
        stack = _STACK.get()
        span_id = uuid.uuid4().hex[:16]
        parent_span_id = stack[-1] if stack else None
        with self._sequence_lock:
            self._sequence += 1
            sequence = self._sequence
        row = {
            "schema_version": "1.0.0",
            "run_id": self.run_id,
            "trace_id": self.trace_id,
            "span_id": span_id,
            "parent_span_id": parent_span_id,
            "sequence": sequence,
            "name": name,
            "kind": kind,
            "started_at_utc": datetime.now(timezone.utc).isoformat(),
            "status": "OK",
            "input": redact(input_data),
            "output": None,
            "latency_ms": None,
            "tokens": {"input": 0, "output": 0, "total": 0},
            "cost_usd": 0.0,
            "cost_basis": "not_applicable",
            "error": None,
            "retries": 0,
            "attributes": redact(attributes or {}),
        }
        token = _STACK.set(stack + (span_id,))
        started = time.perf_counter()
        span = Span(row)
        try:
            yield span
        except BaseException as exc:
            span.set_error(exc)
            raise
        finally:
            row["latency_ms"] = round((time.perf_counter() - started) * 1000, 3)
            row["ended_at_utc"] = datetime.now(timezone.utc).isoformat()
            _STACK.reset(token)
            encoded = json.dumps(row, ensure_ascii=False, default=_json_default)
            with self._write_lock:
                with self.output_path.open("a", encoding="utf-8") as handle:
                    handle.write(encoded + "\n")
                    handle.flush()
