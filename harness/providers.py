from __future__ import annotations

import contextvars
import json
import os
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx


@dataclass
class ProviderResult:
    text: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    finish_reason: str | None = None
    latency_ms: int | None = None


_LAST_REQUEST_AT: dict[str, float] = {}
_PACING_LOCK = threading.Lock()
_TRANSIENT_STATUSES = {408, 425, 429, 500, 502, 503, 504}


_DAILY_TOKEN_QUOTA_BLOCKED: dict[str, str] = {}

_RETRY_COUNTER: contextvars.ContextVar[int] = contextvars.ContextVar("provider_retry_counter", default=0)

def get_retry_count() -> int:
    """Return retries used by the most recent call_text_with_metadata/call_text in this context."""
    return _RETRY_COUNTER.get()


def _env_float(name: str, default: float, minimum: float = 0.0) -> float:
    try:
        value = float(os.getenv(name, str(default)))
    except ValueError as exc:
        raise ValueError(f"{name} must be numeric.") from exc
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}.")
    return value


def _pace_provider(provider: str) -> None:
    """Apply a shared per-provider request interval (candidate + judge calls)."""
    env_name = f"{provider.upper()}_MIN_REQUEST_INTERVAL_SECONDS"
    defaults = {"gemini": 12.0, "groq": 20.0, "openrouter": 4.0}
    interval = _env_float(env_name, defaults.get(provider, 10.0))
    if interval <= 0:
        return
    with _PACING_LOCK:
        now = time.monotonic()
        previous = _LAST_REQUEST_AT.get(provider)
        if previous is not None:
            wait = interval - (now - previous)
            if wait > 0:
                time.sleep(wait)
        _LAST_REQUEST_AT[provider] = time.monotonic()


def _retry_after_seconds(response: httpx.Response) -> float | None:
    value = response.headers.get("Retry-After")
    if value:
        try:
            return max(0.0, float(value.strip()))
        except ValueError:
            try:
                when = parsedate_to_datetime(value)
                if when.tzinfo is None:
                    when = when.replace(tzinfo=timezone.utc)
                return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                pass
    # Google sometimes returns retryDelay inside structured error details.
    try:
        body = response.json()
        serialized = json.dumps(body)
    except (ValueError, TypeError):
        serialized = response.text
    match = re.search(r'"retryDelay"\s*:\s*"([0-9.]+)s"', serialized)
    if match:
        return max(0.0, float(match.group(1)))
    return None


def _response_detail(response: httpx.Response) -> str:
    body = (response.text or "").strip() or "no response body"
    # Groq exposes remaining RPM/TPM and reset times in headers; preserve them in the log.
    header_names = (
        "retry-after", "x-ratelimit-limit-requests", "x-ratelimit-remaining-requests",
        "x-ratelimit-reset-requests", "x-ratelimit-limit-tokens",
        "x-ratelimit-remaining-tokens", "x-ratelimit-reset-tokens",
    )
    details = [f"{name}={response.headers[name]}" for name in header_names if name in response.headers]
    suffix = (" | rate headers: " + ", ".join(details)) if details else ""
    return body[:1800] + suffix


def _is_daily_token_quota_error(response: httpx.Response) -> bool:
    """Recognize non-recoverable daily token quota 429s (for example, Groq TPD)."""
    if response.status_code != 429:
        return False
    body = (response.text or "").casefold()
    return any(marker in body for marker in (
        "tokens per day", "token per day", "daily token quota", "daily tokens quota", "(tpd)",
    ))


