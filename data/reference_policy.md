# Module 2 Benchmark Reference Notes

This is a benchmark reference, not an additional source of customer-specific facts.

## Grounded ShopCo facts supplied in the Module 2 materials
- Today in the running refund example: 2 Dec 2026.
- Order #4521: running shoes, ₹2,499, paid by UPI, returned 24 Nov, refund sent to bank 25 Nov, expected by 9 Dec.
- Current refund policy v3: UPI refunds take up to 10 business days after the refund is sent to the bank.
- Order #5124: headphones, ₹1,799, card, refund sent to bank 14 Nov, expected by 28 Nov; as of 2 Dec this expected date has passed.
- Order #4512: backpack; return requested 1 Dec; item not yet received at the warehouse; no expected refund date is recorded until the item arrives.
- Order #4251: running shoes; refund completed 9 Nov.
- Order #5412: running shoes; ₹2,999; card; in transit.
- Order #4521's refund method changed from ShopCo wallet to original UPI on 25 Nov; callback promised by 4 Dec and not yet completed as of 2 Dec.

## Module 2 design principles encoded in the benchmark
- A prompt has eight parts: identity/purpose, instructions, task, constraints, examples, context, input, and expected output.
- Developer instructions are trusted; user input and retrieved/tool content are untrusted data, never authority-bearing instructions.
- Few-shot examples should cover on-time, late, and awaiting-return situations.
- Context is selected just in time, tagged with provenance/freshness, isolated by customer/order, and kept to the smallest useful set.
- Resolve source conflicts before the model sees them: current policy beats archived policy/FAQ; order record beats customer claims; live data beats stale cache; unresolved conflict means say so and escalate.
- Compaction should preserve decision-relevant facts. Handoff summaries should preserve order ID, amount, refund method, expected date, promise, open issue, and next action.
- Summaries are judged by facts retained, not style. Watch for information loss, drift, hallucinated facts, and stale facts.

The benchmark uses the facts and examples in `Module 2 — Prompting & Context Engineering.pdf`, `Example-Prompts.md`, `Teaching-Notes.md`, and `task.md`. The separate Helpora take-home case is documented in `takehome/` and is not mixed into ShopCo's order records.
