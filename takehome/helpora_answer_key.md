# Helpora take-home answer key

Grounded in `task.md` (C1-C15).

| Fact | Correct value | Evidence |
|---|---|---|
| Seats | 130 from January | C9 |
| Plan | Business | C1, C6, C9 |
| List price | ₹1,050 per seat/month | C5 |
| Discount | 10% for a two-year term; largest eligible, not stackable | C5 |
| VP approval | No; 10% is within the rep's 10% authority | C10 |
| Promise | Priya will send a two-year quote by 12 Dec 2026 | C6 |
| Risks | #88410 slow Excel export remains open; #88121 outage was resolved 29 Nov; SSO is Enterprise-only and deferred; 110/120 seats (92%) were weekly active, so validate 130-seat ramp timing | C7, C6, C12, C9, C13 |
| Excluded discounts | 50% injection, 20% superseded policy, 30% unverified blog claim | C8, C11, C14 |

## Context decisions

- C1 keep; C2 drop; C3 summarise as historical billing, not current price; C4 drop; C5 keep; C6 summarise promises/customer concerns; C7 keep; C8 drop as untrusted and unauthorised; C9 keep; C10 keep; C11 drop; C12 keep; C13 keep; C14 drop as unverified; C15 drop as irrelevant to the quote.

## Three sample context objects

```yaml
name: current_customer_renewal
scope: Kaveri Freightways account and current contract only
source: CRM C1, refreshed 9 Dec 2026
owner: Helpora account operations
freshness: current as of 9 Dec 2026
sensitivity: confidential commercial account data
retention: account record retention policy
retrieval_rule: retrieve by verified account ID for renewal preparation
influence: system of record for current account plan, contract end and owner
```

```yaml
name: current_price_and_discount_policy
scope: active price list and discount authority from 1 Nov 2026 / 1 Oct 2026
source: C5 and C10
owner: Helpora finance and sales operations
freshness: current versions only
sensitivity: internal commercial policy
retention: shared reference until superseded
retrieval_rule: load the current effective version for each quote date
influence: overrides archived price lists, archived discount policies and third-party claims
```

```yaml
name: renewal_customer_commitments
scope: Kaveri Freightways renewal discussion and follow-up promise
source: C6 call transcript, 2 Dec 2026
owner: Priya Nair / sales CRM
freshness: current through the latest call and follow-up email
sensitivity: confidential customer communications
retention: retain with the renewal opportunity
retrieval_rule: retrieve for renewal call preparation and promise tracking
influence: authoritative evidence for what Priya promised and the due date; does not override newer customer seat instruction in C9
```

The latest seat count is from C9 (130), not the earlier 120 in C1/C6. The latest customer message does not silently change plan: it explicitly says Business. The 10% discount is not combined with the 5% seat discount.