def _request_with_retry(provider: str, client: httpx.Client, method: str, url: str, **kwargs) -> dict:
    quota_key = provider.casefold()
    if quota_key in _DAILY_TOKEN_QUOTA_BLOCKED:
        raise RuntimeError(_DAILY_TOKEN_QUOTA_BLOCKED[quota_key])
    fallback_retries = int(_env_float("PROVIDER_MAX_RETRIES", 4, 0))
    max_retries = int(_env_float(f"{provider.upper()}_MAX_RETRIES", fallback_retries, 0))
    base_delay = _env_float("RETRY_BASE_SECONDS", 2.0)
    max_delay = _env_float("RETRY_MAX_SECONDS", 30.0)
    last_error: Exception | None = None

    for attempt in range(max_retries + 1):
        _pace_provider(provider)
        try:
            response = client.request(method, url, **kwargs)
            if response.status_code in _TRANSIENT_STATUSES:
                detail = _response_detail(response)
                if _is_daily_token_quota_error(response):
                    message = (
                        f"Provider {provider} daily token quota is exhausted (HTTP 429 / TPD). "
                        "The provider rejects further requests until its quota window resets; "
                        f"automatic retries are disabled for this provider in this process. {detail}"
                    )
                    _DAILY_TOKEN_QUOTA_BLOCKED[provider.casefold()] = message
                    raise RuntimeError(message)
                if attempt >= max_retries:
                    raise RuntimeError(
                        f"Provider {provider} HTTP {response.status_code} after {attempt + 1} attempts: {detail}"
                    )
                _RETRY_COUNTER.set(_RETRY_COUNTER.get() + 1)
                retry_after = _retry_after_seconds(response)
                backoff = min(max_delay, base_delay * (2 ** attempt))
                delay = min(max_delay, retry_after if retry_after is not None else backoff)
                print(f"[retry] {provider} HTTP {response.status_code}; waiting {delay:.1f}s "
                      f"before attempt {attempt + 2}/{max_retries + 1}.")
                time.sleep(delay)
                continue

            if response.is_error:
                raise RuntimeError(
                    f"Provider {provider} HTTP {response.status_code}: {_response_detail(response)}"
                )
            return response.json()

        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            last_error = exc
            if attempt >= max_retries:
                break
            delay = min(max_delay, base_delay * (2 ** attempt))
            _RETRY_COUNTER.set(_RETRY_COUNTER.get() + 1)
            print(f"[retry] {provider} network/timeout error; waiting {delay:.1f}s "
                  f"before attempt {attempt + 2}/{max_retries + 1}.")
            time.sleep(delay)
        except RuntimeError:
            raise
        except (ValueError, TypeError) as exc:
            raise RuntimeError(f"Provider {provider} returned an invalid JSON response: {exc}") from exc

    raise RuntimeError(
        f"Provider {provider} request failed after {max_retries + 1} attempts: {last_error}"
    ) from last_error


def _gemini_output_text(data: dict) -> str:
    """Extract text from a completed Gemini Interactions API response."""
    chunks: list[str] = []
    for step in data.get("steps", []) or []:
        if isinstance(step, dict) and step.get("type") == "model_output":
            content = step.get("content", [])
            if isinstance(content, list):
                chunks.extend(
                    part.get("text", "")
                    for part in content
                    if isinstance(part, dict) and isinstance(part.get("text"), str)
                )
            elif isinstance(content, str):
                chunks.append(content)
    output_text = data.get("output_text")
    if isinstance(output_text, str) and output_text.strip():
        return output_text.strip()
    return "\n".join(chunks).strip()


def _finish_gemini_interaction(client: httpx.Client, api_key: str, data: dict,
                               request_timeout: float) -> dict:
    """Poll a Gemini interaction only when POST returns an in-progress shell."""
    if _gemini_output_text(data):
        return data

    status = str(data.get("status", "unknown")).lower()
    if status != "in_progress":
        return data

    interaction_id = data.get("id")
    if not isinstance(interaction_id, str) or not interaction_id.strip():
        raise RuntimeError(
            f"Gemini returned status=in_progress without an interaction ID. Keys: {list(data.keys())}"
        )

    poll_timeout = _env_float("GEMINI_INTERACTION_POLL_TIMEOUT_SECONDS", max(request_timeout, 120.0), 1.0)
    deadline = time.monotonic() + poll_timeout
    url = f"https://generativelanguage.googleapis.com/v1beta/interactions/{interaction_id}"
    headers = {"x-goog-api-key": api_key, "Api-Revision": "2026-05-20"}
    print(f"[gemini] Interaction {interaction_id[:18]}... is in progress; polling for completion.")

    while time.monotonic() < deadline:
        # _request_with_retry applies the same provider pacing and bounded retry policy to GETs.
        current = _request_with_retry(
            "gemini", client, "GET", url, headers=headers,
            timeout=min(request_timeout, max(1.0, deadline - time.monotonic()))
        )
        current_status = str(current.get("status", "unknown")).lower()
        if current_status == "completed":
            return current
        if current_status in {"failed", "cancelled", "incomplete", "requires_action"}:
            details = current.get("errors") or current.get("error") or current.get("incomplete_details")
            raise RuntimeError(
                f"Gemini interaction {interaction_id[:18]}... ended with status={current_status}. "
                f"Details: {str(details)[:1200]}"
            )
        if current_status != "in_progress":
            raise RuntimeError(
                f"Gemini interaction {interaction_id[:18]}... returned unexpected status={current_status}."
            )

    raise TimeoutError(
        f"Gemini interaction {interaction_id[:18]}... remained in_progress for "
        f"{poll_timeout:.0f}s. The interaction ID is retained by Google; retry the retrieval, "
        "not candidate generation."
    )


