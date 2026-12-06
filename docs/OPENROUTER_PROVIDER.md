# OpenRouter candidate provider

This patch adds OpenRouter as a candidate provider to the Prompt Evaluation Harness. It keeps the existing Gemini integration, Groq candidate support, and Groq AI judge.

The installer configures Candidate A to the fixed model ID:

`baidu/ernie-5.5-flash-preview:free`

This fixed model ID is preferable to `openrouter/free` for a benchmark because `openrouter/free` can route different requests to different underlying models. You can change `MODEL_A_NAME` to another fixed model ID from the OpenRouter catalogue if you choose a different model.

If you specifically want to keep **Gemini 3.8 Flash** as Candidate A while routing through OpenRouter, change the model settings in `.env` to:

```env
MODEL_A_PROVIDER=openrouter
MODEL_A_NAME=google/gemini-3.8-flash
MODEL_A_LABEL=Gemini 3.8 Flash via OpenRouter
```

That OpenRouter listing is currently paid (listed at $0.75 per million input tokens and $3.75 per million output tokens) and requires available OpenRouter credits. It is served through Google AI Studio and Google Vertex with provider routing/failover. It is not the free ERNIE model selected by the installer. Check the current model page and your balance before using it.

OpenRouter uses the OpenAI-compatible Chat Completions endpoint:

`https://openrouter.ai/api/v1/chat/completions`

The key is sent as `Authorization: Bearer ...` and is read from `OPENROUTER_API_KEY` in `.env`.

## Free-model quota and retry behavior

OpenRouter currently documents 20 requests/minute and 50 requests/day for `:free` model variants when the account has purchased less than $10 in lifetime credits. Accounts that have purchased at least $10 in credits have a 1,000 requests/day free-model ceiling. Provider-specific limits can still apply. OpenRouter also documents that failed free-model requests count toward the daily cap.

To avoid spending the daily free allowance on repeated failed calls, the installer sets:

- `OPENROUTER_MIN_REQUEST_INTERVAL_SECONDS=4` (15 requests/minute, below the documented 20 RPM platform cap)
- `OPENROUTER_MAX_RETRIES=0` (one attempt per call; failed attempts are not looped)

You can increase `OPENROUTER_MAX_RETRIES` to `1` if you prefer one retry for transient errors, but it may consume another free-model request. The project-wide `PROVIDER_MAX_RETRIES` continues to control Gemini and Groq.

Check the current account allowance at `https://openrouter.ai/api/v1/key` or in your OpenRouter activity/limits dashboard. Free-model caps are account-level; creating more keys does not increase them.

## Benchmark integrity

Do not resume the existing Gemini run with OpenRouter settings. `resume` intentionally loads model specifications saved in the original run metadata. The original run remains a Gemini run and should be preserved for audit history.

After this patch, start a **new** benchmark run. It will compare the configured OpenRouter candidate against the existing Groq GPT-OSS-20B candidate, with the existing independent Groq GPT-OSS-120B judge. This is a new experiment, not a continuation of the Gemini-vs-Groq comparison.

## Verification

Run:

```powershell
python -m pytest -v
python .\openrouter_smoke_manual.py
```

Only after the smoke test prints `OPENROUTER_OK`, start the new benchmark:

```powershell
.\run_eval.ps1 -Command run
```

Do not paste the API key into a terminal command or commit `.env`. Enter the key only in the local `.env` file.
