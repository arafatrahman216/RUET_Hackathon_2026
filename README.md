# RUET_Hackathon_2026 — Night Watch

Real-time fraud rule engine for the RUET CSE Fest 2K27 AI Hackathon (Mission 01).
The full problem is in [Problem_md/Night_Watch_Complete_Guide.md](Problem_md/Night_Watch_Complete_Guide.md).

## Run

```bash
pip install -r requirements.txt
cp .env.example .env        # add your Gemini keys (comma separated) and OmniRoute settings
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
python scripts/replay.py Problem_md/examples/Night_Watch_Night_0.json --url http://localhost:8000
```

Use **one worker** on an **always-on** host. Each night's state lives in memory, so a restart or sleep during the 48-hour evaluation loses the nights in progress.

## Endpoints

- `GET /health` returns `{"status":"ok"}`
- `POST /decide` takes one event and returns one decision

## How each scoring dimension is handled

| Dimension | Where |
|---|---|
| Facts & features (18) | `app/features.py`: one table defines every `f.*` feature (types, key, window, whether the current event counts); all built-in facts; facts are captured **before** money moves |
| Rule engine (14) | `app/rules/`: the English is compiled by the LLM against a keyword list generated from the same table, checked against the known keywords, retried once with the errors fed back, and cached in `rule_cache.json`. A rule that still fails is compiled by the fallback parser (`parser.py`) if it can read it confidently; otherwise it never matches. Either way the ruleset is ACKed instead of returning 422, and the background LLM compile replaces the fallback when it lands. `evaluator.py` applies the exact missing-value and type rules |
| Concurrency (12) | One lock per night (`asyncio.Condition`). Events of a night run one at a time in seq order; different nights run in parallel |
| Out-of-order (12) | `main.py` `ordered()`: queues events by seq, waits at most `gap_timeout_ms` for a missing one, gives up the slot, and answers a late copy with `409 STALE_SEQ` |
| Consequences (12) / Ledger (10) | `app/pipeline.py`: pipeline steps 1–7, holds reserved, hold capacity per Dhaka hour, freeze, INTERNAL credit, FRAUD/LEGIT verdicts, confirmed-fraud payees |
| Idempotency (9) | Every answer is stored by seq. A duplicate gets the stored answer; a changed payload gets `409 PAYLOAD_MISMATCH` (exact JSON compare, `received_at` ignored) |
| Validation (7) | `app/validation.py`: field rules for every event type |
| Isolation (6) | `SessionStore`: nothing is shared between nights except the rule cache, which only maps text to rule |

## LLM routing (compiles English rules)

1. **Gemini (primary).**
   - **Keys:** `GEMINI_API_KEYS` is a comma-separated list, used in rotation.
   - **Thinking:** `GEMINI_THINKING=off` sends `thinkingLevel: minimal` (`thinkingBudget: 0` on 2.x models). On `gemini-3.6-flash`, thinking took a tiny call from about 16 s to about 1 s. If a model rejects the setting, it is dropped and the same key is retried.
2. **Groq (second).**
   - **When:** used when every Gemini key fails.
   - **Keys:** `GROQ_API_KEYS` is comma-separated and used in rotation.
   - **Models:** `GROQ_MODELS` is tried in order: `gpt-oss-120b`, then `gpt-oss-20b`, then `qwen3.8-27b`. Free-tier limits are per model: 8000 tokens/min and 1000 requests/day, and one compile is about 3500 tokens.
   - **Quota tracking:** after each answer, the `x-ratelimit` headers are read. A key and model with fewer than `GROQ_MIN_TOKENS_LEFT` tokens left are skipped until their reset, so no request is wasted on a certain 429.
   - **Reserved time:** `GROQ_RESERVE_S` (2.4 s) of the budget is kept for Groq.
3. **OmniRoute (third).** An OpenAI-compatible endpoint, off unless `OMNIROUTE_MODEL` is set.
4. **Fallback parser (last).** See below.
5. **Key benching (all providers).**
   - **429:** the key is benched for the server's `retry-after`.
   - **401/403/404:** benched for the cooldown.
   - **Timeouts and 5xx:** temporary, so the key is not benched.
6. **Time.** One budget (`COMPILE_BUDGET_S`, 6 s) covers everything, and each Gemini call is capped at `LLM_ATTEMPT_TIMEOUT_S` (3.5 s). A `RULES_UPDATE` starts compiling the moment it arrives.
7. **Background retries.** A rule that missed the budget keeps retrying for `BACKGROUND_COMPILE_S`. The pause doubles after each failure, up to `BACKGROUND_RETRY_MAX_PAUSE_S` (30 s), so an outage or a rate limit is not hammered.

