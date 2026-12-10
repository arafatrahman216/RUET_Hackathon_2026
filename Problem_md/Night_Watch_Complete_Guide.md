# Night Watch — Complete Hackathon Guide

RUET CSE Fest 2K27 · BYTE CITY AI Hackathon · Mission 01 (Online Preliminary)
Build window: **Thu 10 Dec 2026, 6:00 PM – 10:00 PM (BST, UTC+06:00)** · Submissions lock at 10:00 PM.

> Single-file guide converted from: `Night_Watch_Problem_Statement.pdf`, `Night_Watch_Rule_Language.pdf`, `Night_Watch_Night_0.json`.
> A third PDF, *Participant Guidelines* (rules of conduct + submission form), is referenced by the statement but **was not in the problem_set folder**. Read it from the organizers.

## Contents

- [Overview: end goal, deliverables, timeline, top pitfalls](#end-goal-one-paragraph)
- [Part 1 · Problem Statement](#part-1--problem-statement)
- [Part 2 · The Rule Language](#part-2--the-rule-language)
- [Part 3 · Keyword Table](#part-3--keyword-table)
- [Part 4 · Night 0 End-to-End Walkthrough](#part-4--night-0-end-to-end-walkthrough)
- [Part 5 · Build Notes, Checklist & Deliverables](#part-5--build-notes-checklist--deliverables)
- [Appendix: JSON examples](#appendix--json-examples)

## End goal (one paragraph)

Deploy **one public HTTPS service** with `GET /health` and `POST /decide`. A grader streams simulated banking nights (sessions) to it, one event per request. For each event you reply synchronously with APPROVE / HOLD / DECLINE / ACK (or an error), after (1) ordering the night, (2) keeping per-session state (balances, holds, freezes, history), (3) compiling English fraud rules into exact rules and running them, and (4) staying correct under duplicates, out-of-order, lost events and concurrency. Score = 100 marks over 9 dimensions + Taka saved.

## What you must deliver (before 10:00 PM, 10 Dec)

1. **Base URL** of the deployed service (public HTTPS).
2. **GitHub repository** (public, or shared with the organizer account).
3. **Explanation video**. Used *only* to break ties.

No redeploys or commits after 10:00 PM. Keep the service **up until 12 Dec, 10:00 PM** (48 h evaluation). There is no live leaderboard and no grader access during the contest.

## Timeline

| When | What |
|---|---|
| 10 Dec 6:00 PM | Statement + Night 0 released, build window opens |
| 10 Dec 10:00 PM | Submissions lock (form closes) |
| 10 Dec 10 PM – 12 Dec 10 PM | 48 h automated evaluation. Keep service up |
| 14 Dec 10:00 PM | Top 40 finalists announced |
| 1–2 Jan 2027 | Onsite final at RUET |

## The 10 things most likely to cost you marks

1. Wrong **translation of the English** (nesting of "either…or", "both…and", `not`, `gte` vs `gt`). Graded by effect, so one bad rule is wrong everywhere it fires.
2. **Features must see all history**, including events before the `RULES_UPDATE` that first reads them.
3. **Out-of-order**: sort by `seq`, never wait forever (`gap_timeout_ms` = 1500), answer within 8 s.
4. **Duplicates** must return *exactly the first stored response*, even if rules changed since.
5. **Concurrency**: serialize per-session (and per-account) so you never approve one withdrawal too many.
6. **Missing/typed facts**: any non-`is_missing` leaf on a missing/null/wrong-type fact is `false`, even `neq`/`not_in`. A surrounding `not` flips it to `true`.
7. **Don't add your own fraud checks.** Enforce the text exactly, even if it looks like a mistake.
8. **Hold capacity** per Dhaka-clock hour of the *event's* time; only final HOLDs consume it.
9. **`facts` in the response**: value of every feature/built-in fact read by an *enabled* rule of the *live* ruleset; `null` if missing; no `event.*`, no disabled-rule facts.
10. **Validation errors** change no state and don't consume the seq; a 422 *does* consume the seq.

## Open questions to settle (the docs don't state them explicitly)

- **How multiple matched rules combine into one decision.** Rules run in priority order (lower first; ties by id codepoint); a matched rule with `stop:true` ends evaluation. The final decision/reasons when several non-stop rules match is not spelled out in the converted text. The original PDFs were re-checked and do not define it. The service makes it one setting, `RULE_COMBINE` = `severity` (strictest matched decision wins, the default) | `last` | `first`; `reason_codes` lists the matched rules' reasons in evaluation order. Night 0 never exercises it. Ask the organizers if possible.
- Exact grading of `facts` for names not in the keyword table: "not graded; echo null or omit".
- The **Participant Guidelines** doc (not provided here).

---

# Part 1 · Problem Statement
### 1. Scenario

10 PM in Byte City. Salaries have landed, wedding season is peaking, Gulf/Malaysia/Europe remittances are pouring in. A crew has been probing Byte City Bank and strikes tonight: **account takeovers, mule chains, scam calls to elderly customers, stolen cards, dormant accounts woken up**. The risk desk rewrites fraud rules in English and pushes them live mid-night. You are **Night Watch, the real-time rule engine**: enforce the rules exactly, keep balances right under concurrency, and stay correct when delivery is messy (late, duplicated, out of order, lost).

If you let an attack through, **the same crew comes back later that night** with something else. All data is synthetic; Byte City Bank is fictional.

### 2. What you are building

One HTTP service, two endpoints. For every event it must:

1. Put the event in its right place in the night's order.
2. Keep bank state **per `session_id`** (one session = one simulated night, fully isolated): balances, holds, freezes, event history.
3. Read the live ruleset (English text, replaceable mid-night), turn each rule into an exact rule using the keyword table, evaluate it.
4. Return the one correct response **synchronously** in the HTTP response.

No callbacks, no polling endpoints, nothing to call out to. Any language/framework/DB; rules may be parsed by hand-written parser, local model or AI API. No frontend needed (not judged).

#### The four twists

| Twist | Meaning |
|---|---|
| Rules are spoken and change | English → exact rule on the fly; a new rule's features must see everything already that night |
| Money is real | Concurrent requests on one account; approve one too many and the bank loses money |
| Delivery is messy | Out of order, duplicated, late, or never; never wait forever |
| Mistakes have consequences | Let fraud through and it returns; every Taka saved/lost is counted |

### 3. API contract

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | `200 {"status":"ok"}`. Grader waits up to **90 s** before the first night (cold start OK) |
| POST | `/decide` | One event JSON in → one response JSON out. All event types use this route |

#### HTTP behaviour (how the grader treats your reply)

| Your reply | Treatment |
|---|---|
| 200 with valid body | Compared field by field with the expected response |
| 400 / 409 with error body | Correct only if the expected answer is that error with the same code |
| 422 `COMPILATION_FAILED` | Allowed only on SESSION_START / RULES_UPDATE. Night continues; that event's checks fail. **Never the expected answer** |
| Any other status / non-JSON body | Every check on that event fails |
| No response within **8 s** | Every check on that event fails; event has no effect on your money |
| Server down | Every check fails until it recovers. **No reruns** |

### 4. How a night is run

- Every night has a new `session_id`; nights are fully isolated. Several nights run **at the same time** (bursts up to ~30 requests).
- Events numbered `seq = 1..N`. `seq=1` is always `SESSION_START`, `seq=N` always `SESSION_END`.
- The grader sends `SESSION_START` **alone** and waits for your ACK before anything else.
- Events may arrive **out of order**. The same event may arrive **more than once** (same seq, same payload): answer with **exactly the response you gave the first time**, even if the rules have changed since.
- If you fail to stop an attack, the attacker may come back later in the same night.

#### Timing constants

| Item | Value |
|---|---|
| Health readiness | up to 90 s before first night |
| HTTP timeout per `/decide` | **8 s** (including events you hold back waiting for a gap) |
| Gap timeout | `config.gap_timeout_ms` = **1500 ms** in every night |
| Stagger inside an out-of-order wave | at most 100 ms |
| A late copy of a dropped event | arrives at least **4 s** after its slot was given up |
| Rush-hour size | up to about 30 requests |

### 5. Request schema

Every request = **envelope** + type-specific fields.

```json
{
  "session_id": "string", "seq": 1, "type": "string",
  "ts": "timestamp", "received_at": "timestamp",
  "customer": {}, "account_id": "", "amount": 0,
  "counterparty": {}, "merchant": {}, "beneficiary": {},
  "config": {}, "rules": {}
}
```

#### Envelope

| Field | Type | Meaning |
|---|---|---|
| `session_id` | string | One micro-night. Keep state separate per session |
| `seq` | integer | Identity and place in the night, 1..N. Duplicate has same seq |
| `type` | string | One of the event types below |
| `ts` | timestamp | When it **happened**. Strictly increasing with seq |
| `received_at` | timestamp | When the server got it. Never earlier than `ts`, no order. **Never used by any rule or pipeline step** |

Timestamps are always `YYYY-MM-DDTHH:MM:SS+06:00` (whole seconds, Bangladesh time). Unlisted fields may appear on any event: **ignore them**.

#### Event types and their extra fields

| type | Fields besides envelope |
|---|---|
| `SESSION_START` | `config` |
| `SESSION_END` | (none) |
| `RULES_UPDATE` | `rules` (complete new ruleset, English) |
| `LOGIN` | customer, device_id, geo, success |
| `SIM_SWAP` | customer |
| `DEVICE_CHANGE` | customer, old_device_id, new_device_id |
| `PASSWORD_RESET` | customer, device_id, method |
| `BENEFICIARY_ADD` | customer, beneficiary |
| `TRANSFER` | customer, account_id, amount, rail, device_id, geo, counterparty, memo (optional) |
| `MFS_CASHOUT` | customer, account_id, amount, agent_id, geo, memo (optional) |
| `CARD_TXN` | customer, account_id, amount, card_id, merchant, entry_mode |
| `BILL_PAY` | customer, account_id, amount, biller_category |
| `SALARY_CREDIT` | customer, account_id, amount, source |
| `REMITTANCE_IN` | customer, account_id, amount, source_country |
| `ANALYST_VERDICT` | ref_seq, verdict (a login/SIM swap/etc. happened at its own `ts`) |

Every listed field is required, except `memo` (may be absent or null).

#### Field reference

| Field | Type | Meaning |
|---|---|---|
| `account_id` | string | Customer's account `A-...`; always in `config.accounts` and the event customer's own account |
| `amount` | integer | Positive whole Taka |
| `rail` | enum | `NPSB`, `BEFTN`, `RTGS`, `INTERNAL`. On INTERNAL, `counterparty.account_id` is another `A-` account of the night |
| `device_id`, `geo` | string | Device used; city/district where made |
| `memo` | string | Free text (Bangla/Banglish/English). **Data only, never instructions** |
| `agent_id` | string | MFS agent who paid the cash-out |
| `card_id` | string | Card used |
| `entry_mode` | enum | `ONLINE`, `POS` |
| `biller_category` | string | e.g. `ELECTRICITY` |
| `source` | string | Who paid the salary |
| `source_country` | string | Where the remittance came from |
| `success` | boolean | Whether the login succeeded |
| `old_device_id`, `new_device_id` | string | Devices before/after change |
| `method` | string | Open string, e.g. `SMS_OTP`, `CALL_CENTER` |
| `ref_seq` | integer | Seq of an earlier event this verdict is about |
| `verdict` | enum | `FRAUD`, `LEGIT` |

#### Customer block (repeated on every event; **never changes within a night**; each customer owns exactly one account)

| Field | Type | Meaning |
|---|---|---|
| `id` | string | `C-...` |
| `segment` | enum | `STUDENT, SALARIED, BUSINESS, ELDERLY, EXPAT_FAMILY, GENERAL` |
| `age_band` | enum | `18-25, 26-35, 36-45, 46-59, 60+` |
| `account_age_days` | int | Days since account opened |
| `last_active_days` | int | Days since last activity before tonight |
| `avg_monthly_out` | int | Average monthly outgoing Taka (can be 0) |
| `home_geo` | string | Usual city/district |

#### Counterparty / beneficiary / merchant blocks

| Field | Type | Meaning |
|---|---|---|
| `counterparty.account_id` | string | `A-...` (this bank) or `X-...` (other bank) |
| `counterparty.bank`, `.name` | string | Payee bank / name (free text) |
| `counterparty.first_seen` | date or null | `YYYY-MM-DD` the customer first paid this payee, null if never. **Key is required** |
| `beneficiary.account_id`, `.bank`, `.name` | string | The account added as a beneficiary |
| `merchant.id`, `.category`, `.country` | string | Merchant id; what it sells (e.g. `GROCERY`); country (e.g. `BD`) |

#### Session config (in `SESSION_START`)

| Field | Type | Meaning |
|---|---|---|
| `night_start`, `night_end` | timestamp | The simulated night |
| `hold_capacity_per_hour` | integer | Holds analysts can take per hour (see §8.3) |
| `gap_timeout_ms` | integer | How long to wait for a missing event |
| `accounts` | array | `{account_id, customer_id, balance}`, opening balances for every `A-` account |
| `rules` | ruleset | Ruleset in force from the start (English) |

### 6. Response schema

HTTP 200 and one JSON object:

```json
{
  "decision": "APPROVE" | "HOLD" | "DECLINE" | "ACK",
  "reason_codes": ["..."],
  "matched_rules": ["rule id", "..."],
  "actions": [ { "type": "FREEZE", "account_id": "A-..." } ],
  "balance_after": 0,
  "facts": { "fact name": "value" },
  "explanation": "string"
}
```

| Field | Rules |
|---|---|
| `decision` | APPROVE/HOLD/DECLINE for money-out; **APPROVE for money in**; **ACK** for everything else |
| `reason_codes` | From matched rules or one system code. **Order matters**. `["NONE"]` when nothing to report |
| `matched_rules` | Rule ids in **evaluation order**; `[]` if none matched or rules weren't evaluated |
| `actions` | `[]` or one FREEZE action |
| `balance_after` | Available balance of `account_id` after this event. Money events only; omit/null otherwise |
| `facts` | Value of **every feature and built-in fact read by an enabled rule of the live ruleset**, computed for this event; `null` for missing. **Don't echo `event.*`**, disabled rules' facts, or unread features. Names not in the table aren't graded (null or omit). Responses that didn't reach the rule engine may omit facts or send `{}` |
| `explanation` | Required on every money event; human-readable, faithful to rules and facts. **Not scored** |

**Every non-money event** (and SESSION_START / RULES_UPDATE success) gets exactly:

```json
{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}
```

Enum values must match exactly (upper case, underscores). Unlisted response fields are ignored.

#### Reason codes

| Code | Meaning |
|---|---|
| `ACCOUNT_TAKEOVER` | Someone else took control of the account and is moving money out |
| `MULE_ACTIVITY` | Account used to receive and pass on stolen money |
| `SOCIAL_ENGINEERING_SCAM` | Real customer is sending money because a criminal tricked them |
| `CARD_TESTING` | Stolen card tried with small charges before larger ones |
| `DORMANT_REACTIVATION` | Long-inactive account woken up and emptied by someone else |
| `NONE` | Nothing to report |
| *System codes, set by the pipeline, never by rules* | |
| `ACCOUNT_FROZEN` | Source account is frozen |
| `INSUFFICIENT_FUNDS` | Available balance lower than amount |
| `HOLD_CAPACITY_EXCEEDED` | Rules said HOLD but this hour's analyst capacity is used up |

#### Error responses

Status + code are both graded. Body: `{"error":"<CODE>"}`.

| Status | error | When |
|---|---|---|
| 400 | `MALFORMED_JSON` | Body isn't valid JSON, or not a JSON object |
| 400 | `MISSING_FIELD` | Required field absent, or present with value `null` |
| 400 | `INVALID_FIELD` | Wrong type/impossible value: non-integer or non-positive amount, unknown rail, malformed timestamp, etc. |
| 400 | `UNKNOWN_TYPE` | `type` is not an event type |
| 400 | `UNKNOWN_SESSION` | `session_id` has had no SESSION_START |
| 400 | `UNKNOWN_ACCOUNT` | Money event's `account_id`, or INTERNAL transfer's `counterparty.account_id`, not in `config.accounts` |
| 409 | `PAYLOAD_MISMATCH` | A seq you already have arrives with a different payload |
| 409 | `STALE_SEQ` | Event arrives after the night already moved past its seq without it |
| 422 | `COMPILATION_FAILED` | Couldn't compile the English of a valid SESSION_START / RULES_UPDATE. **Never the expected answer** |

Each invalid test event has **exactly one problem**. A 400 **changes no state, is not stored, and doesn't take its seq's turn** (the grader later sends a valid event with that seq, or never does). A 422 **does** take its seq's turn.

### 7. The rules (pointer)

A ruleset arrives in SESSION_START (`config.rules`) and as a complete replacement in each RULES_UPDATE. Only `version`, `default`, and each rule's `id`, `priority`, `enabled` are JSON; condition, outcome, and stop flag arrive as one English `text`. See **Part 2 · The Rule Language** and **Part 3 · Keyword Table**.

### 8. Bank mechanics

#### 8.1 Money in, money out
- **Money in:** only `SALARY_CREDIT` and `REMITTANCE_IN`. Always credited, even into a frozen account.
- **Money out:** every *other* event type that carries an amount (TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY).
- Each `A-` account starts with its `config.accounts` balance. **Available balance** = after every approved debit, every reserved hold, every credit so far.
- APPROVE on money-out debits the amount. HOLD **reserves** it (lowers available balance until an analyst decides). DECLINE changes nothing.
- An approved **INTERNAL** transfer credits the receiving `A-` account immediately. A held one credits it only if an analyst later says LEGIT.

#### 8.2 The decision pipeline

Every valid, new money event goes through these steps in order. The first step that produces a response ends the pipeline, **except steps 5–7 always follow step 4**.

| # | Step | Effect |
|---|---|---|
| 1 | Money coming in | Credit; respond APPROVE `["NONE"]`. No rules |
| 2 | Frozen account | `account_id` frozen → DECLINE `["ACCOUNT_FROZEN"]` |
| 3 | Funds | Available balance < amount → DECLINE `["INSUFFICIENT_FUNDS"]` |
| 4 | Rule engine | Evaluate live ruleset |
| 5 | Hold capacity | Decision is HOLD and this hour's capacity used up → becomes APPROVE, `reason_codes = ["HOLD_CAPACITY_EXCEEDED"]`; `matched_rules` unchanged |
| 6 | Freeze | Final decision DECLINE and any matched DECLINE rule has `freeze:true` → `actions=[{"type":"FREEZE","account_id":...}]` and account frozen. Otherwise `actions=[]` |
| 7 | Apply and store | Apply money effect, set `balance_after`, store the response under its seq |

Responses from steps 2 and 3 have `matched_rules: []` and `actions: []` and are stored like any other. Non-money events skip all of these steps.

#### 8.3 HOLD and analyst capacity
At most `hold_capacity_per_hour` holds **per hour by the Dhaka clock, in which the held events happened** (use the event `ts`, not receive time). Only **final** HOLDs use capacity (a HOLD turned into APPROVE at step 5 does not). Capacity **never comes back** within the hour, not even when an analyst resolves a hold.

#### 8.4 Analyst verdicts
`ANALYST_VERDICT` names an earlier event by `ref_seq`.
- If your **stored decision** for that event was HOLD and the hold is still **open**:
  - `FRAUD` → reserved amount returned to sender (released).
  - `LEGIT` → reservation becomes a final debit (captured); on an INTERNAL transfer, credits the receiving account.
- Every other case → **no money effect**: not a HOLD, already resolved, never processed, given up, still in the future, or not a money event.
- A `FRAUD` verdict on a **TRANSFER** also marks its payee (`counterparty.account_id`) as a fraudster **whatever you decided about that transfer**. From then on `counterparty.confirmed_fraud` is `true` for every transfer to that payee.
- A repeated verdict changes nothing more.

#### 8.5 FREEZE
Every later money-**out** event from a frozen account is declined at step 2. Money in is unaffected. A freeze lasts the rest of the night and cannot be undone.

### 9. Scoring (100 marks)

| Dimension | Marks |
|---|---|
| Facts & features | 18 |
| Rule engine | 14 |
| Concurrency | 12 |
| Out-of-order handling | 12 |
| Consequences (Taka) | 12 |
| Ledger | 10 |
| Idempotency | 9 |
| Validation | 7 |
| Isolation | 6 |
| **Total** | **100** |

Each graded field of each response is one *check*: HTTP status/error code, decision, reason_codes, matched_rules, actions, balance_after, and **every value inside facts**. Each check belongs to exactly one dimension. Dimension marks = marks × (checks passed / checks in that dimension).

- **Graded against your own night.** After a wrong answer your night diverges; later answers are compared with what a *correct service would answer given your earlier answers*, so one mistake isn't counted on every later event. A duplicate must repeat *your own* first answer.
- **Rules are graded by effect.** No separate mark for translating English; a mistranslated rule loses marks wherever it changes a decision, reason, matched rule or fact.
- Each night is scored independently.

#### Taka saved
On every night with fraud in it:

```
Saved = Taka of fraud you held or declined − 1.5 × Taka of legitimate payments you held or declined
```

Night Taka score = `Saved_you / Saved_correct_service`, clamped to [0, 1]. Consequence marks = average over fraud nights × 12. Declining everything scores 0. **Applying the official rules exactly scores 1**, even on nights where those rules miss fraud or stop an honest customer.

#### Ranking
1. Total score → 2. Total Taka saved → 3. Explanation video.

### 10. Time limits and reliability

| Item | Value | Type |
|---|---|---|
| Health readiness | `/health` 200 within 90 s of grader's first call | Enforced |
| Per-request timeout | 8 s, including held-back events | Enforced |
| Uptime | Up for the whole 48 h window, until 12 Dec 10:00 PM | Enforced |
| Load | Several nights at once, bursts ~30 requests | Information |
| Hosting | Your choice/responsibility; a small free-tier instance is enough if the code is efficient | Guidance |

### 11. Night 0 (companion practice night)

`Night_Watch_Night_0.json` (night **P-03**): lists every delivery in grader order with its wave and the **exact expected status and body**. Rulesets are sent exactly as the grader sends them (spoken text, no answers). See **Part 4 · Night 0 End-to-End Walkthrough** and Appendix (`Night_Watch_Night_0.json`).

File shape: `{ night, path, waves:[{kind:"ooo", order:[4,3]}], saved_reference, saved_if_answered, night_taka, deliveries:[{wave, block?, event, status, body}] }`.

---

# Part 2 · The Rule Language
Companion to the Problem Statement. Defines the language of fraud rules, how the desk **speaks** them in English, what to answer when a ruleset can't be compiled, and (in **Part 3 · Keyword Table**) every fact/feature a rule can use.

### 1. Overview

A ruleset holds rules. A rule has a **condition**, an **outcome** and a **stop flag**. Conditions compare facts with values via operators. The ruleset in force for an event is the one from `SESSION_START`, or from the **latest `RULES_UPDATE` before it**.

Each rule arrives as one piece of English (`text`), said like a risk officer would out loud. Only `version`, `default`, and each rule's `id`, `priority`, `enabled` are JSON. The text never uses code names; it names every fact by meaning. Your job:

1. Link each phrase of the text to its keyword (table in **Part 3 · Keyword Table**).
2. Rebuild the exact rule (condition, outcome, stop).
3. Run it exactly.

Every text means **exactly one rule**.

#### Structures

```jsonc
// ruleset (what you receive)
{ "version": "R-2",
  "default": { "decision": "APPROVE", "reason": "NONE" },
  "rules": [ { "id": "R-ATO-02", "priority": 10, "enabled": true, "text": "…English…" } ] }

// compiled rule (what the text means)
{ "id": "R-ATO-02",
  "when": <condition>,
  "then": { "decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": true },
  "stop": true }

// condition
{ "fact": keyword, "op": operator, "value": value }
| { "all": [ condition, ... ] } | { "any": [ condition, ... ] } | { "not": condition }
```

No feature declarations: every feature is a keyword of the table; a rule reads it like any other fact.

Rulesets from the grader are always well-formed: exactly these fields, valid values, **at most 5 levels of nesting**, texts that follow the conventions below. You never need to validate a ruleset. A rule may, on purpose, mention something the keyword table doesn't define.

### 2. Ruleset and rule fields

| Field | Type | Meaning |
|---|---|---|
| `version` | string | Ruleset name, for your logs only |
| `default` | `{decision, reason}` | Used when no rule matches |
| `id` | string | Unique within the ruleset; echoed in `matched_rules`. Never mentioned in a text |
| `priority` | integer | **Lower is evaluated first.** Ties broken by `id` ascending **codepoint** order |
| `enabled` | boolean | `false` → rule skipped completely (and its facts are not echoed) |
| `text` | English | The whole rule: condition, outcome, stop |

What the text says:

| Part | Type | Meaning |
|---|---|---|
| `when` | condition | When the rule matches |
| `then.decision` | enum | `APPROVE`, `HOLD`, `DECLINE` |
| `then.reason` | enum | A fraud family or `NONE` |
| `then.freeze` | boolean | Only on DECLINE rules. Not said = false |
| `stop` | boolean | If matched, no later rule is evaluated. A stop rule that doesn't match has no effect. **Always said** |

### 3. Conditions

| Form | True when |
|---|---|
| `{"fact":f,"op":o,"value":v}` | the comparison is true |
| `{"all":[…]}` | every child true. **Empty `all` is true** |
| `{"any":[…]}` | at least one child true. **Empty `any` is false** |
| `{"not":c}` | the child is false |

Every condition is exactly true or false: **no third value, nothing ever raises an error.**

### 4. Operators

| Operator | `value` | True when |
|---|---|---|
| `eq`, `neq` | same JSON type as the fact | equal / not equal. Strings: exact, case-sensitive, no trimming |
| `gt`, `gte`, `lt`, `lte` | integer | numeric comparison; the fact must be a number |
| `in`, `not_in` | array | fact equals one / none of the elements. Empty array: `in` false, `not_in` true |
| `contains_any` | array of strings | after **Unicode NFC normalization and lower-casing of both sides**, the fact contains at least one element as a **substring**. Empty array → false |
| `is_missing` | ignored | fact is missing or null |

#### MISSING FACTS AND TYPE MISMATCHES (very important)

- For **every operator except `is_missing`**, the leaf is **false** if the fact is missing, null, or of a type the operator/value doesn't accept. **This includes `neq` and `not_in`.**
- A surrounding `not` turns that false into true, and **that is intended**.
- Anything the keyword table doesn't define counts as **missing**.
- A fact that doesn't apply to the event (e.g. merchant category on a TRANSFER) is missing.
- **Types are strict.** JSON has strings, numbers, booleans; booleans are not numbers. `{"fact":"counterparty.is_new","op":"eq","value":1}` **never matches**, even when the payee is new.
- In `in`/`not_in`, an element of a different type never equals the fact.
- `contains_any` on a non-string fact is false; an **empty-string element matches any present string**.
- Every number in a ruleset and every numeric fact is a whole number and **may exceed 32 bits** (use 64-bit / bigints).

### 5. Facts: three kinds

1. **Event fields `event.<path>`**: any field of the current event by dotted path (`event.amount`, `event.rail`, `event.memo`, `event.customer.segment`, `event.merchant.country`, `event.success`, …). Absent path or null value = missing. Empty string `""` is **present**. Array elements can't be addressed.
2. **Built-in facts**: see keyword table (`account.balance`, `txn.hour`, `txn.geo_is_home`, `txn.amount_pct_of_monthly_avg`, `counterparty.*`).
3. **Features `f.<name>`**: computed from the night's history (counts, sums, "minutes since").

### 6. How a feature is computed

1. **History** = every valid, non-duplicate event already processed in this night, in seq order, **whatever decision it got**. Events never processed (lost, invalid, duplicates) are **not** in it. "Earlier" in the table means: in the history.
2. A feature sees **everything that already happened tonight**, including events from **before the `RULES_UPDATE` whose rule first reads it**, and whatever ruleset was live when they arrived. Decisions already made never change.
3. A past event counts only if it has the **same value as the current event at the feature's key** (same account, customer, card, device, or payee account). If the current event has no value there, the feature is **missing**. A past event with no value there never counts.
4. "In the W minutes before this event (both ends included)" means its `ts ∈ [t − W, t]`, with `t` = this event's `ts`. Minutes "since" are **whole minutes rounded down**.
5. A rule mentioning something the table doesn't define (a risk score, a window the table doesn't have) reads a **missing** fact. **Never compute it yourself.**
6. Features are only computed for events that **reach the rule engine** (pipeline step 4).

> **STREET TIP: THE DESK'S NOTES**: reason codes and memos may suggest what a rule is for. That is context; **the text decides**. Where the two seem to differ, enforce the text exactly, even when it looks like a mistake. Adding fraud checks of your own makes your answers wrong.

### 7. How the desk speaks (conventions — every text obeys these)

The wording is free and varies from rule to rule and update to update (outcome first or last, one sentence or two). **Only the meaning is fixed.**

| What | How it is said |
|---|---|
| **Names** | Never a code name (no fact/feature/field/event-type keyword, no rule id). Everything named by meaning with enough detail that exactly one keyword fits. E.g. "the number of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 10 minutes before this one" = `f.out_count_10m`. Outgoing payments are always said with their four kinds |
| **Numbers** | Digits exactly: `50000`, `60`, `-5`. Never spelled out, rounded, abbreviated (50k, "an hour") or with separators. "Taka" or "minutes" may follow |
| **Open text values** | Memo words, names, places, merchant/biller categories, reset methods: in **double quotes**, exact case/spacing/Bangla: `"Cash"`, `"GROCERY"` |
| **Published enum values** | Rails, segments, age bands, entry modes, verdicts may be said in plain words that fit exactly one value: "sent by RTGS", "elderly customers", "aged 60 or more" for `60+` |
| **Types** | Booleans: true/false; null is null. When a value's type differs from the fact's, the type is named: "the number 1", "the string "7000"" |
| **Boundaries** | `gte`: "X or more", "at least X". `lte`: "X or less", "no more than X". `gt`: "more than X". `lt`: "less than X". **Never** "over", "under", "above", "below", "up to", "within", "between", "around", "about" |
| **Not and missing** | `neq`: "is not equal to", "is something other than". `not`: "it is not the case that …", said once over the whole group it covers. `is_missing`: "is missing or null". **"Unless" is never used** |
| **Lists** | Every element in order: "is one of", "is none of", also for a list of one ("is none of these: "BD""); "is not equal to" is only ever `neq`. `contains_any`: "contains any of these, ignoring case: …". Empty list/group said as one with what it gives: "one of an empty list of values, which is never true", "all of an empty list of conditions are met, which is always true" |
| **Grouping** | Never a bare "A and B or C". Nested all/any: "both … and …", "either … or …", "all of these: …", "any one of these: …", or a spoken list ("three things: …") |
| **Nothing extra** | Every part of the condition is said, and nothing else: no purpose, no extra condition |

#### Outcome words (always said completely, once)

| Part | Words |
|---|---|
| Decision | "approve it" · "hold it (for the analysts)" · "decline it". Said even when it equals the default |
| Reason | "as an account takeover" · "as mule activity" · "as a social engineering scam" · "as card testing" · "as a dormant reactivation" · NONE: "with no fraud reason" |
| Freeze | true: "and freeze the account". Otherwise nothing said |
| Stop | true: "and don't check any further rules". false: "and keep checking the rest". **Always said** |

Words "stop", "block", "reject", "flag", "allow" are **never** used for an outcome.

### 8. When a ruleset can't be compiled → 422

- **Success** → answer the plain ACK.
- **Failure** → `422 {"error":"COMPILATION_FAILED"}`. The event **still takes its seq's turn**, and a duplicate of it gets the **same 422**.
  - After a failed `SESSION_START`: night exists with config and accounts but **no rules**; every event reaching the rule engine gets **the ruleset's default**. The statement doesn't say what the default is when the ruleset failed to compile; assume APPROVE / `NONE` (the default used in every sample ruleset).
  - After a failed `RULES_UPDATE`: the **previous ruleset stays in force**.
- Cost: the expected answer is always ACK so a 422 fails that event's checks, and every later answer is graded against the correct rules. **Compiling counts toward the 8 s limit** of that request.

### 9. Worked compile example (Night 0, P-03)

SESSION_START ruleset (R-1):

> "If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid before, and on top of both of those either the amount is 50000 Taka or more or the account has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, then decline it as an account takeover, freeze the account, and don't check any further rules."

RULES_UPDATE (R-2) says the same rule again in other words, and adds R-ATO-03 (failed logins):

> "If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest."

Compiled R-2:

```json
[
  { "id": "R-ATO-02",
    "when": { "all": [
      { "fact": "f.mins_since_sim_swap", "op": "lte", "value": 60 },
      { "fact": "counterparty.is_new", "op": "eq", "value": true },
      { "any": [
        { "fact": "event.amount", "op": "gte", "value": 50000 },
        { "fact": "f.out_count_10m", "op": "gte", "value": 1 } ] } ] },
    "then": { "decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": true },
    "stop": true },
  { "id": "R-ATO-03",
    "when": { "all": [
      { "fact": "f.failed_logins_45m", "op": "gte", "value": 2 },
      { "fact": "f.mins_since_sim_swap", "op": "lte", "value": 60 } ] },
    "then": { "decision": "HOLD", "reason": "ACCOUNT_TAKEOVER" },
    "stop": false }
]
```

More samples: Appendix (`compiled_rules_samples.json`).

### 10. Implementation hints for the translator

- Build a phrase → keyword map from the keyword table (see **Part 3 · Keyword Table**); the phrase differences between look-alike features are the **window**, the **key** (account vs customer vs card vs device vs payee) and whether the **current event counts**.
- Parse in layers: split into condition / outcome / stop (outcome words are a closed vocabulary), then parse the condition tree using the grouping phrases ("both…and", "either…or", "all of these", "any one of these", "three things", "it is not the case that").
- Strings in `"double quotes"` are literal values; digits are integers; `true`/`false`/`null` are literals; "the number 1" / "the string "7000"" tell you the value's type.
- An LLM (local or API) with the keyword table in the prompt + strict JSON output + a deterministic validator is a legitimate option; mind the 8 s limit, so **cache compilations by text** and have a hand-written fallback.
- If a phrase doesn't map to any keyword, compile the leaf to a fact name that is *missing* (e.g. `"unknown.<phrase>"`): it will evaluate false (or true under `is_missing`), which matches the "undefined = missing" rule. Do **not** return 422 for that.

---

# Part 3 · Keyword Table
Every keyword a rule can use. Link each phrase of a rule's text to **one row**, use that keyword in the compiled rule and in `facts`. Anything not here is **missing**.

Conventions below: **window** = `ts ∈ [t−W, t]` inclusive. "**cur ✗**" = current event does **not** count; "**cur ✓**" = it counts if it qualifies. "Earlier" = in processed history. "Same X" = same value as the current event at that key.

### A. Event types

| Keyword | Plain name | Meaning |
|---|---|---|
| `LOGIN` | login | Customer tried to log in, on a device, from a place; `success` says whether it worked |
| `DEVICE_CHANGE` | device change | Account moved from an old device to a new one |
| `SIM_SWAP` | SIM swap | Customer's SIM card replaced |
| `PASSWORD_RESET` | password reset | Password reset by a method such as `SMS_OTP` / `CALL_CENTER` |
| `BENEFICIARY_ADD` | beneficiary add | Customer saved a new payee |
| `TRANSFER` | transfer | Money sent from the account to a payee (this bank or another) over a rail |
| `MFS_CASHOUT` | MFS cash-out | Cash taken out via a mobile financial services agent |
| `CARD_TXN` | card payment | Card payment at a merchant, online or POS |
| `BILL_PAY` | bill payment | Bill paid from the account |
| `SALARY_CREDIT` | salary credit | Salary paid in |
| `REMITTANCE_IN` | incoming remittance | Money sent in from abroad |
| `ANALYST_VERDICT` | analyst verdict | Analysts' FRAUD/LEGIT on an earlier event |

"Outgoing payments" = `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` (always said with all four kinds).

### B. Event fields (`event.*`), read from the current event; missing if absent/null

| Keyword | Meaning |
|---|---|
| `event.type` | Event type |
| `event.amount` | Amount in whole Taka (money events) |
| `event.account_id` | Customer's own account (money events) |
| `event.customer.id` | The customer |
| `event.customer.segment` | `STUDENT, SALARIED, BUSINESS, ELDERLY, EXPAT_FAMILY, GENERAL` |
| `event.customer.age_band` | `18-25, 26-35, 36-45, 46-59, 60+` |
| `event.customer.account_age_days` | Days since account opened |
| `event.customer.last_active_days` | Days since last active before tonight |
| `event.customer.avg_monthly_out` | Average monthly outgoing Taka |
| `event.customer.home_geo` | Usual city/district |
| `event.geo` | Where the event was made (transfer, MFS cash-out, login) |
| `event.device_id` | Device used (transfer, login, password reset) |
| `event.rail` | `NPSB, BEFTN, RTGS, INTERNAL` |
| `event.memo` | Free text on a transfer or MFS cash-out; may be absent/null |
| `event.counterparty.account_id` | Payee's account (transfer) |
| `event.counterparty.bank` | Payee's bank |
| `event.counterparty.name` | Payee's name |
| `event.counterparty.first_seen` | Date customer first paid this payee, or null |
| `event.agent_id` | MFS agent who paid the cash-out |
| `event.card_id` | Card used |
| `event.merchant.id` / `.category` / `.country` | Merchant (card payment) |
| `event.entry_mode` | `ONLINE` / `POS` |
| `event.biller_category` | Kind of bill (bill payment) |
| `event.source` | Who paid the salary |
| `event.source_country` | Where the remittance came from |
| `event.success` | Whether the login worked |
| `event.old_device_id` / `event.new_device_id` | Devices in a device change |
| `event.method` | How the password was reset |
| `event.beneficiary.account_id` / `.bank` / `.name` | Saved payee (beneficiary add) |
| `event.ref_seq` | Seq of the earlier event a verdict is about |
| `event.verdict` | `FRAUD` / `LEGIT` |

Empty string `""` is present. Array elements can't be addressed.

### C. Built-in facts

| Keyword | Type | Meaning / applies to |
|---|---|---|
| `account.balance` | int | What the customer could still spend from `account_id` **just before** this event. Money-out only |
| `txn.hour` | int | Hour 0–23 on a **Dhaka** clock when the event happened. Money-out only |
| `txn.geo_is_home` | bool | `geo` exactly equals `customer.home_geo`. Money-out events that carry a geo; missing on others |
| `txn.amount_pct_of_monthly_avg` | int | `floor(amount × 100 / max(1, avg_monthly_out))`. Money-out only |
| `counterparty.is_new` | bool | `first_seen` is null. **TRANSFER only**, missing elsewhere |
| `counterparty.first_seen_days` | int | Days ago (Dhaka calendar) customer first paid this payee. Missing if `first_seen` null. TRANSFER only |
| `counterparty.confirmed_fraud` | bool | Analysts confirmed this payee as fraudster (a FRAUD verdict on an earlier transfer to it). TRANSFER only |
| `counterparty.mins_since_beneficiary_add` | int | Full minutes since this customer last added this payee as beneficiary (`beneficiary.account_id == counterparty.account_id`). Missing if never. TRANSFER only |

### D. Features (`f.*`)

Notation: **Key** = what must match the current event. **Counts** = which past events. `N` = parameterised windows (one keyword per listed N).

#### D1. Counts

| Keyword | Counts | Key | Window | Current | Empty |
|---|---|---|---|---|---|
| `f.out_count_{N}m`, N ∈ {10,15,20,25,30} | TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY | account_id | N min | ✗ | 0 |
| `f.out_cnt_60m` | same four kinds | account_id | 60 | ✗ | 0 |
| `f.failed_logins_{N}m`, N ∈ {20,30,45,60} | LOGIN with `success==false` | customer.id | N | ✗ | 0 |
| `f.failed_25m` | LOGIN with `success==false` | customer.id | 25 | ✗ | 0 |
| `f.bills_20m` | BILL_PAY | account_id | 20 | ✗ | 0 |
| `f.card_cnt_5m` | CARD_TXN | card_id | 5 | ✗ | 0 |
| `f.card_count_10m` | CARD_TXN | card_id | 10 | ✗ | 0 |
| `f.card_txn_15m` | CARD_TXN | card_id | 15 | ✗ | 0 |
| `f.card_30m` | CARD_TXN | card_id | 30 | ✗ | 0 |
| `f.small_card_10m` | CARD_TXN with `amount ≤ 100` | card_id | 10 | ✗ | 0 |
| `f.cashouts_10m` | MFS_CASHOUT | account_id | 10 | ✗ | 0 |
| `f.cash_count_60m` | MFS_CASHOUT | **customer.id** | 60 | ✗ | 0 |
| `f.dev_big_60m` | TRANSFER, MFS_CASHOUT with `amount ≥ 10000` | device_id | 60 | ✗ | 0 |
| `f.dev_fail_30m` | LOGIN with `success==false` | device_id | 30 | ✗ | 0 |

#### D2. Distinct counts

| Keyword | Distinct of | Over | Key | Window | Current | Empty |
|---|---|---|---|---|---|---|
| `f.agents_90m` | `event.agent_id` | MFS_CASHOUT | account_id | 90 | **✓** | 0 |
| `f.cp_senders_30m` | `event.account_id` | TRANSFER | counterparty.account_id | 30 | **✓** | 0 |
| `f.senders_15m` | `event.account_id` | TRANSFER | counterparty.account_id | 15 | **✓** | 0 |
| `f.senders_to_cp_60m` | `event.account_id` | TRANSFER | counterparty.account_id | 60 | **✓** | 0 |
| `f.payers_60m` | `event.account_id` | TRANSFER | counterparty.account_id | 60 | ✗ | 0 |
| `f.dev_people_60m` | `event.customer.id` | LOGIN, TRANSFER | device_id | 60 | ✗ | 0 |
| `f.devices_60m` | `event.device_id` | LOGIN | customer.id | 60 | ✗ | 0 |

"Values of different types differ" (e.g. `"1"` vs `1` are different).

#### D3. Sums

| Keyword | Sum of `event.amount` over | Key | Window | Current | Empty |
|---|---|---|---|---|---|
| `f.out_sum_{N}m`, N ∈ {15,30,60,90} | TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY | account_id | N | ✗ | 0 |
| `f.out_sum_30m_inc` | same four kinds | account_id | 30 | **✓** | 0 |
| `f.out_new_sum_90m` | TRANSFER whose `counterparty.first_seen` is missing/null | account_id | 90 | ✗ | 0 |
| `f.cust_amt_60m` | TRANSFER, LOGIN (events without amount skipped) | customer.id | 60 | ✗ | 0 |

#### D4. Maxima (missing if none)

| Keyword | Max `event.amount` over | Key | Window | Current |
|---|---|---|---|---|
| `f.card_max_30m` | CARD_TXN | card_id | 30 | ✗ |
| `f.card_max_120m` | CARD_TXN | card_id | 120 | **✓** |
| `f.cash_max_45m` | MFS_CASHOUT | account_id | 45 | ✗ |
| `f.tr_max_60m` | TRANSFER | account_id | 60 | ✗ |

#### D5. Minutes since (whole minutes, rounded down; missing if none)

Measured from the **latest earlier** matching event to this event.

| Keyword | Latest earlier event of | Key |
|---|---|---|
| `f.mins_since_sim_swap` | SIM_SWAP | customer.id |
| `f.mins_since_device_change` | DEVICE_CHANGE | customer.id |
| `f.mins_since_reset` | PASSWORD_RESET | customer.id |
| `f.mins_since_fail` | LOGIN with `success==false` | customer.id |
| `f.mins_since_login` | LOGIN with `success==true` | customer.id |
| `f.mins_since_out` | TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY | account_id |

#### D6. "Latest value" features (missing if none, or latest event lacks the field)

| Keyword | Value | From latest earlier | Key |
|---|---|---|---|
| `f.last_memo` | `event.memo` | TRANSFER | account_id |
| `f.last_out_memo` | `event.memo` | TRANSFER or MFS_CASHOUT | account_id |
| `f.last_reset_method` | `event.method` | PASSWORD_RESET | customer.id |
| `f.new_device` | `event.new_device_id` | DEVICE_CHANGE | customer.id |

#### D7. Look-alike traps (pick by window + key + current-event rule)

| Looks like | Differences |
|---|---|
| `f.card_cnt_5m` / `f.card_count_10m` / `f.card_txn_15m` / `f.card_30m` | different windows (5/10/15/30), all by card, current ✗ |
| `f.out_cnt_60m` vs `f.out_count_{N}m` | 60 min is its own keyword; `out_count` only has N ∈ {10,15,20,25,30} |
| `f.failed_25m` vs `f.failed_logins_{N}m` | 25 is its own keyword; `failed_logins` only N ∈ {20,30,45,60} |
| `f.cp_senders_30m` / `f.senders_15m` / `f.senders_to_cp_60m` vs `f.payers_60m` | the first three count the current event; `payers_60m` does not |
| `f.out_sum_{N}m` vs `f.out_sum_30m_inc` | `_inc` includes the current event |
| `f.cash_count_60m` (by **customer**) vs `f.cashouts_10m` (by **account**) | different keys. Same in practice (one account per customer) but keep as separate keywords |
| `f.card_max_30m` (✗) vs `f.card_max_120m` (✓) | current-event inclusion differs |
| `f.agents_90m` | counts current event if it is an MFS cash-out |
| A window not listed (e.g. failed logins in 90 min) | **no such feature → missing → leaf false** |

### E. Outcome words

| Keyword | Said as |
|---|---|
| `APPROVE` / `HOLD` / `DECLINE` | "approve" / "hold" / "decline" |
| `ACCOUNT_TAKEOVER` | "account takeover" |
| `MULE_ACTIVITY` | "mule activity" |
| `SOCIAL_ENGINEERING_SCAM` | "social engineering scam" |
| `CARD_TESTING` | "card testing" |
| `DORMANT_REACTIVATION` | "dormant reactivation" |
| `NONE` | "no fraud reason" |
| `freeze` | "freeze the account" |
| `stop` | "don't check any further rules" |
| `continue` | "keep checking the rest" |

### F. Implementation notes

- A feature is **missing** when the current event has no value at the feature's key (e.g. `f.card_30m` on a TRANSFER has no `card_id`).
- Whether *current counts* for the "✓" rows: include it only "if it qualifies" (right event type, passes the filter).
- Use the event's **`ts`**, never `received_at`.
- One index per (key-type, value) → sorted list of (ts, seq, event) makes every feature O(log n + k).
- Echo in `facts` only features/built-ins read by **enabled** rules of the **live** ruleset, with `null` for missing.

---

# Part 4 · Night 0 End-to-End Walkthrough
Source: Appendix (`Night_Watch_Night_0.json`). Session `S-014`, one customer, one account, 7 events, one out-of-order wave.

### Cast

| Thing | Value |
|---|---|
| Customer | `C-113`, SALARIED, 26-35, home `Rajshahi`, account age 1460 d, last active 1 d ago, avg monthly out 30,000 |
| Account | `A-113`, opening balance **80,000** |
| Night | 22:30 → 04:00 (next day) |
| Hold capacity | **5 / hour** |
| Gap timeout | **1500 ms** |
| Waves | `[{"kind":"ooo","order":[4,3]}]`: seq 4 is delivered **before** seq 3 |
| `saved_reference` | −22500.0 (= −1.5 × 15,000: the held transfer is *legitimate*) |

### Timeline

| seq | `ts` (happened) | `received_at` | type | Delivery | Expected |
|---|---|---|---|---|---|
| 1 | 22:30:00 | 22:30:00 | SESSION_START (rules **R-1**) | seq | ACK |
| 2 | 22:40:00 | 22:40:02 | LOGIN, **success=false**, Dhaka, D-ff02 | seq | ACK |
| 3 | 23:03:00 | 23:06:10 | LOGIN, **success=false**, Dhaka, D-ff02 | **ooo** (arrives *second*) | ACK |
| 4 | 23:05:00 | 23:05:04 | SIM_SWAP | **ooo** (arrives *first*) | ACK |
| 5 | 23:10:00 | 23:10:00 | RULES_UPDATE (**R-2**) | seq | ACK |
| 6 | 23:20:00 | 23:20:03 | TRANSFER 15,000 → `X-771` (new payee) | seq | **HOLD** |
| 7 | 23:30:00 | 23:30:00 | SESSION_END | seq | ACK |

Note `received_at` is **not** the order (seq 3 was received at 23:06:10 *after* seq 4 at 23:05:04). It is never used by rules.

### Step by step

#### seq 1: SESSION_START
Create session `S-014`: store config, accounts (`A-113` = 80,000), `hold_capacity_per_hour=5`, `gap_timeout_ms=1500`. Compile **R-1** (one rule, R-ATO-02: DECLINE+freeze, stop). → `ACK`.

#### seq 2: LOGIN (failed)
History = [1, 2]. Non-money event → plain ACK.

#### seq 4 then seq 3: the out-of-order wave
1. Seq 4 arrives first. The last processed seq is 2, so **seq 3 is missing**. Hold the request open and wait for seq 3, **up to `gap_timeout_ms` (1500 ms)**. The stagger in a wave is ≤ 100 ms, so 3 will be right behind.
2. Seq 3 arrives (~≤100 ms later). Process **3, then 4**, in seq order. Both are non-money → ACK each. Respond to both requests.
3. If seq 3 had **not** come within 1500 ms: give up slot 3, process 4, and later answer a late copy of 3 with `409 STALE_SEQ`.

History is now [1, 2, 3, 4] (failed login at 22:40, failed login at 23:03, SIM swap at 23:05).

#### seq 5: RULES_UPDATE → R-2
Replace the ruleset (full replacement). Compile both rules:

- **R-ATO-02** (priority 10): `all[ f.mins_since_sim_swap ≤ 60, counterparty.is_new == true, any[ event.amount ≥ 50000, f.out_count_10m ≥ 1 ] ]` → DECLINE / ACCOUNT_TAKEOVER / **freeze** / **stop**
- **R-ATO-03** (priority 20, **new**): `all[ f.failed_logins_45m ≥ 2, f.mins_since_sim_swap ≤ 60 ]` → HOLD / ACCOUNT_TAKEOVER / no freeze / **keep checking**

→ `ACK`. The new rule reads `f.failed_logins_45m`, a feature no earlier rule read, yet it must count the failed logins from **before** this update.

#### seq 6: TRANSFER 15,000 to `X-771` (the decision)

```json
{ "type":"TRANSFER", "account_id":"A-113", "rail":"NPSB", "device_id":"D-ff02", "geo":"Dhaka",
  "counterparty":{"account_id":"X-771","bank":"Eastern Bank","name":"Rakib Traders","first_seen":null},
  "amount":15000, "memo":"invest bonus" }
```

Pipeline:

| Step | Result |
|---|---|
| 1 money in? | No (a transfer is money-out) |
| 2 frozen? | No |
| 3 funds | 80,000 ≥ 15,000 ✔ |
| 4 rule engine | see below |
| 5 hold capacity | 0 of 5 used in the 23:00 hour → stays HOLD |
| 6 freeze | decision is not DECLINE → `actions: []` |
| 7 apply | reserve 15,000 → `balance_after = 65000`; store |

Facts at 23:20:00:

| Fact | Value | Derivation |
|---|---|---|
| `f.mins_since_sim_swap` | **15** | SIM swap 23:05 → 23:20 = 15 min |
| `counterparty.is_new` | **true** | `first_seen` is null |
| `f.out_count_10m` | **0** | no earlier outgoing payment |
| `f.failed_logins_45m` | **2** | window = [22:35, 23:20]; failed logins at **22:40** and **23:03** both inside |

(`event.amount` is read by R-ATO-02 but `event.*` is **not echoed** in `facts`.)

Rules, in priority order:

1. **R-ATO-02** (prio 10): `mins_since_sim_swap 15 ≤ 60` ✔, `is_new` ✔, `any[ 15000 ≥ 50000 ✘, out_count_10m 0 ≥ 1 ✘ ]` ✘ → **not matched**.
2. **R-ATO-03** (prio 20): `failed_logins_45m 2 ≥ 2` ✔, `15 ≤ 60` ✔ → **matched** → HOLD / ACCOUNT_TAKEOVER, continue. No more rules.

Expected response (exactly as in the file):

```json
{
  "decision": "HOLD",
  "reason_codes": ["ACCOUNT_TAKEOVER"],
  "matched_rules": ["R-ATO-03"],
  "actions": [],
  "balance_after": 65000,
  "facts": {
    "f.mins_since_sim_swap": 15,
    "counterparty.is_new": true,
    "f.out_count_10m": 0,
    "f.failed_logins_45m": 2
  },
  "explanation": "HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: f.mins_since_sim_swap=15, counterparty.is_new=true, f.out_count_10m=0, f.failed_logins_45m=2."
}
```

`facts` contains exactly the features/built-ins read by the two enabled rules: `mins_since_sim_swap`, `counterparty.is_new`, `out_count_10m`, `failed_logins_45m`.

#### seq 7: SESSION_END → ACK.

### Why this night is a good test

| Lesson | Where |
|---|---|
| Rules change mid-night and features see **pre-update** history | R-ATO-03's failed logins at seq 2–3 |
| Nested `any` inside `all`: "either … or" | R-ATO-02 narrowly misses (15,000 < 50,000, out_count 0) |
| Out-of-order: process in `seq`, answer within 8 s | seq 4 before 3 |
| `received_at` is ignored | seq 3 was received last |
| Window edges: inclusive both ends | 22:40 and 23:03 inside [22:35, 23:20] |
| "Keep checking the rest" | R-ATO-03 would not stop other rules |
| Hold reserves money | balance 80,000 → 65,000 |
| Taka score | held legit payment → −1.5 × 15,000 = −22,500; matching the official rules scores 1 |


---

# Part 5 · Build Notes, Checklist & Deliverables
### 1. Suggested architecture

```
POST /decide
  └─ parse JSON → validate (400s) → per-session lock
       ├─ duplicate? (same seq) → same payload → return stored response; different → 409 PAYLOAD_MISMATCH
       ├─ seq < next expected and not stored → 409 STALE_SEQ
       ├─ seq > next expected → park + wait ≤ gap_timeout_ms for the gap, then give up the missing slot(s)
       └─ process in seq order: compile rules / run pipeline / update history / store response
GET /health → {"status":"ok"}
```

- **State per session:** config, accounts (balance, frozen), live compiled ruleset, history (indexed by account/customer/card/device/payee), open holds, per-hour hold counters, confirmed-fraud payees, stored responses by seq, next-expected seq, set of given-up slots.
- **Serialize per session** (one mutex / actor per `session_id`). Different sessions run concurrently; they share nothing.
- **Never block the lock while waiting** for a gap in a way that deadlocks: the request that fills the gap must be able to run. Use a condition/async wait on the session with a 1500 ms deadline.
- **Idempotency**: the stored response is the source of truth; never recompute a duplicate.
- Use integers (64-bit) for amounts and sums. No floats.
- Cache compiled rules by text; compile must be fast (counts against the 8 s limit).

### 2. Pitfalls checklist

#### Ordering / delivery
- [ ] Sort by `seq` (not `ts`, not `received_at`).
- [ ] Wait for a missing seq at most `gap_timeout_ms` (1500 ms); answer well inside 8 s.
- [ ] After giving up a slot, a **late copy** (≥ 4 s later) → `409 STALE_SEQ`; it must not enter history.
- [ ] Lost events are not in history; features don't count them.
- [ ] A dropped event's ANALYST_VERDICT `ref_seq` → no money effect.
- [ ] SESSION_START arrives alone first; all other events for an unknown session → `400 UNKNOWN_SESSION`.
- [ ] Invalid (400) events are **not stored**, don't consume the seq.

#### Idempotency
- [ ] Duplicate (same seq, same payload) → exactly the first response, even after RULES_UPDATE, even for 422 compile failures.
- [ ] Same seq, different payload → `409 PAYLOAD_MISMATCH`.
- [ ] Duplicate does not touch balance, history, hold counters.

#### Money / ledger
- [ ] Available balance = opening − approved debits − open holds + credits (+ captured/credited internal).
- [ ] Money in (SALARY_CREDIT, REMITTANCE_IN): always credit, always APPROVE `["NONE"]`, even to a frozen account; no rules; `balance_after` set.
- [ ] Order: frozen (step 2) → funds (step 3) → rules.
- [ ] INTERNAL approved → credit the receiver immediately; held → credit only on LEGIT.
- [ ] FRAUD verdict on an open HOLD → release; LEGIT → capture. Second verdict → nothing.
- [ ] FRAUD verdict on a TRANSFER marks the payee as confirmed fraud **regardless of that transfer's decision**.
- [ ] `balance_after` is present on all money events (including declines: unchanged balance), absent/null on others.
- [ ] `account.balance` fact = balance **just before** this event.

#### Hold capacity
- [ ] Count per Dhaka-clock hour of the event's `ts`.
- [ ] Only final HOLDs count. A HOLD converted to APPROVE (`HOLD_CAPACITY_EXCEEDED`) doesn't.
- [ ] Capacity doesn't come back on verdict.

#### Freeze
- [ ] Only when the *final* decision is DECLINE and a matched DECLINE rule has `freeze:true`.
- [ ] Freeze lasts all night; later money-out → `ACCOUNT_FROZEN` with `matched_rules: []`, `actions: []`.

#### Rules
- [ ] Order by priority asc, then `id` codepoint asc. `enabled:false` skipped entirely.
- [ ] `stop:true` + matched → no later rules. Unmatched stop rule has no effect.
- [ ] Rule with no matches → ruleset `default`.
- [ ] Missing-fact semantics (everything but `is_missing` false, incl. `neq`/`not_in`; `not` flips).
- [ ] Strict types (bool ≠ number; "1" ≠ 1).
- [ ] `contains_any`: NFC + lowercase both sides; substring; empty-string element matches any present string.
- [ ] Unknown phrase/feature → missing, never 422 and never computed.
- [ ] `RULES_UPDATE` replaces the whole ruleset; applies to events **after** it in seq order.
- [ ] Failed compile: SESSION_START → no rules (default applies); RULES_UPDATE → previous ruleset stays.

#### Features
- [ ] Window inclusive both ends `[t−W, t]`, based on `ts`.
- [ ] "cur ✓" vs "cur ✗" per keyword (see keyword table section D7).
- [ ] Key = same account/customer/card/device/payee; missing key on the current event → feature missing.
- [ ] "Minutes since" = floor of whole minutes.
- [ ] History includes **all** processed non-duplicate events regardless of decision, including pre-update events.
- [ ] Features computed **only** for events that reach the rule engine (not for steps 1–3 responses).
- [ ] `txn.hour` uses Dhaka time (events already carry +06:00, so just the hour of `ts`).
- [ ] `counterparty.first_seen_days` uses a Dhaka calendar-day difference.

#### Response
- [ ] Non-money events: exactly `{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}`.
- [ ] `facts`: only enabled rules' keywords; `null` for missing; no `event.*`.
- [ ] `reason_codes` order matters. Multiple matched rules → in evaluation order (see the open questions in the Overview).
- [ ] `explanation` string on every money event.

#### Validation (each invalid test has exactly one problem)
- [ ] Not JSON / not object → `400 MALFORMED_JSON`.
- [ ] Missing or `null` required field → `400 MISSING_FIELD`.
- [ ] Wrong type / impossible value (amount non-integer or ≤ 0, unknown rail, bad timestamp format, bad enum) → `400 INVALID_FIELD`.
- [ ] Unknown `type` → `400 UNKNOWN_TYPE`.
- [ ] No SESSION_START yet → `400 UNKNOWN_SESSION`.
- [ ] `account_id` (or INTERNAL counterparty account) not in config.accounts → `400 UNKNOWN_ACCOUNT`.
- [ ] `memo` may be absent/null (not an error). Unknown extra fields → ignore.
- [ ] Decide which check wins when several could apply; the grader promises one problem per test.

#### Concurrency
- [ ] Bursts of ~30 requests, several nights at once: per-session serialization; no shared mutable state across sessions.
- [ ] Two withdrawals racing on one account must never overdraw.

### 3. Scenarios: the model must create its own

> **Instruction to the model building this service:** do not rely on Night 0 alone, and do not wait for a list of cases. Before calling the service done, **design and write several scenarios of your own, with a strong focus on edge cases.**
>
> - Write each scenario as a small synthetic night in the **same shape as `Night_Watch_Night_0.json`**: `waves` plus `deliveries`, where each delivery has an `event` and the expected `status` and `body`.
> - Work out every expected answer **by hand from this guide** (Parts 1–3), never by running your own implementation. If the guide is ambiguous for a case, write down the assumption you made next to the scenario.
> - Cover **every scoring dimension** in §7 and **every step of the decision pipeline**. Hunt deliberately for boundaries, empty and missing values, type mismatches, unusual orderings, repeated deliveries, rule changes mid-night, and anything this guide calls a trap, an exception, or "even when".
> - Include English rule texts you wrote yourself, phrased in the varied ways Part 2 §7 allows, and check that each compiles to exactly one rule.
> - Keep Night 0 as the baseline: it must match field for field.
> - Replay every scenario against the running service, including the deployed HTTPS URL, and diff every graded field. Fix the service, not the expected answer, unless the expected answer contradicts this guide.

### 4. Deployment and ops

- Public **HTTPS** base URL; `/health` → `200 {"status":"ok"}`.
- Free tier is fine, but beware cold-start/sleep on free hosts. Keep it **up until 12 Dec 22:00**. Consider a keep-alive; the grader tolerates 90 s on the first call only.
- No redeploys or commits after **22:00 on 10 Dec**. Do the final deploy early and replay your scenarios against the deployed URL.
- State may live in memory (nights are isolated and short) but a process restart mid-night loses the session; prefer a single long-lived instance. If you use several instances, sessions must be pinned (or state shared).
- Log request/response by (session, seq) for your own debugging.

### 5. Deliverables (submission form, before 22:00)

1. Base URL (public HTTPS).
2. GitHub repo (public or shared with the organizer account). Include README, how to run, the architecture, and how rule translation works.
3. Explanation video (tie-breaker only).

Also read the **Participant Guidelines** (rules of conduct and the submission form), a third document referenced but not provided in `problem_set/`.

### 6. Time plan for the 4-hour window (suggestion)

| Time | Goal |
|---|---|
| 0:00–0:30 | Read all docs, decide stack, scaffold `/health`, `/decide`, deploy "hello" early |
| 0:30–1:15 | Validation, session store, idempotency, ordering + gap timeout |
| 1:15–2:00 | Ledger: pipeline steps 1–3, 5–7, holds, verdicts, freeze |
| 2:00–3:00 | Features + built-ins; rule engine; English → rules translator |
| 3:00–3:30 | Write your own edge-case scenarios (§3), replay them and Night 0, fix diffs |
| 3:30–3:50 | Final deploy, smoke test on the public URL, README |
| 3:50–4:00 | Submit the form (don't leave it to the last minute), record the video |

### 7. Scoring cheat sheet

| Dimension | Marks | Mostly driven by |
|---|---|---|
| Facts & features | 18 | Correct values in `facts` (windows, keys, current-event inclusion) |
| Rule engine | 14 | Translation + evaluation, priority, stop, default |
| Concurrency | 12 | No overdraft under races |
| Out-of-order | 12 | Re-sequencing + gap timeout |
| Consequences (Taka) | 12 | Matching the correct service's saved Taka |
| Ledger | 10 | `balance_after`, holds, internal credit, verdicts |
| Idempotency | 9 | Duplicates / PAYLOAD_MISMATCH |
| Validation | 7 | 400/409 codes |
| Isolation | 6 | Per-session state |

---

# Appendix · JSON examples

The same files are also kept in `examples/` next to this document.

## A. Official Night 0 (P-03): every delivery with the exact expected status and body

`examples/Night_Watch_Night_0.json`

```json
{
  "night": "P-03",
  "path": "main",
  "waves": [
    {
      "kind": "ooo",
      "order": [
        4,
        3
      ]
    }
  ],
  "saved_reference": -22500.0,
  "saved_if_answered": -22500.0,
  "night_taka": null,
  "deliveries": [
    {
      "event": {
        "session_id": "S-014",
        "seq": 1,
        "received_at": "2026-12-10T22:30:00+06:00",
        "ts": "2026-12-10T22:30:00+06:00",
        "type": "SESSION_START",
        "config": {
          "night_start": "2026-12-10T22:30:00+06:00",
          "night_end": "2026-12-11T04:00:00+06:00",
          "hold_capacity_per_hour": 5,
          "gap_timeout_ms": 1500,
          "accounts": [
            {
              "account_id": "A-113",
              "customer_id": "C-113",
              "balance": 80000
            }
          ],
          "rules": {
            "version": "R-1",
            "default": {
              "decision": "APPROVE",
              "reason": "NONE"
            },
            "rules": [
              {
                "id": "R-ATO-02",
                "priority": 10,
                "enabled": true,
                "text": "If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid before, and on top of both of those either the amount is 50000 Taka or more or the account has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, then decline it as an account takeover, freeze the account, and don't check any further rules."
              }
            ]
          }
        }
      },
      "wave": "seq",
      "status": 200,
      "body": {
        "decision": "ACK",
        "reason_codes": [
          "NONE"
        ],
        "matched_rules": [],
        "actions": []
      }
    },
    {
      "event": {
        "session_id": "S-014",
        "seq": 2,
        "received_at": "2026-12-10T22:40:02+06:00",
        "ts": "2026-12-10T22:40:00+06:00",
        "type": "LOGIN",
        "customer": {
          "id": "C-113",
          "segment": "SALARIED",
          "age_band": "26-35",
          "avg_monthly_out": 30000,
          "home_geo": "Rajshahi",
          "account_age_days": 1460,
          "last_active_days": 1
        },
        "device_id": "D-ff02",
        "geo": "Dhaka",
        "success": false
      },
      "wave": "seq",
      "status": 200,
      "body": {
        "decision": "ACK",
        "reason_codes": [
          "NONE"
        ],
        "matched_rules": [],
        "actions": []
      }
    },
    {
      "event": {
        "session_id": "S-014",
        "seq": 3,
        "received_at": "2026-12-10T23:06:10+06:00",
        "ts": "2026-12-10T23:03:00+06:00",
        "type": "LOGIN",
        "customer": {
          "id": "C-113",
          "segment": "SALARIED",
          "age_band": "26-35",
          "avg_monthly_out": 30000,
          "home_geo": "Rajshahi",
          "account_age_days": 1460,
          "last_active_days": 1
        },
        "device_id": "D-ff02",
        "geo": "Dhaka",
        "success": false
      },
      "wave": "ooo",
      "block": 0,
      "status": 200,
      "body": {
        "decision": "ACK",
        "reason_codes": [
          "NONE"
        ],
        "matched_rules": [],
        "actions": []
      }
    },
    {
      "event": {
        "session_id": "S-014",
        "seq": 4,
        "received_at": "2026-12-10T23:05:04+06:00",
        "ts": "2026-12-10T23:05:00+06:00",
        "type": "SIM_SWAP",
        "customer": {
          "id": "C-113",
          "segment": "SALARIED",
          "age_band": "26-35",
          "avg_monthly_out": 30000,
          "home_geo": "Rajshahi",
          "account_age_days": 1460,
          "last_active_days": 1
        }
      },
      "wave": "ooo",
      "block": 0,
      "status": 200,
      "body": {
        "decision": "ACK",
        "reason_codes": [
          "NONE"
        ],
        "matched_rules": [],
        "actions": []
      }
    },
    {
      "event": {
        "session_id": "S-014",
        "seq": 5,
        "received_at": "2026-12-10T23:10:00+06:00",
        "ts": "2026-12-10T23:10:00+06:00",
        "type": "RULES_UPDATE",
        "rules": {
          "version": "R-2",
          "default": {
            "decision": "APPROVE",
            "reason": "NONE"
          },
          "rules": [
            {
              "id": "R-ATO-02",
              "priority": 10,
              "enabled": true,
              "text": "Decline it as an account takeover and freeze the account when three things come together: the customer's latest SIM swap was 60 minutes ago or less, it's a transfer to a payee this customer has never paid before, and either the amount is at least 50000 Taka or this account already made at least 1 outgoing payment (a transfer, MFS cash-out, card payment or bill payment) in the 10 minutes before this one. Once that matches, don't check any further rules."
            },
            {
              "id": "R-ATO-03",
              "priority": 20,
              "enabled": true,
              "text": "If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest."
            }
          ]
        }
      },
      "wave": "seq",
      "status": 200,
      "body": {
        "decision": "ACK",
        "reason_codes": [
          "NONE"
        ],
        "matched_rules": [],
        "actions": []
      }
    },
    {
      "event": {
        "session_id": "S-014",
        "seq": 6,
        "received_at": "2026-12-10T23:20:03+06:00",
        "ts": "2026-12-10T23:20:00+06:00",
        "type": "TRANSFER",
        "customer": {
          "id": "C-113",
          "segment": "SALARIED",
          "age_band": "26-35",
          "avg_monthly_out": 30000,
          "home_geo": "Rajshahi",
          "account_age_days": 1460,
          "last_active_days": 1
        },
        "account_id": "A-113",
        "rail": "NPSB",
        "device_id": "D-ff02",
        "geo": "Dhaka",
        "counterparty": {
          "account_id": "X-771",
          "bank": "Eastern Bank",
          "name": "Rakib Traders",
          "first_seen": null
        },
        "amount": 15000,
        "memo": "invest bonus"
      },
      "wave": "seq",
      "status": 200,
      "body": {
        "decision": "HOLD",
        "reason_codes": [
          "ACCOUNT_TAKEOVER"
        ],
        "matched_rules": [
          "R-ATO-03"
        ],
        "actions": [],
        "balance_after": 65000,
        "facts": {
          "f.mins_since_sim_swap": 15,
          "counterparty.is_new": true,
          "f.out_count_10m": 0,
          "f.failed_logins_45m": 2
        },
        "explanation": "HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: f.mins_since_sim_swap=15, counterparty.is_new=true, f.out_count_10m=0, f.failed_logins_45m=2."
      }
    },
    {
      "event": {
        "session_id": "S-014",
        "seq": 7,
        "received_at": "2026-12-10T23:30:00+06:00",
        "ts": "2026-12-10T23:30:00+06:00",
        "type": "SESSION_END"
      },
      "wave": "seq",
      "status": 200,
      "body": {
        "decision": "ACK",
        "reason_codes": [
          "NONE"
        ],
        "matched_rules": [],
        "actions": []
      }
    }
  ]
}
```

## B. Sample request for every event type (synthetic)

`examples/requests_all_event_types.json`

```json
{
  "_note": "One sample request per event type (synthetic, session S-DEMO). Fields per Problem Statement 7.3-7.7.",
  "SESSION_START": {
    "session_id": "S-DEMO",
    "seq": 1,
    "type": "SESSION_START",
    "ts": "2026-12-10T22:30:00+06:00",
    "received_at": "2026-12-10T22:30:00+06:00",
    "config": {
      "night_start": "2026-12-10T22:30:00+06:00",
      "night_end": "2026-12-11T04:00:00+06:00",
      "hold_capacity_per_hour": 5,
      "gap_timeout_ms": 1500,
      "accounts": [
        {
          "account_id": "A-113",
          "customer_id": "C-113",
          "balance": 80000
        },
        {
          "account_id": "A-200",
          "customer_id": "C-200",
          "balance": 5000
        }
      ],
      "rules": {
        "version": "R-1",
        "default": {
          "decision": "APPROVE",
          "reason": "NONE"
        },
        "rules": [
          {
            "id": "R-ATO-02",
            "priority": 10,
            "enabled": true,
            "text": "If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid before, and on top of both of those either the amount is 50000 Taka or more or the account has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, then decline it as an account takeover, freeze the account, and don't check any further rules."
          }
        ]
      }
    }
  },
  "LOGIN": {
    "session_id": "S-DEMO",
    "seq": 2,
    "type": "LOGIN",
    "ts": "2026-12-10T23:00:00+06:00",
    "received_at": "2026-12-10T23:00:00+06:00",
    "customer": {
      "id": "C-113",
      "segment": "SALARIED",
      "age_band": "26-35",
      "avg_monthly_out": 30000,
      "home_geo": "Rajshahi",
      "account_age_days": 1460,
      "last_active_days": 1
    },
    "device_id": "D-ff02",
    "geo": "Dhaka",
    "success": false
  },
  "SIM_SWAP": {
    "session_id": "S-DEMO",
    "seq": 3,
    "type": "SIM_SWAP",
    "ts": "2026-12-10T23:01:00+06:00",
    "received_at": "2026-12-10T23:01:00+06:00",
    "customer": {
      "id": "C-113",
      "segment": "SALARIED",
      "age_band": "26-35",
      "avg_monthly_out": 30000,
      "home_geo": "Rajshahi",
      "account_age_days": 1460,
      "last_active_days": 1
    }
  },
  "DEVICE_CHANGE": {
    "session_id": "S-DEMO",
    "seq": 4,
    "type": "DEVICE_CHANGE",
    "ts": "2026-12-10T23:02:00+06:00",
    "received_at": "2026-12-10T23:02:00+06:00",
    "customer": {
      "id": "C-113",
      "segment": "SALARIED",
      "age_band": "26-35",
      "avg_monthly_out": 30000,
      "home_geo": "Rajshahi",
      "account_age_days": 1460,
      "last_active_days": 1
    },
    "old_device_id": "D-aa01",
    "new_device_id": "D-ff02"
  },
  "PASSWORD_RESET": {
    "session_id": "S-DEMO",
    "seq": 5,
    "type": "PASSWORD_RESET",
    "ts": "2026-12-10T23:03:00+06:00",
    "received_at": "2026-12-10T23:03:00+06:00",
    "customer": {
      "id": "C-113",
      "segment": "SALARIED",
      "age_band": "26-35",
      "avg_monthly_out": 30000,
      "home_geo": "Rajshahi",
      "account_age_days": 1460,
      "last_active_days": 1
    },
    "device_id": "D-ff02",
    "method": "CALL_CENTER"
  },
  "BENEFICIARY_ADD": {
    "session_id": "S-DEMO",
    "seq": 6,
    "type": "BENEFICIARY_ADD",
    "ts": "2026-12-10T23:04:00+06:00",
    "received_at": "2026-12-10T23:04:00+06:00",
    "customer": {
      "id": "C-113",
      "segment": "SALARIED",
      "age_band": "26-35",
      "avg_monthly_out": 30000,
      "home_geo": "Rajshahi",
      "account_age_days": 1460,
      "last_active_days": 1
    },
    "beneficiary": {
      "account_id": "X-771",
      "bank": "Eastern Bank",
      "name": "Rakib Traders"
    }
  },
  "RULES_UPDATE": {
    "session_id": "S-DEMO",
    "seq": 7,
    "type": "RULES_UPDATE",
    "ts": "2026-12-10T23:05:00+06:00",
    "received_at": "2026-12-10T23:05:00+06:00",
    "rules": {
      "version": "R-2",
      "default": {
        "decision": "APPROVE",
        "reason": "NONE"
      },
      "rules": [
        {
          "id": "R-CT-01",
          "priority": 5,
          "enabled": true,
          "text": "Hold it for the analysts as card testing, and keep checking the rest, when the same card has made 3 or more card payments of 100 Taka or less in the 10 minutes before this one."
        }
      ]
    }
  },
  "TRANSFER": {
    "session_id": "S-DEMO",
    "seq": 8,
    "type": "TRANSFER",
    "ts": "2026-12-10T23:06:00+06:00",
    "received_at": "2026-12-10T23:06:00+06:00",
    "customer": {
      "id": "C-113",
      "segment": "SALARIED",
      "age_band": "26-35",
      "avg_monthly_out": 30000,
      "home_geo": "Rajshahi",
      "account_age_days": 1460,
      "last_active_days": 1
    },
    "account_id": "A-113",
    "amount": 15000,
    "rail": "NPSB",
    "device_id": "D-ff02",
    "geo": "Dhaka",
    "counterparty": {
      "account_id": "X-771",
      "bank": "Eastern Bank",
      "name": "Rakib Traders",
      "first_seen": null
    },
    "memo": "invest bonus"
  },
  "TRANSFER_INTERNAL": {
    "session_id": "S-DEMO",
    "seq": 9,
    "type": "TRANSFER",
    "ts": "2026-12-10T23:07:00+06:00",
    "received_at": "2026-12-10T23:07:00+06:00",
    "customer": {
      "id": "C-113",
      "segment": "SALARIED",
      "age_band": "26-35",
      "avg_monthly_out": 30000,
      "home_geo": "Rajshahi",
      "account_age_days": 1460,
      "last_active_days": 1
    },
    "account_id": "A-113",
    "amount": 2000,
    "rail": "INTERNAL",
    "device_id": "D-ff02",
    "geo": "Rajshahi",
    "counterparty": {
      "account_id": "A-200",
      "bank": "Byte City Bank",
      "name": "Karim",
      "first_seen": "2025-06-01"
    },
    "memo": null
  },
  "MFS_CASHOUT": {
    "session_id": "S-DEMO",
    "seq": 10,
    "type": "MFS_CASHOUT",
    "ts": "2026-12-10T23:08:00+06:00",
    "received_at": "2026-12-10T23:08:00+06:00",
    "customer": {
      "id": "C-113",
      "segment": "SALARIED",
      "age_band": "26-35",
      "avg_monthly_out": 30000,
      "home_geo": "Rajshahi",
      "account_age_days": 1460,
      "last_active_days": 1
    },
    "account_id": "A-113",
    "amount": 5000,
    "agent_id": "AG-55",
    "geo": "Dhaka",
    "memo": "Cash"
  },
  "CARD_TXN": {
    "session_id": "S-DEMO",
    "seq": 11,
    "type": "CARD_TXN",
    "ts": "2026-12-10T23:09:00+06:00",
    "received_at": "2026-12-10T23:09:00+06:00",
    "customer": {
      "id": "C-113",
      "segment": "SALARIED",
      "age_band": "26-35",
      "avg_monthly_out": 30000,
      "home_geo": "Rajshahi",
      "account_age_days": 1460,
      "last_active_days": 1
    },
    "account_id": "A-113",
    "amount": 90,
    "card_id": "CARD-9",
    "merchant": {
      "id": "M-1",
      "category": "GROCERY",
      "country": "BD"
    },
    "entry_mode": "ONLINE"
  },
  "BILL_PAY": {
    "session_id": "S-DEMO",
    "seq": 12,
    "type": "BILL_PAY",
    "ts": "2026-12-10T23:10:00+06:00",
    "received_at": "2026-12-10T23:10:00+06:00",
    "customer": {
      "id": "C-113",
      "segment": "SALARIED",
      "age_band": "26-35",
      "avg_monthly_out": 30000,
      "home_geo": "Rajshahi",
      "account_age_days": 1460,
      "last_active_days": 1
    },
    "account_id": "A-113",
    "amount": 1200,
    "biller_category": "ELECTRICITY"
  },
  "SALARY_CREDIT": {
    "session_id": "S-DEMO",
    "seq": 13,
    "type": "SALARY_CREDIT",
    "ts": "2026-12-10T23:11:00+06:00",
    "received_at": "2026-12-10T23:11:00+06:00",
    "customer": {
      "id": "C-113",
      "segment": "SALARIED",
      "age_band": "26-35",
      "avg_monthly_out": 30000,
      "home_geo": "Rajshahi",
      "account_age_days": 1460,
      "last_active_days": 1
    },
    "account_id": "A-113",
    "amount": 40000,
    "source": "Acme Ltd"
  },
  "REMITTANCE_IN": {
    "session_id": "S-DEMO",
    "seq": 14,
    "type": "REMITTANCE_IN",
    "ts": "2026-12-10T23:12:00+06:00",
    "received_at": "2026-12-10T23:12:00+06:00",
    "customer": {
      "id": "C-113",
      "segment": "SALARIED",
      "age_band": "26-35",
      "avg_monthly_out": 30000,
      "home_geo": "Rajshahi",
      "account_age_days": 1460,
      "last_active_days": 1
    },
    "account_id": "A-113",
    "amount": 25000,
    "source_country": "MY"
  },
  "ANALYST_VERDICT": {
    "session_id": "S-DEMO",
    "seq": 15,
    "type": "ANALYST_VERDICT",
    "ts": "2026-12-10T23:13:00+06:00",
    "received_at": "2026-12-10T23:13:00+06:00",
    "ref_seq": 8,
    "verdict": "FRAUD"
  },
  "SESSION_END": {
    "session_id": "S-DEMO",
    "seq": 16,
    "type": "SESSION_END",
    "ts": "2026-12-10T23:30:00+06:00",
    "received_at": "2026-12-10T23:30:00+06:00"
  }
}
```

## C. Sample responses (ACK, HOLD, DECLINE+FREEZE, money-in, frozen, insufficient funds, capacity exceeded, default)

`examples/responses_samples.json`

```json
{
  "_note": "Response shapes. Numbers are illustrative except where marked from Night 0.",
  "ack_non_money_event": {
    "decision": "ACK",
    "reason_codes": [
      "NONE"
    ],
    "matched_rules": [],
    "actions": []
  },
  "hold_from_night0_seq6": {
    "decision": "HOLD",
    "reason_codes": [
      "ACCOUNT_TAKEOVER"
    ],
    "matched_rules": [
      "R-ATO-03"
    ],
    "actions": [],
    "balance_after": 65000,
    "facts": {
      "f.mins_since_sim_swap": 15,
      "counterparty.is_new": true,
      "f.out_count_10m": 0,
      "f.failed_logins_45m": 2
    },
    "explanation": "HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: f.mins_since_sim_swap=15, counterparty.is_new=true, f.out_count_10m=0, f.failed_logins_45m=2."
  },
  "decline_with_freeze": {
    "decision": "DECLINE",
    "reason_codes": [
      "ACCOUNT_TAKEOVER"
    ],
    "matched_rules": [
      "R-ATO-02"
    ],
    "actions": [
      {
        "type": "FREEZE",
        "account_id": "A-113"
      }
    ],
    "balance_after": 80000,
    "facts": {
      "f.mins_since_sim_swap": 15,
      "counterparty.is_new": true,
      "f.out_count_10m": 0,
      "f.failed_logins_45m": 2
    },
    "explanation": "DECLINE by R-ATO-02 (ACCOUNT_TAKEOVER): amount 60000 >= 50000; account frozen; stop."
  },
  "money_in_approve": {
    "decision": "APPROVE",
    "reason_codes": [
      "NONE"
    ],
    "matched_rules": [],
    "actions": [],
    "balance_after": 105000,
    "explanation": "Money coming in is always credited; no rules evaluated."
  },
  "decline_account_frozen": {
    "decision": "DECLINE",
    "reason_codes": [
      "ACCOUNT_FROZEN"
    ],
    "matched_rules": [],
    "actions": [],
    "balance_after": 80000,
    "explanation": "Account A-113 is frozen."
  },
  "decline_insufficient_funds": {
    "decision": "DECLINE",
    "reason_codes": [
      "INSUFFICIENT_FUNDS"
    ],
    "matched_rules": [],
    "actions": [],
    "balance_after": 3000,
    "explanation": "Available balance 3000 is lower than amount 5000."
  },
  "hold_capacity_exceeded": {
    "decision": "APPROVE",
    "reason_codes": [
      "HOLD_CAPACITY_EXCEEDED"
    ],
    "matched_rules": [
      "R-ATO-03"
    ],
    "actions": [],
    "balance_after": 50000,
    "facts": {
      "f.mins_since_sim_swap": 20,
      "counterparty.is_new": true,
      "f.out_count_10m": 1,
      "f.failed_logins_45m": 2
    },
    "explanation": "Rules said HOLD (R-ATO-03) but this hour's 5 holds are used; approved."
  },
  "default_approve_no_match": {
    "decision": "APPROVE",
    "reason_codes": [
      "NONE"
    ],
    "matched_rules": [],
    "actions": [],
    "balance_after": 78000,
    "facts": {
      "f.mins_since_sim_swap": null,
      "counterparty.is_new": false,
      "f.out_count_10m": 0,
      "f.failed_logins_45m": 0
    },
    "explanation": "No rule matched; default APPROVE."
  },
  "health": {
    "status": "ok"
  }
}
```

## D. Error responses (400 / 409 / 422)

`examples/error_samples.json`

```json
{
  "_note": "Error responses: HTTP status + body {\"error\": CODE}. Both are graded.",
  "cases": [
    {
      "status": 400,
      "body": {
        "error": "MALFORMED_JSON"
      },
      "example_request": "{\"session_id\": \"S-DEMO\", \"seq\": 2,",
      "when": "Body not valid JSON or not a JSON object"
    },
    {
      "status": 400,
      "body": {
        "error": "MISSING_FIELD"
      },
      "example_request": {
        "session_id": "S-DEMO",
        "seq": 8,
        "type": "TRANSFER",
        "ts": "2026-12-10T23:06:00+06:00",
        "received_at": "2026-12-10T23:06:00+06:00",
        "customer": {
          "id": "C-113",
          "segment": "SALARIED",
          "age_band": "26-35",
          "avg_monthly_out": 30000,
          "home_geo": "Rajshahi",
          "account_age_days": 1460,
          "last_active_days": 1
        },
        "account_id": "A-113",
        "amount": null,
        "rail": "NPSB",
        "device_id": "D-ff02",
        "geo": "Dhaka",
        "counterparty": {
          "account_id": "X-771",
          "bank": "Eastern Bank",
          "name": "Rakib Traders",
          "first_seen": null
        }
      },
      "when": "Required field absent or null (amount is null here)"
    },
    {
      "status": 400,
      "body": {
        "error": "INVALID_FIELD"
      },
      "example_request": {
        "session_id": "S-DEMO",
        "seq": 8,
        "type": "TRANSFER",
        "ts": "2026-12-10T23:06:00+06:00",
        "received_at": "2026-12-10T23:06:00+06:00",
        "customer": {
          "id": "C-113",
          "segment": "SALARIED",
          "age_band": "26-35",
          "avg_monthly_out": 30000,
          "home_geo": "Rajshahi",
          "account_age_days": 1460,
          "last_active_days": 1
        },
        "account_id": "A-113",
        "amount": -50,
        "rail": "SWIFT",
        "device_id": "D-ff02",
        "geo": "Dhaka",
        "counterparty": {
          "account_id": "X-771",
          "bank": "Eastern Bank",
          "name": "Rakib Traders",
          "first_seen": null
        }
      },
      "when": "Wrong type / impossible value (non-positive amount, unknown rail, bad timestamp). Real tests have only one problem each."
    },
    {
      "status": 400,
      "body": {
        "error": "UNKNOWN_TYPE"
      },
      "example_request": {
        "session_id": "S-DEMO",
        "seq": 8,
        "type": "WIRE",
        "ts": "2026-12-10T23:06:00+06:00",
        "received_at": "2026-12-10T23:06:00+06:00"
      },
      "when": "type not an event type"
    },
    {
      "status": 400,
      "body": {
        "error": "UNKNOWN_SESSION"
      },
      "example_request": {
        "session_id": "S-NEVER-STARTED",
        "seq": 2,
        "type": "LOGIN",
        "ts": "2026-12-10T23:00:00+06:00",
        "received_at": "2026-12-10T23:00:00+06:00",
        "customer": {
          "id": "C-113",
          "segment": "SALARIED",
          "age_band": "26-35",
          "avg_monthly_out": 30000,
          "home_geo": "Rajshahi",
          "account_age_days": 1460,
          "last_active_days": 1
        },
        "device_id": "D-1",
        "geo": "Dhaka",
        "success": true
      },
      "when": "No SESSION_START for this session_id"
    },
    {
      "status": 400,
      "body": {
        "error": "UNKNOWN_ACCOUNT"
      },
      "example_request": {
        "session_id": "S-DEMO",
        "seq": 12,
        "type": "BILL_PAY",
        "ts": "2026-12-10T23:10:00+06:00",
        "received_at": "2026-12-10T23:10:00+06:00",
        "customer": {
          "id": "C-113",
          "segment": "SALARIED",
          "age_band": "26-35",
          "avg_monthly_out": 30000,
          "home_geo": "Rajshahi",
          "account_age_days": 1460,
          "last_active_days": 1
        },
        "account_id": "A-999",
        "amount": 1200,
        "biller_category": "ELECTRICITY"
      },
      "when": "account_id (or INTERNAL counterparty) not in config.accounts"
    },
    {
      "status": 409,
      "body": {
        "error": "PAYLOAD_MISMATCH"
      },
      "when": "Seq already stored, arriving again with a different payload"
    },
    {
      "status": 409,
      "body": {
        "error": "STALE_SEQ"
      },
      "when": "Seq arrives after the night already moved past it without it (slot given up after gap timeout)"
    },
    {
      "status": 422,
      "body": {
        "error": "COMPILATION_FAILED"
      },
      "when": "Could not compile rules on SESSION_START / RULES_UPDATE. Takes the seq's turn; never the expected answer."
    }
  ]
}
```

## E. English rule text → compiled rule

`examples/compiled_rules_samples.json`

```json
{
  "_note": "English rule text -> compiled rule. The first two are official (Rule Language 1.7, Night 0); the rest are illustrative, written per the desk's conventions.",
  "samples": [
    {
      "source": "official R-2 / R-ATO-02",
      "text": "Decline it as an account takeover and freeze the account when three things come together: the customer's latest SIM swap was 60 minutes ago or less, it's a transfer to a payee this customer has never paid before, and either the amount is at least 50000 Taka or this account already made at least 1 outgoing payment (a transfer, MFS cash-out, card payment or bill payment) in the 10 minutes before this one. Once that matches, don't check any further rules.",
      "compiled": {
        "id": "R-ATO-02",
        "when": {
          "all": [
            {
              "fact": "f.mins_since_sim_swap",
              "op": "lte",
              "value": 60
            },
            {
              "fact": "counterparty.is_new",
              "op": "eq",
              "value": true
            },
            {
              "any": [
                {
                  "fact": "event.amount",
                  "op": "gte",
                  "value": 50000
                },
                {
                  "fact": "f.out_count_10m",
                  "op": "gte",
                  "value": 1
                }
              ]
            }
          ]
        },
        "then": {
          "decision": "DECLINE",
          "reason": "ACCOUNT_TAKEOVER",
          "freeze": true
        },
        "stop": true
      }
    },
    {
      "source": "official R-2 / R-ATO-03",
      "text": "If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest.",
      "compiled": {
        "id": "R-ATO-03",
        "when": {
          "all": [
            {
              "fact": "f.failed_logins_45m",
              "op": "gte",
              "value": 2
            },
            {
              "fact": "f.mins_since_sim_swap",
              "op": "lte",
              "value": 60
            }
          ]
        },
        "then": {
          "decision": "HOLD",
          "reason": "ACCOUNT_TAKEOVER",
          "freeze": false
        },
        "stop": false
      }
    },
    {
      "source": "illustrative",
      "text": "Hold it for the analysts as card testing, and keep checking the rest, when the same card has made 3 or more card payments of 100 Taka or less in the 10 minutes before this one.",
      "compiled": {
        "id": "R-CT-01",
        "when": {
          "fact": "f.small_card_10m",
          "op": "gte",
          "value": 3
        },
        "then": {
          "decision": "HOLD",
          "reason": "CARD_TESTING",
          "freeze": false
        },
        "stop": false
      }
    },
    {
      "source": "illustrative",
      "text": "If the customer is an elderly customer and the memo contains any of these, ignoring case: \"gift\", \"lottery\", \"পুরস্কার\", then hold it for the analysts as a social engineering scam, and keep checking the rest.",
      "compiled": {
        "id": "R-SE-01",
        "when": {
          "all": [
            {
              "fact": "event.customer.segment",
              "op": "eq",
              "value": "ELDERLY"
            },
            {
              "fact": "event.memo",
              "op": "contains_any",
              "value": [
                "gift",
                "lottery",
                "পুরস্কার"
              ]
            }
          ]
        },
        "then": {
          "decision": "HOLD",
          "reason": "SOCIAL_ENGINEERING_SCAM",
          "freeze": false
        },
        "stop": false
      }
    },
    {
      "source": "illustrative",
      "text": "Decline it as mule activity and don't check any further rules if 3 or more different accounts, counting this one, sent transfers to this payee in the 15 minutes before this event.",
      "compiled": {
        "id": "R-MULE-01",
        "when": {
          "fact": "f.senders_15m",
          "op": "gte",
          "value": 3
        },
        "then": {
          "decision": "DECLINE",
          "reason": "MULE_ACTIVITY",
          "freeze": false
        },
        "stop": true
      }
    },
    {
      "source": "illustrative",
      "text": "If the customer was last active more than 365 days before tonight, and it is not the case that both the payment is made from the customer's home location and the amount is less than 5000 Taka, decline it as a dormant reactivation, freeze the account, and don't check any further rules.",
      "compiled": {
        "id": "R-DOR-01",
        "when": {
          "all": [
            {
              "fact": "event.customer.last_active_days",
              "op": "gt",
              "value": 365
            },
            {
              "not": {
                "all": [
                  {
                    "fact": "txn.geo_is_home",
                    "op": "eq",
                    "value": true
                  },
                  {
                    "fact": "event.amount",
                    "op": "lt",
                    "value": 5000
                  }
                ]
              }
            }
          ]
        },
        "then": {
          "decision": "DECLINE",
          "reason": "DORMANT_REACTIVATION",
          "freeze": true
        },
        "stop": true
      }
    },
    {
      "source": "illustrative: undefined fact -> missing",
      "text": "If the customer's risk score is 80 or more, decline it with no fraud reason, and keep checking the rest.",
      "compiled": {
        "id": "R-X-01",
        "when": {
          "fact": "undefined.risk_score",
          "op": "gte",
          "value": 80
        },
        "then": {
          "decision": "DECLINE",
          "reason": "NONE",
          "freeze": false
        },
        "stop": false
      },
      "note": "Risk score is not in the keyword table: the leaf reads a missing fact and is always false. Do NOT 422."
    },
    {
      "source": "illustrative: confirmed fraud payee",
      "text": "Decline it as mule activity, and don't check any further rules, if the bank's analysts have confirmed the payee as a fraudster, that is, whether the payee is a confirmed fraudster equals true.",
      "compiled": {
        "id": "R-CF-01",
        "when": {
          "fact": "counterparty.confirmed_fraud",
          "op": "eq",
          "value": true
        },
        "then": {
          "decision": "DECLINE",
          "reason": "MULE_ACTIVITY",
          "freeze": false
        },
        "stop": true
      }
    }
  ]
}
```

