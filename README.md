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
| Rule engine (14) | `app/rules/`: the English is compiled by the LLM against a keyword list generated from the same table, checked against the known keywords, retried once with the errors fed back, and cached in `rule_cache.json`. A rule that still fails never matches, so the ruleset is ACKed instead of returning 422. `evaluator.py` applies the exact missing-value and type rules |
| Concurrency (12) | One lock per night (`asyncio.Condition`). Events of a night run one at a time in seq order; different nights run in parallel |
| Out-of-order (12) | `main.py` `ordered()`: queues events by seq, waits at most `gap_timeout_ms` for a missing one, gives up the slot, and answers a late copy with `409 STALE_SEQ` |
| Consequences (12) / Ledger (10) | `app/pipeline.py`: pipeline steps 1–7, holds reserved, hold capacity per Dhaka hour, freeze, INTERNAL credit, FRAUD/LEGIT verdicts, confirmed-fraud payees |
| Idempotency (9) | Every answer is stored by seq. A duplicate gets the stored answer; a changed payload gets `409 PAYLOAD_MISMATCH` (exact JSON compare, `received_at` ignored) |
| Validation (7) | `app/validation.py`: field rules for every event type |
| Isolation (6) | `SessionStore`: nothing is shared between nights except the rule cache, which only maps text to rule |

## LLM routing (compiles English rules)

1. **Gemini (primary).** `GEMINI_API_KEYS` is a comma-separated list. Each call starts at the next key in the rotation. A key that fails (auth error, 429, 5xx, timeout) is benched for `GEMINI_KEY_COOLDOWN_S`, and the call moves on to the next key.
2. **OmniRoute (fallback).** Used only when every Gemini key fails. It calls the OpenAI-compatible `OMNIROUTE_BASE_URL/chat/completions`.
3. **Time limit.** One budget (`COMPILE_BUDGET_S`) covers every key, the fallback and the retry. A `RULES_UPDATE` starts compiling the moment it arrives, even before its turn in the sequence.

## Open decision

How several matched rules combine into one decision is **not defined** in the documents. It is set by `RULE_COMBINE` in `.env`: `severity` (default, DECLINE > HOLD > APPROVE), `last` or `first`. The code is in `combine()` in `app/pipeline.py`.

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
    compiler.py    cache -> (optional hand parser) -> LLM -> validate -> retry -> never-match
    prompt.py      system prompt generated from features.py
    evaluator.py   all / any / not, every operator, missing-value and type rules
  llm/
    gemini.py      Gemini client, round-robin key pool with cooldown
    omniroute.py   OmniRoute fallback client
    router.py      Gemini first, then OmniRoute, under one deadline
scripts/replay.py  replay any night file in Night 0 format and diff every graded field
rule_cache.json    compiled rules by text (seeded with Night 0's official compilations)
```
