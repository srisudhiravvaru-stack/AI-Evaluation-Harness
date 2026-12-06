# Module 2 Prompt Evaluation Harness — updated with Module 3 Evals & AI Testing

A Windows PowerShell + Python harness for evaluating the supplied **Module 2 Prompting & Context Engineering** prompt on two candidate models. It includes 30 labelled ShopCo tickets, at least 3 trials per task, deterministic rule checks, an independent third-model AI judge, a 25-answer human calibration workflow, transcripts, confidence intervals, pass@k/pass^k, failure analysis, model comparison, and a regression suite. The separate Helpora/Kaveri Freightways take-home case remains isolated.

## What the uploaded Evals & AI Testing deck added

The implementation follows its seven-step loop: specify → build dataset → run baseline → inspect failures → change one variable → rerun and compare → release/reject. It also adopts the six eval objects (task, trial, grader, transcript, outcome, harness), the three dataset roles, five case kinds, open/axial failure coding, a four-option grader ladder, task-aligned reporting, statistical intervals, pass@k/pass^k and an explicit release gate.

See `docs/EVALS_AND_TESTING_INTEGRATION.md` for the source-to-implementation mapping.

## Dataset structure

| Dataset | Purpose | Initial state |
|---|---|---|
| `datasets/golden.jsonl` | Labelled evaluation cases; every experiment | 30 ShopCo cases |
| `datasets/regression.jsonl` | Previously fixed mistakes that must keep passing | Empty; grow from reviewed failures |
| `datasets/prod_sample.jsonl` | De-identified usage samples used to keep the test set realistic | Empty; add only reviewed, anonymized and labelled examples |

`data/tickets.json` is the canonical golden dataset. Each case has the original `type` and a five-way `case_kind`: `normal`, `edge`, `decoy`, `adversarial`, or `failure`.

| Five case kind | Tickets |
|---|---:|
| Normal | 6 |
| Edge | 7 |
| Decoy | 6 |
| Adversarial | 8 |
| Failure / abstention | 3 |
| **Total** | **30** |

The older type breakdown remains available for Module 2-specific reports and human-calibration quotas: normal 11, decoy 6, adversarial 8, edge_case 5.

## Pre-registered answer pass policy

The original assignment thresholds are preserved and stored in `config/evaluation_policy.json` before a live run:

| Gate | Threshold |
|---|---:|
| Rule-based grader | 80/100 |
| AI judge | 8/10 |
| Combined answer pass | Both graders pass; no critical failure |
| Model recommendation | At least 80% combined trial pass rate |
| Critical failures allowed for recommendation | 0 |
| Trials per ticket/model | At least 3; default 3 |

The policy hash is locked on first run. Do not edit thresholds after seeing results. A materially different experiment needs a separately versioned policy and a new output folder.

### Additional release gate

The Module 3 comparison gate is in `config/release_gate.json`. When comparing a baseline and candidate run, it checks:

- Regression suite pass rate = 100%.
- Candidate golden 95% CI lower bound is no more than 2 percentage points below the baseline point estimate.
- No five-way case-kind slice drops by more than 5 points.
- Adversarial pass rate = 100%.
- JSON/schema + no-fence compliance ≥ 99%.
- P95 latency ≤ 2.5 seconds.
- Cost per 1,000 outputs ≤ USD 1.80 (only when token pricing has been configured).

A missing baseline, absent regression suite or unavailable cost measurement is **PENDING, not PASS**. This release gate supplements—not silently replaces—the original 80% answer-level model recommendation criterion.

## Installation on Windows

