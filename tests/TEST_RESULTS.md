# Night Watch: Test Results

- **Run:** 2026-12-10 19:53:36 · mode `offline in-process (compiled rules injected)` · 1.8 s wall time
- **Scenarios:** 12/12 fully passing
- **Checks (spec-derived):** 887/887 passed (100.0%)
- **Checks resting on an open assumption** (multi-rule combine policy): 5/5 agree with `RULE_COMBINE=severity`

Every graded field of every response counts as one check, the same way the grader counts them. Expected answers were worked out by hand from the spec. They were never taken from the service's own output.

## By scoring dimension

| Dimension | Marks | Checks passed | Pass rate | Indicative marks |
|---|---:|---:|---:|---:|
| Facts & features | 18 | 174/174 | 100.0% | 18.0 |
| Rule engine | 14 | 105/105 | 100.0% | 14.0 |
| Concurrency | 12 | 190/190 | 100.0% | 12.0 |
| Out-of-order | 12 | 82/82 | 100.0% | 12.0 |
| Consequences | 12 | 34/34 | 100.0% | 12.0 |
| Ledger | 10 | 129/129 | 100.0% | 10.0 |
| Idempotency | 9 | 38/38 | 100.0% | 9.0 |
| Validation | 7 | 77/77 | 100.0% | 7.0 |
| Isolation | 6 | 58/58 | 100.0% | 6.0 |
| **Total** | **100** | **887/887** | **100.0%** | **100.0** |

> The indicative marks only show how the local checks are spread across dimensions. Hidden nights and real LLM compilations will differ.

## By scenario

| Scenario | What it covers | Deliveries | Checks | Result | Time |
|---|---|---:|---:|:---:|---:|
| N0 Night 0 baseline | Official P-03 night: OOO wave, RULES_UPDATE, HOLD by R-ATO-03. | 7 | 40/40 | PASS | 0.06 s |
| L1 Ledger basics | Credits, insufficient funds, exact-balance debit, INTERNAL credits receiver. | 11 | 63/63 | PASS | 0.01 s |
| E1 Rule engine order | Tie broken by id (R-A before R-B), stop, disabled rule ignored (and its facts), default HOLD after RULES_UPDATE. | 7 | 37/37 | PASS | 0.00 s |
| R1 Rule-language traps | 32 single-leaf/nested conditions on one TRANSFER: missing facts, strict types, empty lists, NFC, undefined facts. | 7 | 45/45 | PASS | 0.01 s |
| F1 Feature windows & keys | 36 facts on two probe events, 1 s apart, straddling window edges. | 11 | 132/132 | PASS | 0.01 s |
| H1 Holds, verdicts & freeze | Capacity per Dhaka hour, FRAUD release, LEGIT INTERNAL capture, confirmed payee, freeze, money-in to frozen. | 18 | 107/107 | PASS | 0.01 s |
| O1 Out-of-order & idempotency | Reverse-order wave, 2-slot gap given up after 1500 ms, stale late copies, duplicates after a rule change. | 15 | 80/80 | PASS | 1.61 s |
| O2 RULES_UPDATE out of order | RULES_UPDATE (seq 3) arrives before the TRANSFER (seq 2) it follows; seq 2 must use the old rules. | 6 | 33/33 | PASS | 0.05 s |
| V1 Validation | Every 400 code, 400s keep the seq free, SESSION_START duplicates. | 33 | 87/87 | PASS | 0.02 s |
| C1 30-request burst | 30 BILL_PAY of 100 on a 1000 balance, shuffled, no stagger: exactly 10 approved, never overdrawn. | 32 | 190/190 | PASS | 0.02 s |
| I1 Isolation | Two concurrent nights share account/customer ids; features and balances must not leak. | 10 | 61/61 | PASS | 0.04 s |
| X1 Uncompilable rule | Offline: no LLM, uncached text. The service must still ACK in time (422 is never the expected answer). | 2 | 12/12 | PASS | 0.00 s |

## Latency (per `/decide` call)

| requests | min | median | p95 | max | grader limit |
|---:|---:|---:|---:|---:|---:|
| 159 | 0.3 ms | 0.6 ms | 14.1 ms | 1502.3 ms | 8000 ms |

The maximum comes from the gap-timeout test, which waits 1500 ms by design.

## Failures

None. Every spec-derived check passed.

## Assumption-dependent checks

The documents don't say how several matched non-stop rules combine. These checks expect the service's current policy, where the strictest decision wins (`severity`).

| Scenario | seq | field | expected | got | ok |
|---|---:|---|---|---|:---:|
| E1 Rule engine order | 3 | `decision` | `"HOLD"` | `"HOLD"` | yes |
| E1 Rule engine order | 3 | `reason_codes` | `["MULE_ACTIVITY"]` | `["MULE_ACTIVITY"]` | yes |
| E1 Rule engine order | 3 | `balance_after` | `98000` | `98000` | yes |
| E1 Rule engine order | 4 | `balance_after` | `97500` | `97500` | yes |
| E1 Rule engine order | 6 | `balance_after` | `97400` | `97400` | yes |

## Live LLM compile suite

Model `gemini-2.5-flash`, with 4 Gemini key(s) and OmniRoute off. Each case runs the service's own compile path, with `COMPILE_BUDGET_S=6.0` and `LLM_ATTEMPT_TIMEOUT_S=3.0`. The cases run 4 at a time, the way a SESSION_START compiles its rules.

| # | Case | Result | Time | Detail |
|---:|---|:---:|---:|---|
| 1 | Night 0 R-2 / R-ATO-02 (outcome first) | PASS | 2.68 s |  |
| 2 | Night 0 R-2 / R-ATO-03 | PASS | 2.27 s |  |
| 3 | distinct senders, this one included | PASS | 2.29 s |  |
| 4 | plain-word enums | PASS | 2.27 s |  |
| 5 | contains_any with Bangla | PASS | 5.86 s |  |
| 6 | not over a both-group | PASS | 2.91 s |  |
| 7 | gt + none of (one element) | PASS | 2.81 s |  |
| 8 | small card payments + freeze | PASS | 2.49 s |  |
| 9 | dormant | PASS | 1.58 s |  |
| 10 | type trap: the number 1 | PASS | 3.54 s |  |
| 11 | type trap: the string | PASS | 4.95 s |  |
| 12 | is missing or null | ERROR | 6.17 s | LLMUnavailable: gemini: key#3: ReadTimeout: ; key#1: ReadTimeout:  |
| 13 | undefined fact | PASS | 2.56 s |  |
| 14 | undefined window (failed logins 15 m) | ERROR | 5.90 s | LLMUnavailable: gemini: key#2: ReadTimeout:  |
| 15 | look-alike: 60 m count vs sum incl. | PASS | 2.19 s |  |
| 16 | empty list / empty group | ERROR | 6.48 s | LLMUnavailable: gemini: key#3: ReadTimeout: ; key#2: ReadTimeout:  |
| 17 | beneficiary minutes + lt | PASS | 2.74 s |  |
| 18 | negative number + neq | PASS | 1.50 s |  |

**15/18 compiled correctly.** Compile time: median 2.74 s, max 6.48 s (limit: 8 s for the whole request).

