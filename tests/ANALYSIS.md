# Night Watch: Gap Analysis & Recommendations

The test run is in [TEST_RESULTS.md](TEST_RESULTS.md). The engine itself is in good shape: all 887 spec-derived checks pass. Five bugs were injected on purpose (one per area: window edges, missing-fact semantics, hold capacity, ordering, strict types), and each one was caught by at least one scenario. **Almost all of the remaining risk is in compiling rules with the LLM.**

## 1. Critical: rule compilation reliability

| Live run | Correct | Wrong translation | Failed (timeout/connect) |
|---|---:|---:|---:|
| 1 | 14/18 | 0 | 4 |
| 2 (thinking disabled) | 6/18 | 0 | 12 |
| 3 (local DNS stalls) | 0/18 | 0 | 18 |
| 4 | **15/18** | 0 | 3 |

When Gemini answers, the translation is right every time. The risk is that it **doesn't answer within 6 s**. A rule that fails becomes *never-match for the whole night*, which silently costs Rule engine, Facts and Consequences marks on every event it would have touched. Fixes, in order of payoff for the time they take:

1. ✅ **DONE: Recompile in the background and swap the rule in.** On a missed deadline, still ACK, but keep compiling with a longer budget (about 30 s, with retries). When it succeeds, replace the placeholder `CompiledRule` in that live ruleset. Today one slow call costs the whole night; with this it costs only the events in the next few seconds. (`compiler._compile_or_never`)
2. **Don't bench a key on timeouts or 5xx errors.** Those mean Google is slow, not that the key is bad. Bench only on 401/403/404/429. Right now a slow minute benches all 4 keys for 60 s. (`gemini.py`)
3. **Fix or remove Gemini key #0.** It returns **HTTP 404 on every call**: either the wrong project, or a key without access to `gemini-2.5-flash`.
4. **Send each request twice.** Send the prompt to 2 keys in parallel and keep the first valid answer. This cuts the tail latency, which is what causes the timeouts.
5. **Turn on a fallback provider.** OmniRoute is configured **off** (`OMNIROUTE_MODEL` is empty). A second model such as `gemini-2.0-flash` or Claude Haiku would cover Gemini outages.
6. ✅ **DONE (`HARD_CAP=true` in `.env`; the warm-up call is still open): Put a hard cap on compile time.** Wrap `compile_ruleset` in `asyncio.wait_for(…, COMPILE_BUDGET_S)`. One case took **8.95 s against a 6 s budget**, because DNS time escapes httpx's per-attempt timeout; that would be a grader timeout. Also make one warm-up call in `lifespan` so DNS and TLS are ready before the first night.
7. **Check the LLM's output against the text.** This is cheap to build. The outcome words are a fixed vocabulary ("decline it", "as mule activity", "freeze the account", "don't check any further rules"), so a regex can check `decision/reason/freeze/stop`. Also check that every number in the text appears in the compiled rule. On a mismatch, retry with the error.
8. **Optional (bigger job):** `parse_by_hand()` is still a stub. A deterministic parser for the common phrasings would remove the LLM from the critical path.

## 2. ✅ DONE. High: the service can't start after a corrupt cache file

`rule_cache.json` is loaded at import with no error handling, and rewritten in place with `open('w')`. If the process is killed mid-write during the 48 h window, the file is truncated, **the service fails to start and stays down until someone fixes it** (verified: `JSONDecodeError` on import). Fix: wrap `_load_cache` in try/except, and write atomically to a temp file followed by `os.replace`.

## 3. Open spec question: how several matched rules combine

Scenario E1 seq 3 depends on this (5 checks marked "assumption"). The service uses `severity`. One hint the other way: §10.2 step 6 says "final decision is DECLINE **and** any matched DECLINE rule has freeze". Under `severity` the first half is redundant, which suggests the final decision *can* differ from a matched DECLINE (as under `first` or `last`). This is not conclusive. Ask the organizers if you can; otherwise keep `severity`.

## 4. Before 10 PM

- Deploy on an always-on host with **one worker**, then run `python -m tests.run_tests --url https://<host>`. This exercises the real LLM compiler end to end on the 8 non-offline scenarios.
- Keep the service up until **12 Dec 10 PM**. In-memory state means a restart loses any night in progress.
- `.env` is not tracked by git ✓. The secrets stay local.

## 5. Low priority (works, could be better)

- `features.py` parses `ts` for every history event on every feature: O(features × history). That's fine at night sizes; pre-parse once in `record()` if needed.
- Sessions are never removed from memory. That's fine for 48 h of small nights, and it keeps duplicates answerable.

## Verified correct (leave alone)

Seq ordering with the gap give-up (including several missing slots), STALE_SEQ, duplicates (including after RULES_UPDATE and with a different `received_at`), PAYLOAD_MISMATCH, 400s not using up a seq, a RULES_UPDATE that arrives early being applied in seq order, no overdraft under a 30-request burst, isolation between nights, hold capacity per Dhaka hour, FRAUD/LEGIT verdict effects (including on INTERNAL transfers), a FRAUD verdict confirming the payee of a *declined* transfer, freeze, money-in to a frozen account, every missing-fact and strict-type rule, NFC handling in `contains_any`, inclusive window edges, current-event-included vs not, card-keyed features missing on a TRANSFER, the latest-value features (null memo, no fallback to an older one), and `facts` excluding disabled rules and `event.*`.
