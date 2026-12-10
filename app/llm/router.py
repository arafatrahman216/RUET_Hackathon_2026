"""One entry point for every LLM call: Gemini key pool first, OmniRoute second."""
import logging
import time

import httpx

from app import config
from app.llm.gemini import AllKeysFailed, GeminiClient
from app.llm.omniroute import OmniRouteClient, OmniRouteFailed

log = logging.getLogger("llm.router")


class LLMUnavailable(Exception):
    pass


class LLMRouter:
    def __init__(self) -> None:
        self.http = httpx.AsyncClient()
        self.gemini = GeminiClient(self.http)
        self.omniroute = OmniRouteClient(self.http)

    async def generate_json(self, system: str, user: str, deadline: float | None = None) -> str:
        """deadline: time.monotonic() value shared by every attempt (keys + fallback)."""
        own = time.monotonic() + config.LLM_TOTAL_BUDGET_S
        deadline = min(own, deadline) if deadline else own
        errors = []
        if self.gemini.enabled:
            try:
                return await self.gemini.generate_json(system, user, deadline)
            except AllKeysFailed as e:
                errors.append(f"gemini: {e}")
                log.warning("all gemini keys failed, falling back to omniroute")
        if self.omniroute.enabled:
            try:
                return await self.omniroute.generate_json(system, user, deadline)
            except OmniRouteFailed as e:
                errors.append(f"omniroute: {e}")
        raise LLMUnavailable(" | ".join(errors) or "no LLM provider configured")

    async def aclose(self) -> None:
        await self.http.aclose()
