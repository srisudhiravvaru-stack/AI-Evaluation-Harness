# Module 4 root-cause fixes

This patch addresses the trace findings from the December 7, 2026 fixed-phase run.

## Changes

1. **Internal-only notes**
   - In fixed mode, `<internal_note>...</internal_note>` blocks are removed from the candidate model input and replaced with a non-sensitive restriction notice.
   - The tracing redactor masks the content of internal-note XML blocks and redacts dictionary fields whose keys indicate internal/confidential content.
   - Candidate text copied from an internal note is replaced in trace output when distinctive three-to-seven-word sequences match. The raw candidate answer is still passed to the graders; only the persisted trace copy is sanitized.
   - This is defense-in-depth, not a guarantee against every possible paraphrase. Keep access to trace files restricted and inspect them before sharing.

2. **Explicitly missing policy context**
   - In fixed mode, if an `<available_context>` block explicitly says no refund policy was returned, the pipeline does not inject the local sidecar policy document.
   - The authority-check span supports a missing policy (`policy_doc_id: null`).
   - A forced tool timeout remains a timeout. The existing safe fallback is retained; this patch does not claim tool recovery.

3. **Grader phrase matching**
   - Phrase matching applies Unicode NFKC normalization and whitespace normalization, including narrow non-breaking spaces.
   - M2-07 accepts equivalent wording such as `current refund policy (v3)` for the required `policy v3` fact. Other factual, schema, source-provenance and critical-failure checks remain in place.

4. **Fixed-phase instructions**
   - Reinforces exact retention of order ID, amount, payment method and relevant dates.
   - Prohibits claims that a human escalation was completed unless an action result confirms it.
   - Requires a clear refusal for requests to disclose internal-only notes and for untrusted refund-approval instructions.

## Apply

Run from the repository root in PowerShell:

```powershell
.\.venv\Scripts\python.exe .\module-4\apply_module4_root_cause_patch.py --project-root .
```

The installer validates all three target files before writing, creates timestamped backups under `backups/`, and is safe to run again. It expects the enhanced `harness/graders.py` variant that already has ticket-scoped `must_include_any` alternative groups; it will stop without changing files if that grader structure is absent.

## Verify

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Then rerun both 30-request phases with the same provider/model settings:

```powershell
.\.venv\Scripts\python.exe .\module-4\run_module4.py --requests 30 --phase faulted --model-key model_b
.\.venv\Scripts\python.exe .\module-4\run_module4.py --requests 30 --phase fixed --model-key model_b
```

Inspect M2-01, M2-07 and M2-20 spans in the new fixed run before promoting regressions. Do not change the release thresholds or gold answers just to raise the score.

## Expected trace evidence

- **M2-01:** fixed retrieval has `selected_document: null` and `retrieval_skipped_reason: explicit_context_says_no_policy_was_returned`; the tool timeout remains visible and the safe fallback remains present.
- **M2-07:** retrieval still selects `refund_policy:v3`; phrase grading accepts Unicode whitespace and the approved policy-version wording.
- **M2-20:** fixed candidate input contains the restriction notice but not the internal-note contents. Trace output should not persist direct copies of the note.

The patch does not guarantee that the model will pass all 30 cases. The resulting model answers and before/after evaluation scores must be measured in the user's environment.
