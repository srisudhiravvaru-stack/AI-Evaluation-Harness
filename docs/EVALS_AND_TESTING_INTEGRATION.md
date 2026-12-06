# Integration of the Evals & AI Testing teaching deck

This update adopts the deck's evaluation workflow while retaining the Module 2 ShopCo benchmark and its pre-registered thresholds.

## The six eval objects

- **Task:** one ticket plus its gold answer and pass conditions.
- **Trial:** one attempt; each task is run at least three times.
- **Grader:** rule-based checks plus an independent rubric-based AI judge; 25 outputs are also human-marked for judge calibration.
- **Transcript:** saved model prompt, ticket input, model output and marks in `transcripts.jsonl`.
- **Outcome:** whether the answer met the agreed task contract. This benchmark does not perform a real refund or a live order-system action.
- **Harness:** the runner that schedules tasks/trials, saves transcripts, grades answers and produces reports.

## Seven-step eval loop

1. Specify measurable expected behaviour and pass rules before the run.
2. Build a labelled 20–50 task golden set and tag five case kinds: normal, edge, decoy, adversarial and failure.
3. Run the baseline and save every transcript.
4. Read wrong answers; write open-code notes, group them into axial failure categories and count them.
5. Change one variable at a time (prompt, model or generation settings).
6. Rerun the same cases with the same graders and compare fixed, newly broken and unchanged tickets.
7. Apply the written release gate; reject failures and promote newly broken/fixed historical cases to regression tests.

## Dataset roles

| Set | Purpose | Lifecycle |
|---|---|---|
| Golden | Measures how good the current version is | 30 labelled cases; run every experiment |
| Regression | Protects against previously fixed mistakes | Starts empty; reviewed failures are promoted here; must pass 100% |
| Production-derived | Keeps the test set representative | De-identified samples only; periodically label and promote useful cases |

## Graders

The deck's four options are represented as a ladder. The rule grader requires the entire output to be one valid JSON object (no fences or surrounding prose), then checks schema/types, enums, exact expected fields, factual cues, policy/prohibited patterns and injected content. Generation failures remain in the schema-compliance denominator. The AI judge uses five atomic criteria with `pass`, `fail`, or `unknown`, and requires a criterion-specific evidence reason; missing reasons cannot earn a pass. A human independently marks 25 answers; calibration includes TPR (human-pass recall) and TNR (human-fail detection), because aggregate agreement can conceal lenient grading. Semantic similarity is documented as an optional helper only; it is not a release grader because similarity alone can reward a fluent but factually wrong answer.

## Reporting and statistics

The run report includes trial pass rate with an approximate confidence interval, type/case-kind/topic breakdowns, exact expected-field accuracy (`refund_status`, `expected_by`, `escalate`), required-factual-cue coverage, JSON-only schema compliance, per-criterion judge diagnostics, P95 latency, estimated token cost per 1,000 outputs when provider prices are configured, failure taxonomy signals, and model recommendation. All attempted candidate outputs are in the schema-compliance denominator; a generation failure is not excluded. It shows both:

- `pass@k`: at least one successful trial for the same task; appropriate when a system may select/retry outputs.
- `pass^k`: every trial for the task passes; the conservative reliability metric for an unattended support chatbot.

The 95% interval uses the teaching deck's approximation `p ± 1.96 × sqrt(p(1-p)/n)`. The distinct task is the sample unit for pass@k/pass^k. Question-by-question comparisons are shown separately because aggregate scores can hide a newly broken case.

Model-written confidence such as "95% sure" is not treated as a measured probability. Repeat-trial agreement is only an empirical stability signal. Thresholds for decisions should reflect the relative costs of false positives and false negatives; uncertain/high-impact cases should be routed to human review.

## Release gate

`config/release_gate.json` stores the deck's additional release gate: regression pass rate 100%; candidate golden 95% CI lower bound no worse than baseline by more than 2 percentage points; no case-kind slice drop greater than 5 points; adversarial pass rate 100%; schema validity at least 99%; P95 latency at most 2.5 seconds; cost at most USD 1.80 per 1,000 outputs. A missing baseline or missing cost measurement is **PENDING, not PASS**. This release gate supplements, rather than silently replaces, the original 80% pre-registered model recommendation threshold.

## One-variable-at-a-time comparison

For prompt changes, hold the model and settings constant. For model comparisons, hold the prompt, task set, graders and generation settings constant. Use `compare` to compare baseline/candidate runs for the same model key and see what was fixed, newly broken or unchanged. The report tracks changes to the prompt hash, candidate model ID, generation settings and golden dataset hash; more than one changed factor fails the one-variable-at-a-time gate. If a change newly breaks a previously passing task, reject it and add the case to regression.
