"""Gemini client with a round-robin key pool.

Keys come from GEMINI_API_KEYS (comma separated). Each call starts at the next
key in the rotation; if a key fails the call moves on to the next key. Benching
(see bench_seconds): a 429 benches the key for the server's retry-after; a bad key
or model (401/403/404) for GEMINI_KEY_COOLDOWN_S; a timeout or 5xx is treated as
transient and does not bench the key. Only when every key has failed does the call
raise, so the router can fall back to Groq / OmniRoute.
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

    async def rotation(self, include_benched: bool = True) -> list[tuple[int, str]]:
        """Keys from the next round-robin position, healthy first; benched ones last (or left out)."""
        async with self._lock:
            start = self._next
            self._next = (self._next + 1) % max(1, len(self._keys))
        order = [(start + i) % len(self._keys) for i in range(len(self._keys))]
        now = time.monotonic()
        healthy = [i for i in order if self._benched_until.get(i, 0) <= now]
        benched = [i for i in order if i not in healthy]
        return [(i, self._keys[i]) for i in healthy + (benched if include_benched else [])]

    def bench(self, idx: int, seconds: float | None = None) -> None:
        self._benched_until[idx] = time.monotonic() + (self._cooldown_s if seconds is None else seconds)

    def clear(self, idx: int) -> None:
        self._benched_until.pop(idx, None)


def bench_seconds(exc: Exception, cooldown: float) -> float | None:
    """How long to bench a key after this failure, or None to keep using it (transient)."""
    resp = getattr(exc, "response", None)
    if resp is None:                     # timeout / connection error: the provider was slow, not the key
        return None
    if resp.status_code == 429:          # rate limited: wait as long as the server asks
        try:
            return max(1.0, float(resp.headers.get("retry-after", "")))
        except ValueError:
            pass
        try:                             # Gemini puts it in the body: details[].retryDelay = "14s"
            for d in resp.json().get("error", {}).get("details", []):
                if "retryDelay" in d:
                    return max(1.0, float(str(d["retryDelay"]).rstrip("s")))
        except Exception:  # noqa: BLE001
            pass
        return cooldown
    if resp.status_code in (401, 403, 404):
        return cooldown                  # bad key, or no access to this model
    return None                          # 5xx and other errors: transient


class GeminiClient:
    def __init__(self, http: httpx.AsyncClient):
        self.http = http
        self.pool = GeminiKeyPool(config.GEMINI_API_KEYS, config.GEMINI_KEY_COOLDOWN_S)

    @property
    def enabled(self) -> bool:
        return len(self.pool) > 0

    thinking_rejected = False          # set once if the model refuses thinkingConfig

    @staticmethod
    def thinking_config() -> dict | None:
        """GEMINI_THINKING: off (default) | low | medium | high | default (send nothing).
        Measured on gemini-3.6-flash: thinking on 15.9 s, off 0.95 s for the same tiny prompt."""
        level = config.GEMINI_THINKING
        if level == "default" or GeminiClient.thinking_rejected:
            return None
        if config.GEMINI_MODEL.startswith("gemini-2"):          # 2.x: token budget (0 = off)
            return {"thinkingBudget": {"off": 0, "minimal": 0, "low": 1024, "medium": 8192, "high": -1}.get(level, 0)}
        return {"thinkingLevel": "minimal" if level in ("off", "minimal") else level}   # 3.x and later

    def _body(self, system: str, user: str) -> dict:
        gen = {"temperature": 0, "responseMimeType": "application/json"}
        tc = self.thinking_config()
        if tc:
            gen["thinkingConfig"] = tc
        return {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": gen,
        }

    async def generate_json(self, system: str, user: str, deadline: float) -> str:
        """Return the model's raw text (asked to be JSON). Raises AllKeysFailed."""
        url = f"{config.GEMINI_BASE_URL}/models/{config.GEMINI_MODEL}:generateContent"
        body = self._body(system, user)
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
                if (r.status_code == 400 and "thinkingConfig" in body["generationConfig"]
                        and "think" in r.text.lower()):
                    # This model does not accept the thinking setting: drop it for good, retry this key.
                    log.warning("gemini model rejected thinkingConfig; sending requests without it")
                    GeminiClient.thinking_rejected = True
                    body = self._body(system, user)
                    r = await self.http.post(url, json=body, headers={"x-goog-api-key": key},
                                             timeout=max(0.2, min(config.LLM_ATTEMPT_TIMEOUT_S,
                                                                  deadline - time.monotonic())))
                if r.status_code != 200:
                    raise httpx.HTTPStatusError(f"HTTP {r.status_code}", request=r.request, response=r)
                parts = r.json()["candidates"][0]["content"]["parts"]
                text = "".join(p.get("text", "") for p in parts if not p.get("thought"))   # skip thought parts
                if not text:
                    raise ValueError("empty content")
                self.pool.clear(idx)
                return text
            except Exception as e:  # noqa: BLE001 — any failure means: try the next key
                secs = bench_seconds(e, config.GEMINI_KEY_COOLDOWN_S)
                if secs is not None:
                    self.pool.bench(idx, secs)
                errors.append(f"key#{idx}: {type(e).__name__}: {e}")
                log.warning("gemini key #%d failed: %s", idx, e)
        raise AllKeysFailed("; ".join(errors) or "no gemini keys configured")
