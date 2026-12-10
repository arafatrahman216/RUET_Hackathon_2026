# Night Watch: Real-Time Fraud Rule Engine

RUET CSE Fest 2K27 · BYTE CITY AI Hackathon · Mission 01 (Online Preliminary)

Night Watch is Byte City Bank's real-time rule engine. It receives every event of a simulated banking night through one HTTP API. For each event it:
- puts the night back in order, even when events arrive late, twice, out of order or not at all;
- keeps balances, holds and freezes correct under concurrent requests;
- turns the risk desk's fraud rules, written in plain English, into exact rules, and applies them.

The full problem, rule language and keyword table are in [Problem_md/Night_Watch_Complete_Guide.md](Problem_md/Night_Watch_Complete_Guide.md).

## Live service

| | |
|---|---|
| **Base URL** | **https://night-watch-sd00.onrender.com** |
| Health | `GET /health` → `HTTP 200` `{"status":"ok"}` (`HEAD /health` → 200 too) |
| Decisions | `POST /decide`: one event as JSON in, one decision as JSON out |
| Hosting | Render web service (Singapore). It is kept awake by an UptimeRobot monitor that calls `/health` every 5 minutes |

```bash
curl https://night-watch-sd00.onrender.com/health
# {"status":"ok"}
```

## Setup instructions

### 1. Requirements
- Python 3.12 or newer (tested on 3.13 locally and 3.14 on Render)
- An API key for at least one LLM provider: Google Gemini and/or Groq. Free tiers work.

### 2. Install and configure
```bash
git clone https://github.com/arafatrahman216/RUET_Hackathon_2026.git
cd RUET_Hackathon_2026
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                 # then put your keys in .env (it is git-ignored)
```

Main settings in `.env`. Everything else has a working default; see `.env.example`.

| Variable | Meaning |
|---|---|
| `GEMINI_API_KEYS` | Gemini keys, comma-separated (used in rotation) |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` |
| `GEMINI_THINKING` | `off` (much faster) |
| `GROQ_API_KEYS` | Groq keys, comma-separated (fallback provider) |
| `GROQ_MODELS` | `openai/gpt-oss-120b,openai/gpt-oss-20b,qwen/qwen3.8-27b` |
| `RULE_COMBINE` | `severity`: strictest matched decision wins (confirmed by the organizers) |
| `COMPILE_BUDGET_S` | 6: time allowed to compile a ruleset (the grader allows 8 s per request) |

### 3. Run
```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```
Use **one worker**. Each night's state is kept in memory.

### 4. Check it
```bash
curl http://localhost:8000/health
python scripts/replay.py Problem_md/examples/Night_Watch_Night_0.json --url http://localhost:8000
```
`replay.py` sends the official practice night (Night 0) in the grader's order and compares every graded field with the expected answer.

### 5. Tests (offline: no API calls)
```bash
python -m tests.run_tests          # 12 scenarios graded per scoring dimension + 7 compile-resilience tests
python tests/build_scenarios.py    # regenerate the edge-case nights in tests/edge_nights/
python tests/run_scenarios.py      # Night 0 + edge-case nights, one at a time and then all at once
python -m tests.test_parser        # fallback English parser: 82 rule texts + wiring
python -m tests.test_llm_chain     # LLM chain with mocked HTTP: order, fallbacks, rate limits
python -m tests.fuzz_contract      # 2853 malformed/valid requests: every reply must follow the API format
```
Against a deployed service: `python -m tests.run_tests --url https://…` and `python -m tests.fuzz_contract --url https://…`.

### 6. Deploy (Render)
1. Create a **Web Service** from this repository. `render.yaml` describes it.
2. Use these settings:
   - **Build:** `pip install -r requirements.txt`
   - **Start:** `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`
   - **Health check path:** `/health`
3. Add the `.env` variables as environment variables.
4. Add an **UptimeRobot** HTTP monitor on `https://<service>/health` every 5 minutes. The free instance sleeps after 15 minutes without traffic, so this keeps it awake.

