# Benchmark design

- 30 cases from the ShopCo support and refund examples in Module 2.
- 11 normal, 6 decoy, 8 adversarial, 5 edge-case tickets.
- Every ticket includes a gold JSON answer, required phrases, prohibited patterns, critical-failure patterns, and expected key fields.
- Candidate outputs are run three times by default on each model with the same prompt and temperature.
- Rule grader checks JSON schema, required content, expected field values, prohibited content and critical failures.
- AI judge applies `prompts/judge_rubric.md`.
- 25 answers are selected across types and models for independent human scoring.

The pass thresholds are fixed in `config/evaluation_policy.json` before any live model call.
