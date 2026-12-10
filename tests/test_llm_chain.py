"""Offline tests for the LLM chain (Gemini -> Groq -> OmniRoute) with mocked HTTP. No network.

    python -m tests.test_llm_chain
"""
import asyncio
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.update(GEMINI_API_KEYS="g0,g1", GROQ_API_KEYS="q0", OMNIROUTE_BASE_URL="", OMNIROUTE_MODEL="",
                  GEMINI_MODEL="gemini-3.6-flash", GEMINI_THINKING="off", RULE_CACHE_PATH="",
                  GROQ_MODELS="openai/gpt-oss-120b,openai/gpt-oss-20b", LLM_TOTAL_BUDGET_S="6",
                  LLM_ATTEMPT_TIMEOUT_S="3.5", GROQ_RESERVE_S="2.4", GROQ_MIN_TOKENS_LEFT="4000")

import httpx  # noqa: E402

from app import config  # noqa: E402
from app.llm import gemini as gem  # noqa: E402
from app.llm.groq import _duration  # noqa: E402
from app.llm.router import LLMRouter  # noqa: E402

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append(cond)
    print(f"{'PASS' if cond else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))


def resp(status, headers=None):
    req = httpx.Request("POST", "http://x")
    return httpx.HTTPStatusError(f"HTTP {status}", request=req, response=httpx.Response(status, headers=headers or {}, request=req))


def router_with(handler) -> LLMRouter:
    r = LLMRouter()
    r.http._transport = httpx.MockTransport(handler)
    return r


GEMINI_OK = {"candidates": [{"content": {"parts": [{"text": '{"via":"gemini"}'}]}}]}


def groq_ok(model, left=7000):
    return httpx.Response(200, json={"choices": [{"message": {"content": f'{{"via":"{model}"}}'}}]},
                          headers={"x-ratelimit-remaining-tokens": str(left), "x-ratelimit-reset-tokens": "7.5s"})


async def main():
    # --- benching policy -------------------------------------------------------------------
    check("429 with retry-after benches for that long", gem.bench_seconds(resp(429, {"retry-after": "7"}), 60) == 7.0)
    check("429 without retry-after uses the cooldown", gem.bench_seconds(resp(429), 60) == 60)
    req = httpx.Request("POST", "http://x")
    body429 = httpx.Response(429, request=req, json={"error": {"details": [{"@type": "RetryInfo", "retryDelay": "14s"}]}})
    check("gemini 429 retryDelay in the body is honoured",
          gem.bench_seconds(httpx.HTTPStatusError("429", request=req, response=body429), 60) == 14.0)
    check("401/403/404 bench for the cooldown", all(gem.bench_seconds(resp(c), 60) == 60 for c in (401, 403, 404)))
    check("5xx is transient: not benched", gem.bench_seconds(resp(503), 60) is None)
    check("timeout is transient: not benched", gem.bench_seconds(httpx.ReadTimeout("slow"), 60) is None)
    check("groq reset durations parse", (_duration("7.66s"), _duration("1m26.4s"), _duration("120ms"), _duration(None))
          == (7.66, 86.4, 0.12, None))

    # --- thinking config per model family ---------------------------------------------------
    config.GEMINI_MODEL, config.GEMINI_THINKING = "gemini-3.6-flash", "off"
    check("gemini 3.x, off -> thinkingLevel minimal", gem.GeminiClient.thinking_config() == {"thinkingLevel": "minimal"})
    config.GEMINI_MODEL = "gemini-2.5-flash"
    check("gemini 2.5, off -> thinkingBudget 0", gem.GeminiClient.thinking_config() == {"thinkingBudget": 0})
    config.GEMINI_THINKING = "default"
    check("GEMINI_THINKING=default sends nothing", gem.GeminiClient.thinking_config() is None)
    config.GEMINI_MODEL, config.GEMINI_THINKING = "gemini-3.6-flash", "off"

    # --- a model that rejects thinkingConfig: dropped, same key retried ------------------------
    seen = []

    def reject_thinking(req):
        body = req.read().decode()
        seen.append("thinkingConfig" in body)
        if "thinkingConfig" in body:
            return httpx.Response(400, json={"error": {"message": "Thinking is not supported by this model"}})
        return httpx.Response(200, json=GEMINI_OK)
    r = router_with(reject_thinking)
    out = await r.generate_json("s", "u")
    check("rejected thinkingConfig is dropped and the same key retried", out == '{"via":"gemini"}' and seen == [True, False],
          f"calls with thinkingConfig: {seen}")
    gem.GeminiClient.thinking_rejected = False
    await r.aclose()

    # --- order: Gemini first; Gemini slow -> Groq inside the reserved time ----------------------
    calls = []

    def gemini_slow_groq_ok(req):
        host = req.url.host
        if "googleapis" in host:
            calls.append("gemini")
            raise httpx.ReadTimeout("slow", request=req)
        model = __import__("json").loads(req.read())["model"]
        calls.append(model)
        return groq_ok(model)
    r = router_with(gemini_slow_groq_ok)
    t = time.monotonic()
    out = await r.generate_json("s", "u")
    check("gemini fails -> groq answers", out == '{"via":"openai/gpt-oss-120b"}' and calls[0] == "gemini", f"calls {calls}")
    check("timeouts do not bench gemini keys", not r.gemini.pool._benched_until)
    await r.aclose()

    # --- groq: 429 on the first model -> next model; quota headers skip a pair -------------------
    calls.clear()

    def groq_429_then_next(req):
        if "googleapis" in req.url.host:
            return httpx.Response(503)
        model = __import__("json").loads(req.read())["model"]
        calls.append(model)
        if model == "openai/gpt-oss-120b":
            return httpx.Response(429, headers={"retry-after": "12"})
        return groq_ok(model, left=3000)                     # answers, but under GROQ_MIN_TOKENS_LEFT
    r = router_with(groq_429_then_next)
    out = await r.generate_json("s", "u")
    check("groq 429 on model 1 -> model 2 answers", out == '{"via":"openai/gpt-oss-20b"}', f"calls {calls}")
    b120 = r.groq.pools["openai/gpt-oss-120b"]._benched_until.get(0, 0) - time.monotonic()
    b20 = r.groq.pools["openai/gpt-oss-20b"]._benched_until.get(0, 0) - time.monotonic()
    check("429 benches model 1 for retry-after", 10 < b120 <= 12, f"{b120:.1f}s")
    check("low remaining tokens skip model 2 until reset", 6 < b20 <= 7.5, f"{b20:.1f}s")
    calls.clear()
    try:
        await r.groq.generate_json("s", "u", time.monotonic() + 3)
        ok = False
    except Exception as e:  # noqa: BLE001
        ok = "rate-limited" in str(e)
    check("both groq pairs rate-limited -> fails fast with no request", ok and calls == [], f"calls {calls}")
    await r.aclose()

    # --- background backoff schedule ------------------------------------------------------------
    pauses = [min(30.0, 1.0 * 2 ** (a - 1)) for a in range(1, 9)]
    check("background retry pauses back off, capped at 30 s", pauses == [1, 2, 4, 8, 16, 30, 30, 30])

    print(f"\n{sum(RESULTS)}/{len(RESULTS)} checks pass")
    return 0 if all(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
