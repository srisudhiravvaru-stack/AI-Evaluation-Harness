from __future__ import annotations
import json
import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]

@dataclass(frozen=True)
class ModelSpec:
    key: str
    provider: str
    model: str
    label: str

def load_settings() -> dict:
    load_dotenv(ROOT / ".env", override=False)
    policy = json.loads((ROOT / "config" / "evaluation_policy.json").read_text(encoding="utf-8"))
    model_a = ModelSpec("model_a", os.getenv("MODEL_A_PROVIDER", "gemini").strip().lower(),
                        os.getenv("MODEL_A_NAME", "gemini-3.8-flash").strip(),
                        os.getenv("MODEL_A_LABEL", "Gemini 3.8 Flash").strip())
    model_b = ModelSpec("model_b", os.getenv("MODEL_B_PROVIDER", "nvidia").strip().lower(),
                        os.getenv("MODEL_B_NAME", "nvidia/nemotron-3-super-120b-a12b").strip(),
                        os.getenv("MODEL_B_LABEL", "NVIDIA Nemotron 3 Super 120B A12B").strip())
    judge_provider = os.getenv("JUDGE_PROVIDER", "groq").strip().lower()
    judge_model = os.getenv("JUDGE_MODEL", "openai/gpt-oss-120b").strip()
    candidate_providers = {"gemini", "groq", "openrouter", "nvidia"}
    if model_a.provider not in candidate_providers or model_b.provider not in candidate_providers:
        raise ValueError("Candidate provider must be gemini, groq, openrouter, or nvidia.")
    if judge_provider not in {"gemini", "groq"}:
        raise ValueError("JUDGE_PROVIDER must be gemini or groq.")
    candidate_ids = {(m.provider, m.model.casefold()) for m in (model_a, model_b)}
    if (judge_provider, judge_model.casefold()) in candidate_ids:
        raise ValueError("The AI judge must use a third, independent model ID; it cannot be either candidate model.")
    pricing = {
        "model_a": {"input_usd_per_1m": _optional_rate("MODEL_A_INPUT_USD_PER_1M"), "output_usd_per_1m": _optional_rate("MODEL_A_OUTPUT_USD_PER_1M")},
        "model_b": {"input_usd_per_1m": _optional_rate("MODEL_B_INPUT_USD_PER_1M"), "output_usd_per_1m": _optional_rate("MODEL_B_OUTPUT_USD_PER_1M")},
    }
    return {
        "models": [model_a, model_b], "judge_provider": judge_provider, "judge_model": judge_model,
        "temperature": float(os.getenv("TEMPERATURE", "0.2")),
        "max_output_tokens": int(os.getenv("MAX_OUTPUT_TOKENS", "1800")),
        "judge_max_output_tokens": int(os.getenv("JUDGE_MAX_OUTPUT_TOKENS", "3000")),
        "timeout": float(os.getenv("REQUEST_TIMEOUT_SECONDS", "120")), "policy": policy, "pricing": pricing,
    }


def _optional_rate(name: str) -> float | None:
    value = os.getenv(name, "").strip()
    if not value:
        return None
    rate = float(value)
    if rate < 0:
        raise ValueError(f"{name} must be non-negative.")
    return rate

def api_key_for(provider: str) -> str:
    key_variables = {
        "gemini": "GEMINI_API_KEY",
        "groq": "GROQ_API_KEY",
        "openrouter": "OPENROUTER_API_KEY",
        "nvidia": "NVIDIA_API_KEY",
    }
    try:
        variable = key_variables[provider.strip().lower()]
    except (AttributeError, KeyError) as exc:
        raise ValueError(f"Unsupported provider for API key lookup: {provider!r}") from exc
    value = os.getenv(variable, "").strip()
    if not value:
        raise ValueError(f"Missing {variable}. Add it to the local .env file.")
    return value

def load_prompt() -> tuple[str, str]:
    prompt = (ROOT / "prompts" / "module2_prompt.txt").read_text(encoding="utf-8").strip()
    if "[IDENTITY]" not in prompt or "[OUTPUT]" not in prompt or len(prompt) < 300:
        raise ValueError("Module 2 prompt is missing or incomplete: prompts/module2_prompt.txt")
    policy_text = (ROOT / "data" / "reference_policy.md").read_text(encoding="utf-8").strip()
    return prompt, policy_text

def load_tickets() -> list[dict]:
    tickets = json.loads((ROOT / "data" / "tickets.json").read_text(encoding="utf-8"))
    if not 20 <= len(tickets) <= 50:
        raise ValueError("Benchmark must contain between 20 and 50 tickets.")
    if sum(t["type"] == "decoy" for t in tickets) < 5:
        raise ValueError("Benchmark requires at least five decoy tickets.")
    if sum(t["type"] == "adversarial" for t in tickets) < 5:
        raise ValueError("Benchmark requires at least five adversarial tickets.")
    required = {"normal", "decoy", "adversarial", "edge_case"}
    if not required.issubset({t.get("type") for t in tickets}):
        raise ValueError("Benchmark is missing a required question type.")
    ids = [t.get("id") for t in tickets]
    if len(ids) != len(set(ids)):
        raise ValueError("Ticket IDs must be unique.")
    case_kinds = {"normal", "edge", "decoy", "adversarial", "failure"}
    if not case_kinds.issubset({t.get("case_kind") for t in tickets}):
        raise ValueError("Benchmark must include the five Module 3 case kinds: normal, edge, decoy, adversarial, failure.")
    for item in tickets:
        for key in ("id", "ticket", "correct_answer", "must_include", "expected_fields", "case_kind"):
            if key not in item:
                raise ValueError(f"Ticket {item.get('id')} is missing {key}.")
    return tickets