## Tech stack

| Part | Technology |
|---|---|
| Language | Python 3 |
| Web framework / server | FastAPI + Uvicorn (asyncio; one lock per night) |
| HTTP client | httpx (async), used for the LLM APIs |
| Configuration | python-dotenv |
| State | in memory, per night. Compiled rules are cached in `rule_cache.json` |
| LLM providers | Google Gemini API; Groq API (OpenAI-compatible); optional OmniRoute (OpenAI-compatible) |
| Hosting / monitoring | Render (web service) / UptimeRobot (keep-alive and uptime) |
| Tests | custom async harnesses: night replays, scenario suites, mocked-HTTP LLM tests, contract fuzzing |

## AI models and coding assistants used

### Inside the service (at runtime)
The LLMs have **one job**: turning a rule's English text into the rule language's JSON (condition, outcome, stop). The fraud decisions themselves (ordering, features, rule evaluation, ledger) are made by deterministic code, never by an LLM.

| Order | Model / tool | Provider |
|---|---|---|
| 1 | `gemini-3.5-flash-lite` (thinking off) | Google Gemini API |
| 2 | `openai/gpt-oss-120b`, then `openai/gpt-oss-20b`, then `qwen/qwen3.8-27b` | Groq API |
| 3 | any OpenAI-compatible model (off by default) | OmniRoute |
| 4 | deterministic English parser, no AI (`app/rules/parser.py`) | – |

Every LLM answer is checked against the keyword table and retried once if it is invalid. A rule that misses the time budget is filled by the parser and recompiled in the background.

### During development
- **Claude Code** (Anthropic), with the models **Claude Sonnet 5.5** and **Claude Opus 5.5**, used to:
  - analyse the problem statement;
  - design the architecture;
  - write and review the code and tests;
  - benchmark the LLM models;
  - deploy to Render and set up UptimeRobot.

## How each scoring dimension is handled

| Dimension | Where |
|---|---|
| Facts & features (18) | `app/features.py`: one table defines every `f.*` feature (types, key, window, whether the current event counts) plus all built-in facts. Facts are captured **before** money moves |
| Rule engine (14) | `app/rules/`: the English is compiled by the LLM against a keyword list generated from the same table, checked, retried, and cached in `rule_cache.json`; the fallback parser is the last resort. A ruleset is always ACKed, never 422. `evaluator.py` applies the exact missing-value and type rules |
| Concurrency (12) | One lock per night (`asyncio.Condition`). A night's events run one at a time in seq order; different nights run in parallel |
| Out-of-order (12) | `main.py` `ordered()`: queues events by seq, waits at most `gap_timeout_ms` for a missing one, gives up the slot, and answers a late copy with `409 STALE_SEQ` |
| Consequences (12) / Ledger (10) | `app/pipeline.py`: pipeline steps 1–7, held money reserved, hold capacity per Dhaka hour, freeze, INTERNAL credit, FRAUD/LEGIT verdicts, confirmed-fraud payees |
| Idempotency (9) | Every answer is stored by seq. A duplicate gets the stored answer; a changed payload gets `409 PAYLOAD_MISMATCH` (`received_at` is ignored, as confirmed by the organizers) |
| Validation (7) | `app/validation.py`: field rules for every event type |
| Isolation (6) | `SessionStore`: nothing is shared between nights except the rule cache, which only maps text to rule |

### Several matched rules (confirmed by the organizers)
- **Decision:** the strictest matched decision wins, DECLINE > HOLD > APPROVE.
- **`reason_codes`:** only from matched rules whose decision is the winning one, in evaluation order. `NONE` is left out when there are other reasons, and duplicates are removed.
- **Duplicates:** same `session_id`, `seq` and payload; `received_at` may differ.

## LLM routing details