**Gemini model.** The benchmark was run on 10 Dec, with thinking off, Gemini alone, and the compile prompt for real rules:

| Model | Result | Speed |
|---|---|---|
| **gemini-3.5-flash-lite** (chosen) | 16/18 correct, 0 wrong; the 2 errors were Google overload (503) and timeouts | median 1.45 s |
| gemini-3.6-flash | 4/6 correct; 503s and timeouts | median 3.9 s; up to 16 s with thinking on |
| gemini-3.1-flash-lite | 0/6; every call returned 503 (overloaded) | – |
| gemini-2.5-flash(-lite) | 404, "no longer available to new users" | – |

Gemini's free tier also limits requests per minute per key. A 429 benches that key for the `retryDelay` Gemini sends.

**Full chain, live:** a SESSION_START-style compile of 6 rules in parallel was answered in 4.6 s, all 6 correct and all by an LLM (Gemini Lite 5, Groq 1).

## Combining several matched rules: confirmed by the organizers

- **Decision:** the strictest matched decision wins, DECLINE > HOLD > APPROVE (`RULE_COMBINE=severity`).
- **reason_codes:** only from matched rules **whose decision is the winning decision**, in evaluation order. Not specified, so kept as our choice: duplicates removed, and `NONE` dropped when a fraud reason is present.
- **Duplicates:** same `session_id`, `seq` and payload; `received_at` may differ. It is ignored when comparing.

The code is `combine()` in `app/pipeline.py`. `scripts/simulate_combine.py` was the pre-answer risk analysis and is no longer needed for the decision.

## Tests (all offline: no API calls, `rule_cache.json` untouched)

```bash
python -m tests.run_tests          # 12 scenarios graded per scoring dimension + 7 resilience tests (writes tests/TEST_RESULTS.md)
python tests/build_scenarios.py    # regenerate tests/edge_nights/*.json (expected answers by hand)
python tests/run_scenarios.py      # Night 0 + edge nights, one at a time and then all at once
python -m tests.test_parser        # fallback parser: 82 rule texts + wiring test (--held-out / --fresh for unseen batches)
python -m tests.test_llm_chain     # LLM chain with mocked HTTP: order, Groq model fallback, quota skip, benching, thinking
python -m tests.run_tests --llm    # LIVE: compiles 18 rule texts with the real API keys (costs API calls)
```

`run_tests` covers ledger, rule order, rule-language traps, feature windows, holds and verdicts, out-of-order, validation, a 30-request burst, isolation, and compile resilience. The edge nights add rule combination and `stop`, every verdict edge case, about 40 facts at window edges, operator semantics, and a concurrent replay of all nights.

## Fallback parser (`app/rules/parser.py`)

The parser is used only when the LLM fails or misses `COMPILE_BUDGET_S`. It relies on the desk's fixed conventions: closed outcome words, digits, quoted values, explicit grouping words, and facts named by meaning. It returns `None` when it is not confident (an unparsed piece, an unused number, a dropped `not`, or the outcome not said exactly once), and then the old never-match placeholder applies.

| Measurement (first attempt, before any tuning on that batch) | Correct | Declined | Wrong |
|---|---|---|---|
| First unseen batch (30 texts) | 27 | 2 | 1 |
| Second unseen batch (15 texts + 3 that must be refused) | 17 | 0 | 0 |

The issues found were fixed. The full set (82 texts) now passes.

## Layout

```
app/
  main.py          /health, /decide, seq ordering, duplicates, gap timeout, early compile
  config.py        env settings
  constants.py     event types, enums, the plain ACK
  validation.py    400 / 409 rules, one spec per event type
  session.py       per-night state: accounts, history, holds, stored answers
  pipeline.py      decision pipeline, combine(), ledger, verdicts
  features.py      feature table + built-in facts + event fields (also feeds the prompt)
  rules/
    compiler.py    cache -> LLM -> validate -> retry -> fallback parser -> never-match (+ background LLM retry)
    parser.py      deterministic English -> rule parser, the last fallback
    prompt.py      system prompt generated from features.py
    evaluator.py   all / any / not, every operator, missing-value and type rules
  llm/
    gemini.py      Gemini client, round-robin key pool with cooldown
    omniroute.py   OmniRoute fallback client
    groq.py        Groq client: keys x models, quota-aware
    router.py      Gemini, then Groq, then OmniRoute, under one deadline
scripts/replay.py  replay any night file in Night 0 format and diff every graded field
rule_cache.json    compiled rules by text (seeded with Night 0's official compilations)
```
