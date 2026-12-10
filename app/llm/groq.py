"""Groq client: second provider, tried after every Gemini key has failed.

Groq exposes an OpenAI-compatible /chat/completions endpoint. Keys come from GROQ_API_KEYS
(comma separated) and rotate round-robin. Groq's free-tier limits are PER MODEL (about 8000
tokens/min, and one compile is about 3500 tokens), so GROQ_MODELS lists several models in order of
preference: when a model is rate-limited (429) or fails, the next model is tried with the same keys.
Rate limits are tracked per (key, model): after every answer the x-ratelimit headers say how many
tokens are left; if fewer than GROQ_MIN_TOKENS_LEFT remain, that pair is skipped until the reset,
so no request is wasted on a certain 429. A 429 benches the pair for the server's retry-after.
Raises GroqFailed when every model and key failed or the time ran out.
"""
import logging
import re
import time

import httpx

from app import config
from app.llm.gemini import GeminiKeyPool, bench_seconds

log = logging.getLogger("llm.groq")


class GroqFailed(Exception):
    pass


def _duration(v: str | None) -> float | None:
    """Groq reset durations: '7.66s', '1m26.4s', '2h3m', '120ms'."""
    if not v:
        return None
    total, found = 0.0, False
    for num, unit in re.findall(r"([\d.]+)(ms|h|m|s)", v):
        found = True
        total += float(num) * {"ms": 0.001, "s": 1, "m": 60, "h": 3600}[unit]
    return total if found else None


class GroqClient:
    def __init__(self, http: httpx.AsyncClient):
        self.http = http
        self.pools = {m: GeminiKeyPool(config.GROQ_API_KEYS, config.GROQ_KEY_COOLDOWN_S) for m in config.GROQ_MODELS}

    @property
    def enabled(self) -> bool:
        return bool(config.GROQ_API_KEYS) and bool(config.GROQ_MODELS)

    @staticmethod
    def _body(model: str, system: str, user: str) -> dict:
        body = {
            "model": model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        if model.startswith("openai/gpt-oss") and config.GROQ_REASONING_EFFORT:
            body["reasoning_effort"] = config.GROQ_REASONING_EFFORT      # low = faster
        if model.startswith("qwen/"):
            body["reasoning_format"] = "hidden"                         # keep <think> out of the JSON
        return body

    async def generate_json(self, system: str, user: str, deadline: float) -> str:
        url = f"{config.GROQ_BASE_URL.rstrip('/')}/chat/completions"
        errors = []
        for model, pool in self.pools.items():
            body = self._body(model, system, user)
            for idx, key in await pool.rotation(include_benched=False):   # skip rate-limited pairs
                remaining = deadline - time.monotonic()
                if remaining <= 0.2:
                    raise GroqFailed("; ".join(errors) or "no time left for groq")
                try:
                    r = await self.http.post(url, json=body, headers={"Authorization": f"Bearer {key}"},
                                             timeout=min(config.GROQ_ATTEMPT_TIMEOUT_S, remaining))
                    if r.status_code != 200:
                        raise httpx.HTTPStatusError(f"HTTP {r.status_code}", request=r.request, response=r)
                    text = r.json()["choices"][0]["message"]["content"]
                    if not text:
                        raise ValueError("empty content")
                    pool.clear(idx)
                    self._note_quota(pool, idx, model, r.headers)
                    log.info("groq %s answered (key #%d)", model, idx)
                    return text
                except Exception as e:  # noqa: BLE001 — any failure: next key, then next model
                    secs = bench_seconds(e, config.GROQ_KEY_COOLDOWN_S)
                    if secs is not None:
                        pool.bench(idx, secs)
                    errors.append(f"{model} key#{idx}: {type(e).__name__}: {e}")
                    log.warning("groq %s key #%d failed: %s", model, idx, e)
        raise GroqFailed("; ".join(errors) or "every groq key/model is rate-limited right now")

    @staticmethod
    def _note_quota(pool: GeminiKeyPool, idx: int, model: str, headers) -> None:
        """Skip this (key, model) until its token window resets if another compile would not fit."""
        try:
            left = int(headers.get("x-ratelimit-remaining-tokens", ""))
        except ValueError:
            return
        if left < config.GROQ_MIN_TOKENS_LEFT:
            wait = _duration(headers.get("x-ratelimit-reset-tokens")) or config.GROQ_KEY_COOLDOWN_S
            pool.bench(idx, wait)
            log.info("groq %s key #%d: %d tokens left, skipped for %.1fs", model, idx, left, wait)
