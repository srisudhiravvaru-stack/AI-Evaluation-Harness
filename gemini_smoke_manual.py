from dotenv import dotenv_values
from harness.config import ROOT, load_settings, api_key_for
from harness.providers import call_text_with_metadata

file_key = dotenv_values(ROOT / ".env").get("GEMINI_API_KEY", "")

load_settings()
effective_key = api_key_for("gemini")

def suffix(value):
    return f"...{value[-4:]}" if value else "<missing>"

print(".env key suffix:", suffix(file_key))
print("Harness key suffix:", suffix(effective_key))

if not file_key or effective_key != file_key:
    raise SystemExit(
        "STOP: The harness is not using the Gemini key stored in .env."
    )

print("Sending one Gemini smoke test...")

result = call_text_with_metadata(
    provider="gemini",
    model="gemini-3.8-flash",
    api_key=effective_key,
    system_text="Answer briefly and literally.",
    user_text="Reply with exactly: GEMINI_OK",
    temperature=0.2,
    timeout=120.0,
    max_output_tokens=512,
)

print("Gemini response:", result.text)
print("Latency (ms):", result.latency_ms)


