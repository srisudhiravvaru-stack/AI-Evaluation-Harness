from harness.config import api_key_for, load_settings
from harness.providers import call_text_with_metadata

settings = load_settings()
model = settings["models"][0]
if model.provider != "openrouter":
    raise SystemExit(f"Candidate A is configured as {model.provider!r}, not openrouter.")
api_key = api_key_for("openrouter")
print("OpenRouter key suffix:", f"...{api_key[-4:]}" if api_key else "<missing>")
print("Configured model:", model.model)
print("Sending one OpenRouter smoke test...")
result = call_text_with_metadata(
    provider="openrouter",
    model=model.model,
    api_key=api_key,
    system_text="Answer briefly and literally.",
    user_text="Reply with exactly: OPENROUTER_OK",
    temperature=0.1,
    timeout=settings["timeout"],
    max_output_tokens=128,
)
print("OpenRouter response:", result.text)
print("Latency (ms):", result.latency_ms)