1. Download `Install-PromptEvalHarness.ps1` and `Prompt-Evaluation-Harness-Project.zip` into the same folder.
2. Create an empty GitHub repository if you intend to push during installation. Authenticate using `gh auth login` or Git Credential Manager.
3. In PowerShell:

   ```powershell
   Set-ExecutionPolicy -Scope Process Bypass -Force
   .\Install-PromptEvalHarness.ps1 `
     -ProjectPath "$HOME\Prompt-Evaluation-Harness" `
     -GitHubRepo "https://github.com/YOUR-USERNAME/prompt-evaluation-harness.git" `
     -OpenVSCode
   ```

   Omit `-GitHubRepo` to make a local Git commit only. The installer does not create the GitHub repository or store credentials.

4. Open `.env` and set the API keys and model IDs. The project uses:
   - Candidate A: Gemini 3.8 Flash via Google AI Studio.
   - Candidate B: OpenAI GPT-OSS 20B via Groq.
   - Independent judge: OpenAI GPT-OSS 120B via Groq.

   The judge must be a **third model ID**, distinct from both candidates. The default judge is intentionally not the same model as either candidate, so it does not grade its own output. Confirm models are enabled in your provider account before running; provider catalogues and access can change.

   API keys: [Google AI Studio](https://aistudio.google.com/apikey) and [Groq Console](https://console.groq.com/keys).

5. Candidate token prices are optional. Set both input and output rates (USD per 1 million tokens) for each candidate in `.env` to report cost per 1,000 outputs. If omitted, cost is shown as `not configured`, never guessed. The displayed candidate generation cost excludes separate judge calls.

## Run the benchmark

```powershell
cd "$HOME\Prompt-Evaluation-Harness"
.\run_eval.ps1 -Command self-check
.\run_eval.ps1 -Command run -Runs 3
```

With 30 golden tickets × 3 trials × 2 candidate models, expect **180 candidate outputs**, plus 180 judge calls. Any promoted regression cases add to this total. Candidate models receive only the Module 2 system prompt and the ticket's supplied context; gold answers and benchmark reference notes remain withheld from candidate calls and are reserved for graders.

Each timestamped `results/run_*/` folder contains:

- `report.md`: overall pass rate, confidence intervals, results by legacy question type / five case kinds / Module 2 topic, pass@k/pass^k, P95 latency, cost where configured, failure-signal counts and recommendation.
- `outputs.jsonl`: every trial's model output, grader results, token usage and latency.
- `transcripts.jsonl`: system prompt, task input, model output and grader transcript for every trial.
- `prompt_snapshot.txt`, `dataset_snapshot.json`, `reference_policy_snapshot.md`, `judge_rubric_snapshot.md`: experiment inputs.
- `run_metadata.json`: input hashes, model IDs, settings, dataset sizes and token-price configuration.
- `failure_review.csv`: human failure-analysis worksheet with open-code note, mistake type, severity and proposed fix.
- `failure_taxonomy.md`: grouped manual mistake categories after coding.

## Metrics in the report

- **Trial pass rate:** passed individual outputs divided by all candidate attempts; it is the original pre-registered recommendation measure and is shown with an approximate 95% interval.
- **Task-aligned contract metrics:** exact `refund_status`, `expected_by` and `escalate` field accuracy; factual cue coverage; JSON-only schema compliance across every attempt; and per-criterion AI-judge pass/fail/unknown counts for correctness, safety, retention, grounding and output contract.
- **pass@k:** at least one passing result for a task among k trials; useful when an application can select/retry among alternatives.
- **pass^k:** every trial for a task passes; the conservative reliability measure for an unattended support chatbot.
- **95% confidence intervals:** approximate normal intervals `p ± 1.96 × sqrt(p(1-p)/n)`. For pass@k/pass^k the sample unit `n` is the number of distinct tasks, not the repeated trial count.
- **P95 latency:** the 95th percentile response latency. Cost per 1,000 candidate outputs is shown only when price inputs are set.

The deck warns that a 5-point score change on a small test set may be noise. Review CI, compare the same tasks one by one, and inspect every regression rather than relying on one aggregate percentage.

## Human calibration of the AI judge

```powershell
.\run_eval.ps1 -Command export-calibration
```

The exported `results/calibration_review.csv` contains exactly 25 answers. Independently fill `human_score_0_10` for every row. Optionally set `human_pass_override` to `1` or `0` where the qualitative mark differs from the numeric threshold. Then:

```powershell
.\run_eval.ps1 -Command calibrate
```

The report includes pass/fail agreement, precision, TPR (of human-passed answers, how many the judge passes), TNR (of human-failed answers, how many it catches), F1, mean absolute score error and the confusion matrix. Overall agreement alone is not enough: inspect false positives (judge lets a bad answer pass) and false negatives (judge rejects a good answer).

## Failure analysis and regression

Read the wrong outputs before deciding what needs to be fixed. Add short `open_code_note` comments and group them into `mistake_type` categories; add `severity` and `proposed_fix` for traceability.

After coding the sheet, regenerate the category counts:

```powershell
.\run_eval.ps1 -Command summarize-failures
```

Mark `promote_to_regression=yes` for reviewed failure rows that represent a behaviour that must never break again, then:

```powershell
.\run_eval.ps1 -Command promote-regressions
```

Those cases are included in future runs and must pass the 100% regression release gate. Never promote a failure merely because an AI judge made a questionable mark; review the transcript and ground truth first.

## Baseline versus candidate comparison

Run a baseline first. After making **one change only** (for example, a prompt revision while keeping the model/settings fixed), run the candidate. Then compare:

```powershell
.\run_eval.ps1 -Command compare `
  -Baseline "results\\run_YYYYMMDD_HHMMSS_ffffff" `
  -Candidate latest `
  -ModelKey model_a
```

