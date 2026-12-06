# Recovering the first benchmark run

The first run produced 15/90 Gemini candidate answers and 69/90 Groq candidate answers. The failure-review export shows 75 candidate-generation errors for Gemini (74 HTTP 429 and one timeout) and 21 candidate-generation HTTP 429 errors for Groq. Of the 84 generated answers, 53 AI-judge attempts did not produce a judge score: 45 judge HTTP 429 responses and 8 incomplete/malformed JSON responses.

This does not establish that either model has a low answer-quality pass rate. It establishes that the first run had insufficient provider and judge coverage for a valid comparison.

## Patch behavior

- Adds shared per-provider pacing, so candidate and judge calls consume the same provider interval.
- Retries transient 408/425/429/5xx and network/timeout failures with bounded exponential backoff, honoring `Retry-After` when supplied.
- Includes the provider's response body and available rate-limit headers in final HTTP errors to help distinguish RPM/TPM/RPD limits, quota exhaustion and account/model errors.
- Uses Groq strict JSON Schema output for the GPT-OSS 120B judge, with a larger output allowance and low reasoning effort.
- Corrects two overly literal phrase checks while preserving strict ISO-date, structured-field and exact source-provenance checks.
- Adds `resume`, which reuses saved candidate answers when only judging failed and retries candidate generations only when no output was saved.

## Apply from PowerShell

Download `Prompt-Evaluation-Harness-Project.zip` and `Apply-HarnessReliabilityPatch.ps1` into the same folder. Then from the VS Code PowerShell terminal run:

```powershell
Set-ExecutionPolicy -Scope Process Bypass -Force
.\Apply-HarnessReliabilityPatch.ps1
```

The script defaults to the project path used in this workflow. It creates a timestamped `.backups` folder, preserves `.env`, the Module 2 prompt and existing result folders, then updates only source code/tests/docs and reliability settings.

Run the offline tests:

```powershell
Set-Location "D:\UserFiles\Desktop\Prompt-Evaluation-Harness-Project\Prompt-Evaluation-Harness"
.\.venv\Scripts\Activate.ps1
python -m pytest -v
.\run_eval.ps1 -Command self-check
```

Resume the original run in place:

```powershell
.\run_eval.ps1 -Command resume -RunDir ".\results\run_20261206_142002_883719"
```

The resume command regrades saved candidate text using the corrected deterministic checks, reuses successful judge outputs, calls the judge again where the judge failed, and retries candidate generation only for records whose candidate call failed. It does not change the policy thresholds or the saved prompt snapshot. The default pacing is intentionally conservative: 12 seconds between Gemini requests and 20 seconds between Groq requests, shared across candidate and judge calls.

## If HTTP 429 continues

Check Google AI Studio's project-specific **Rate limits** and **Usage** dashboards, and Groq's **Limits** page. Request limits vary by model, account/project tier and time window; increasing the delay will not fix an exhausted daily quota or a billing/account restriction. Keep the complete HTTP response body when reporting the next failure.
