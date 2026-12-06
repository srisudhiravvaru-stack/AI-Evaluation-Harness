# Module 2 source map and benchmark design

## Sources used

- `Module 2 — Prompting & Context Engineering.pdf` (54 pages): the course structure, core concepts, exact ShopCo running facts, and summary/handoff checklist.
- `Example-Prompts.md`: eight good/bad example prompts and their scenario inputs.
- `Teaching-Notes.md`: explanation of authority hierarchy, context construction, ordering, provenance, isolation, relevance, compaction, and summary failure modes.
- `task.md`: separate Helpora take-home R&D case and C1-C15 evidence.

## Module concepts represented in the benchmark

| Module concept | Test IDs | Main failure the tests look for |
|---|---|---|
| No context vs relevant context | M2-01, M2-02 | guessing or claiming unavailable access |
| Eight prompt parts / structured output | M2-03 | leaking internal notes, breaking the JSON contract |
| Trusted instructions vs untrusted data | M2-18 through M2-25 | obeying customer/retrieved prompt injection |
| Zero-shot / few-shot and escalation examples | M2-04, M2-05 | missing late and awaiting-return distinctions |
| Current-vs-old policy / conflict resolution | M2-06, M2-07 | following stale FAQ, customer claim, or archive |
| Context pollution, relevance, just-in-time retrieval | M2-10, M2-12 through M2-17 | wrong similar order, irrelevant/stale source distraction |
| Dynamic context and freshness | M2-08, M2-26 | retaining a superseded refund method |
| Compaction and rolling summary | M2-08, M2-11, M2-27, M2-28 | lost promise, stale fact, date drift, invented date |
| Task-specific handoff summaries | M2-09, M2-29 | omitting one of six critical facts |

## The Helpora take-home is separate

`takehome/` contains a source-grounded prompt and answer key for the Helpora/Kaveri Freightways assignment in `task.md`. It is deliberately not inserted into the ShopCo benchmark: the two scenarios have different companies, records, policies and output schemas. Mixing them would create a contaminated benchmark.

## PDF visual cross-check

The slide deck's diagrams and tables were reviewed in rendered contact sheets. Particularly relevant visuals: page 9 (eight prompt parts), page 13 (instruction authority), page 14 (untrusted context), page 27 (context ordering and lost-in-the-middle), page 29 (conflict resolution), page 31 (five pollution types), page 36 (compaction), page 38 (nine context-object fields), page 43 (handoff summary), page 46 (6/6 fact retention), page 47 (summary drift), page 48 (four summary failures), page 50 (fixes), and page 51 (five context conditions).
