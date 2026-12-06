# Evaluation datasets

This folder follows the three-set structure from the Evals & AI Testing teaching deck.

- `golden.jsonl`: 30 labelled ShopCo/Module 2 examples; used in every experiment. Each row includes `id`, `input`, `expected`, and `slice` plus the detailed grader metadata.
- `regression.jsonl`: starts empty. After reviewing failures, set `promote_to_regression=yes` for the relevant rows in a run's `failure_review.csv`, then run `promote-regressions`. Every fixed production-facing mistake should become a regression case and the suite should pass at 100% before release.
- `prod_sample.jsonl`: starts empty. Add only de-identified, consented production samples after human review and gold labelling. Remove names, emails, phone numbers, addresses, order IDs, tokens, secrets, payment information and other identifiers. Never paste raw customer data into this repo. Production samples are not automatically sent to a model; first label and review them, then move suitable examples into golden or regression.

`data/tickets.json` remains the canonical source for the current golden set. Run `python -m harness.cli sync-datasets` after making reviewed changes there to regenerate `golden.jsonl`.

Five `case_kind` slices used in reports: `normal`, `edge`, `decoy`, `adversarial`, `failure`. The older `type` field is retained for backwards-compatible calibration and Module 2 topic reporting.
