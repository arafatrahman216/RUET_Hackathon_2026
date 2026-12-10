"""Gemini client with a round-robin key pool.

Keys come from GEMINI_API_KEYS (comma separated). Each call starts at the next
key in the rotation; if a key fails (auth error, quota/429, 5xx, timeout) the
call moves on to the next key, and the failing key is benched for
GEMINI_KEY_COOLDOWN_S seconds. Only when every key has failed does the call
raise, so the router can fall back to OmniRoute.
"""
import asyncio
import logging
import time

import httpx

from app import config

log = logging.getLogger("llm.gemini")


class AllKeysFailed(Exception):
    pass


class GeminiKeyPool:
    def __init__(self, keys: list[str], cooldown_s: float):
        self._keys = keys
        self._cooldown_s = cooldown_s
        self._next = 0
        self._benched_until: dict[int, float] = {}
        self._lock = asyncio.Lock()

    def __len__(self) -> int:
        return len(self._keys)

    async def rotation(self) -> list[tuple[int, str]]:
        """All keys, starting at the next round-robin position; healthy keys first."""
        async with self._lock:
            start = self._next
            self._next = (self._next + 1) % max(1, len(self._keys))
        order = [(start + i) % len(self._keys) for i in range(len(self._keys))]
        now = time.monotonic()
        healthy = [i for i in order if self._benched_until.get(i, 0) <= now]
        benched = [i for i in order if i not in healthy]
        return [(i, self._keys[i]) for i in healthy + benched]

    def bench(self, idx: int) -> None:
        self._benched_until[idx] = time.monotonic() + self._cooldown_s

    def clear(self, idx: int) -> None:
        self._benched_until.pop(idx, None)


class GeminiClient:
    def __init__(self, http: httpx.AsyncClient):
        self.http = http
        self.pool = GeminiKeyPool(config.GEMINI_API_KEYS, config.GEMINI_KEY_COOLDOWN_S)

    @property
    def enabled(self) -> bool:
        return len(self.pool) > 0

    async def generate_json(self, system: str, user: str, deadline: float) -> str:
        """Return the model's raw text (asked to be JSON). Raises AllKeysFailed."""
        url = f"{config.GEMINI_BASE_URL}/models/{config.GEMINI_MODEL}:generateContent"
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
        }
        errors = []
        for idx, key in await self.pool.rotation():
            remaining = deadline - time.monotonic()
            if remaining <= 0.2:
                break
            try:
                r = await self.http.post(
                    url,
                    json=body,
                    headers={"x-goog-api-key": key},
                    timeout=min(config.LLM_ATTEMPT_TIMEOUT_S, remaining),
                )
                if r.status_code != 200:
                    raise httpx.HTTPStatusError(f"HTTP {r.status_code}", request=r.request, response=r)
                text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                self.pool.clear(idx)
                return text
            except Exception as e:  # noqa: BLE001 — any failure means: try the next key
                self.pool.bench(idx)
                errors.append(f"key#{idx}: {type(e).__name__}: {e}")
                log.warning("gemini key #%d failed: %s", idx, e)
        raise AllKeysFailed("; ".join(errors) or "no gemini keys configured")