def call_text_with_metadata(provider: str, model: str, api_key: str, system_text: str, user_text: str,
                            temperature: float = 0.2, timeout: float = 120.0,
                            max_output_tokens: int = 1800,
                            response_format: dict | None = None) -> ProviderResult:
    provider = provider.lower()
    _RETRY_COUNTER.set(0)
    started = time.perf_counter()
    with httpx.Client(timeout=timeout) as client:
        if provider == "gemini":
            payload = {
                "model": model, "system_instruction": system_text, "input": user_text,
                "generation_config": {"temperature": temperature, "max_output_tokens": max_output_tokens},
            }
            data = _request_with_retry(
                provider, client, "POST", "https://generativelanguage.googleapis.com/v1beta/interactions",
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"}, json=payload)
            data = _finish_gemini_interaction(client, api_key, data, timeout)
            text = _gemini_output_text(data)
            if not text:
                raise RuntimeError(
                    f"Gemini response contained no model text. status={data.get('status', 'unknown')}; "
                    f"keys={list(data.keys())}"
                )
            usage = data.get("usage") or {}
            return ProviderResult(text, usage.get("total_input_tokens"), usage.get("total_output_tokens"),
                                  usage.get("total_tokens"), data.get("status"),
                                  round((time.perf_counter()-started)*1000))

        if provider in {"groq", "nvidia"}:
            payload = {
                "model": model,
                "messages": [{"role": "system", "content": system_text}, {"role": "user", "content": user_text}],
                "temperature": temperature,
            }
            if provider == "groq":
                payload["max_completion_tokens"] = max_output_tokens
            else:
                # NVIDIA NIM's OpenAI-compatible Chat Completions API uses max_tokens.
                payload["max_tokens"] = max_output_tokens
                # Nemotron 3.5 Lightning enables reasoning by default. Disable it so the
                # configured max_tokens budget is available for the user-facing answer.
                payload["chat_template_kwargs"] = {"enable_thinking": False}
            if response_format is not None:
                payload["response_format"] = response_format
                if provider == "groq":
                    judge_effort = os.getenv("JUDGE_REASONING_EFFORT", "low").strip().lower()
                    if judge_effort in {"low", "medium", "high"}:
                        payload["reasoning_effort"] = judge_effort
            endpoint = (
                "https://api.groq.com/openai/v1/chat/completions"
                if provider == "groq"
                else "https://integrate.api.nvidia.com/v1/chat/completions"
            )
            data = _request_with_retry(
                provider, client, "POST", endpoint,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}, json=payload)
            try:
                message = data["choices"][0]["message"]
                text = message.get("content")
                finish = data["choices"][0].get("finish_reason")
                if not isinstance(text, str) or not text.strip():
                    raise ValueError("empty message content")
                text = text.strip()
            except (KeyError, IndexError, TypeError, AttributeError, ValueError) as exc:
                raise RuntimeError(f"{provider.title()} response contained no message text.") from exc
            usage = data.get("usage") or {}
            return ProviderResult(text, usage.get("prompt_tokens"), usage.get("completion_tokens"),
                                  usage.get("total_tokens"), finish, round((time.perf_counter()-started)*1000))

        if provider == "openrouter":
            payload = {
                "model": model,
                "messages": [
                    {"role": "system", "content": system_text},
                    {"role": "user", "content": user_text},
                ],
                "temperature": temperature,
                "max_tokens": max_output_tokens,
            }
            if response_format is not None:
                payload["response_format"] = response_format
            headers = {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            }
            referer = os.getenv("OPENROUTER_HTTP_REFERER", "").strip()
            app_title = os.getenv("OPENROUTER_APP_TITLE", "Prompt Evaluation Harness").strip()
            if referer:
                headers["HTTP-Referer"] = referer
            if app_title:
                headers["X-OpenRouter-Title"] = app_title
            data = _request_with_retry(
                provider, client, "POST", "https://openrouter.ai/api/v1/chat/completions",
                headers=headers, json=payload,
            )
            try:
                message = data["choices"][0]["message"]
                content = message.get("content")
                if isinstance(content, str):
                    text = content.strip()
                elif isinstance(content, list):
                    text = "\n".join(
                        part.get("text", "") for part in content
                        if isinstance(part, dict) and isinstance(part.get("text"), str)
                    ).strip()
                else:
                    text = ""
                finish = data["choices"][0].get("finish_reason")
            except (KeyError, IndexError, TypeError, AttributeError) as exc:
                raise RuntimeError("OpenRouter response contained no chat-completion message.") from exc
            if not text:
                raise RuntimeError(f"OpenRouter response contained no model text. Keys: {list(data.keys())}")
            usage = data.get("usage") or {}
            return ProviderResult(
                text, usage.get("prompt_tokens"), usage.get("completion_tokens"),
                usage.get("total_tokens"), finish, round((time.perf_counter()-started)*1000),
            )
    raise ValueError(f"Unsupported provider: {provider}")


def call_text(provider: str, model: str, api_key: str, system_text: str, user_text: str,
              temperature: float = 0.2, timeout: float = 120.0, max_output_tokens: int = 1800,
              response_format: dict | None = None) -> str:
    return call_text_with_metadata(provider, model, api_key, system_text, user_text,
                                   temperature, timeout, max_output_tokens, response_format).text
