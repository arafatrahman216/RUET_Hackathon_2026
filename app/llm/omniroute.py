"""OmniRoute fallback client. OmniRoute exposes an OpenAI-compatible
/chat/completions endpoint; set OMNIROUTE_BASE_URL to its /v1 root."""
import time

import httpx

from app import config


class OmniRouteFailed(Exception):
    pass


class OmniRouteClient:
    def __init__(self, http: httpx.AsyncClient):
        self.http = http

    @property
    def enabled(self) -> bool:
        return bool(config.OMNIROUTE_BASE_URL and config.OMNIROUTE_MODEL)

    async def generate_json(self, system: str, user: str, deadline: float) -> str:
        remaining = deadline - time.monotonic()
        if remaining <= 0.2:
            raise OmniRouteFailed("no time left in budget")
        headers = {}
        if config.OMNIROUTE_API_KEY:
            headers["Authorization"] = f"Bearer {config.OMNIROUTE_API_KEY}"
        body = {
            "model": config.OMNIROUTE_MODEL,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        try:
            r = await self.http.post(
                f"{config.OMNIROUTE_BASE_URL.rstrip('/')}/chat/completions",
                json=body,
                headers=headers,
                timeout=min(config.LLM_ATTEMPT_TIMEOUT_S, remaining),
            )
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]
        except Exception as e:  # noqa: BLE001
            raise OmniRouteFailed(f"{type(e).__name__}: {e}") from e