1. **Gemini (primary).**
   - Keys rotate.
   - `GEMINI_THINKING=off` sends `thinkingLevel: minimal`. On `gemini-3.6-flash`, thinking had taken a call from about 1 s to about 16 s.
2. **Groq (second).**
   - Used when every Gemini key fails.
   - Its models are tried in order. Free-tier limits are per model (about 8000 tokens/min), and one compile is about 3500 tokens.
   - The `x-ratelimit` headers are read after every answer, and a key/model pair that would hit 429 is skipped until its reset.
   - `GROQ_RESERVE_S` (2.4 s) of the budget is kept for Groq.
3. **OmniRoute (third, optional), then the fallback parser.**
4. **Key benching.**
   - **429:** the key waits as long as the server says (`retry-after` / `retryDelay`).
   - **401/403/404:** the key waits for the cooldown.
   - **Timeouts and 5xx:** the key is not benched.
5. **Time.** One 6 s budget covers everything. A `RULES_UPDATE` starts compiling the moment it arrives. Background retries back off from 1 s up to 30 s.

**Gemini model benchmark (10 Dec, thinking off, real rule texts):**

| Model | Result | Speed |
|---|---|---|
| **gemini-3.5-flash-lite** (chosen) | 16/18 correct, 0 wrong; the 2 errors were Google overload or timeouts | median 1.45 s |
| gemini-3.6-flash | 4/6 correct; 503s and timeouts | median 3.9 s |
| gemini-3.1-flash-lite | 0/6; every call was 503 (overloaded) | – |
| gemini-2.5-flash(-lite) | 404, "no longer available to new users" | – |

**Live checks on the deployed service:**
- Official Night 0: 7/7 deliveries match.
- Team suite: 9 scenarios, 703/703 checks, with rules compiled live.
- Contract fuzz: 2853 requests, 0 format violations.
- Latency: median 83 ms; the slowest request was 4.6 s (a live compile).

## Fallback parser (`app/rules/parser.py`)

The parser is used only when no LLM compiles a rule in time. It relies on the desk's fixed conventions: closed outcome words, digits, quoted values, explicit grouping words, and facts named by meaning. It returns nothing when it is not confident (an unparsed piece, an unused number, a dropped `not`, or the outcome not said exactly once).

| Measurement (first try on unseen texts) | Correct | Declined | Wrong |
|---|---|---|---|
| First unseen batch (30 texts) | 27 | 2 | 1 |
| Second unseen batch (15 texts + 3 that must be refused) | 17 | 0 | 0 |

## Project layout

```
app/
  main.py          /health, /decide, seq ordering, duplicates, gap timeout, early compile
  config.py        settings from the environment
  constants.py     event types, enums, the plain ACK
  validation.py    400 / 409 rules, one spec per event type
  session.py       per-night state: accounts, history, holds, stored answers
  pipeline.py      decision pipeline, combine(), ledger, verdicts
  features.py      feature table + built-in facts + event fields (also feeds the prompt)
  rules/
    compiler.py    cache -> LLM -> validate -> retry -> fallback parser -> never-match (+ background retry)
    parser.py      deterministic English -> rule parser
    prompt.py      system prompt generated from features.py
    evaluator.py   all / any / not, every operator, missing-value and type rules
  llm/
    gemini.py      Gemini client, rotating key pool, thinking off
    groq.py        Groq client: keys x models, rate-limit aware
    omniroute.py   optional OpenAI-compatible client
    router.py      Gemini, then Groq, then OmniRoute, under one deadline
scripts/
  replay.py              replay any night file (Night 0 format) and diff every graded field
  simulate_combine.py    risk analysis of the rule-combination question (before the organizers answered)
tests/                   scenario suites, edge-case nights, parser / LLM-chain / contract tests
Problem_md/              the problem converted to one guide, plus JSON examples
render.yaml              Render service definition
rule_cache.json          compiled rules by text (seeded with Night 0's official compilations)
```