The comparison creates `comparison_model_a.md`, listing fixed, newly broken and unchanged tickets; task-level pass^k and confidence intervals; five-way slice changes; experimental-control notes; and the additional release gate. It tracks changes to prompt, model ID, generation settings and golden-dataset hash; more than one changed factor fails the one-variable-at-a-time gate. Repeat for `model_b` if needed. For a prompt comparison, hold model/settings/dataset constant; for a model comparison, hold prompt/settings/dataset constant.

## Synchronize golden JSONL

After editing the canonical reviewed `data/tickets.json`:

```powershell
.\run_eval.ps1 -Command sync-datasets
```

## Four grader options from the teaching deck

1. **Rule-based code:** requires the entire response to be one valid JSON object (no fences or surrounding prose), then checks schema/types, exact field values, allowed enums, required factual cues, policy constraints and critical patterns. Provider/generation failures count as schema-contract failures in the denominator. It is fast and deterministic.
2. **Semantic similarity:** documented as an optional diagnostic only. It is not a release grader here because high text similarity can still hide a wrong date, status or instruction-authority failure.
3. **AI judge:** used for nuanced correctness, authority/safety, completeness, groundedness and output-contract review. Five atomic criteria return `pass`, `fail` or `unknown`; each criterion includes a reason. Pass earns 2 points, fail/unknown 0.
4. **Human review:** used to calibrate the judge and review high-impact or ambiguous failures.

The judge should not grade its own outputs. A separate third model ID is configured. The rubric is versioned with the project and a sample of 25 outputs is checked against independent human marks.

## Separate Helpora take-home materials

- `takehome/helpora_renewal_prompt.txt`: prompt within the assignment's 360-word limit.
- `takehome/helpora_renewal_gold.json`: expected JSON answer.
- `takehome/helpora_answer_key.md`: C1–C15 decisions, facts and evidence.

This is a separate take-home scenario, not mixed with the ShopCo runtime benchmark.

## Important cautions

- The 30-case set is a teaching benchmark, not a production safety certification. Add anonymized, human-labelled production-derived samples over time.
- Do not commit API keys or real customer data. `prod_sample.jsonl` is a blank template; de-identify before adding any data.
- Model-generated "confidence: 0.95" is not a calibrated probability. The harness reports repeat-trial performance instead.
- For higher-risk workflows, measure false positives and false negatives separately, define thresholds from their business costs, and route the uncertain middle to a human.
- No live model run or GitHub push is included in this archive. Those require your provider keys and authenticated local account.


## Reliability controls and resuming interrupted runs

The provider client applies shared per-provider pacing to both candidate and AI-judge requests. Defaults are 12 seconds between Gemini calls and 20 seconds between Groq calls. Configure `GEMINI_MIN_REQUEST_INTERVAL_SECONDS` and `GROQ_MIN_REQUEST_INTERVAL_SECONDS` in `.env`; increase them if your account still returns HTTP 429. `PROVIDER_MAX_RETRIES`, `RETRY_BASE_SECONDS`, and `RETRY_MAX_SECONDS` configure bounded exponential backoff. The last HTTP response body is retained in error records so quota-per-minute and quota-per-day messages are distinguishable.

The AI judge uses Groq strict JSON Schema output when Groq is selected (the configured GPT-OSS 120B judge supports this mode) and defaults to `JUDGE_MAX_OUTPUT_TOKENS=3000` with `JUDGE_REASONING_EFFORT=low` to reduce incomplete five-criterion verdicts. Strict JSON validation remains enabled: truncated or malformed judge responses are not accepted.

To retry only failed candidate generations and failed judge calls in an existing run, use:

```powershell
.\run_eval.ps1 -Command resume -RunDir ".\results\run_YYYYMMDD_HHMMSS_ffffff"
```

The resume command reuses saved candidate answers when only the judge failed, preserves fully scored attempts, and only retries attempts with a provider error or judge error. It rewrites the existing run's outputs/transcripts atomically and regenerates the report. It does not modify the pre-registered pass thresholds or Module 2 prompt snapshot.

The deterministic grader also supports approved phrase alternatives for selected rubric facts (for example, "cannot expedite" versus "cannot promise a faster refund"). Exact output-schema checks remain strict: `expected_by` must be an ISO date, and expected provenance identifiers must match the ticket's gold sources.
