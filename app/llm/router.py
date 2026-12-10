"""One entry point for every LLM call: Gemini keys first, then Groq keys, then OmniRoute.

All three share one deadline. When Groq is configured, Gemini may only use the budget up to
GROQ_RESERVE_S before the deadline, so a slow Gemini can never starve the Groq fallback.
"""
import logging
import time

import httpx

from app import config
from app.llm.gemini import AllKeysFailed, GeminiClient
from app.llm.groq import GroqClient, GroqFailed
from app.llm.omniroute import OmniRouteClient, OmniRouteFailed

log = logging.getLogger("llm.router")


class LLMUnavailable(Exception):
    pass


class LLMRouter:
    def __init__(self) -> None:
        self.http = httpx.AsyncClient()
        self.gemini = GeminiClient(self.http)
        self.groq = GroqClient(self.http)
        self.omniroute = OmniRouteClient(self.http)

    async def generate_json(self, system: str, user: str, deadline: float | None = None) -> str:
        """deadline: time.monotonic() value shared by every attempt (keys + fallbacks)."""
        own = time.monotonic() + config.LLM_TOTAL_BUDGET_S
        deadline = min(own, deadline) if deadline else own
        errors = []
        if self.gemini.enabled:
            gemini_deadline = deadline - config.GROQ_RESERVE_S if self.groq.enabled else deadline
            try:
                return await self.gemini.generate_json(system, user, gemini_deadline)
            except AllKeysFailed as e:
                errors.append(f"gemini: {e}")
                log.warning("all gemini keys failed, falling back to groq/omniroute")
        if self.groq.enabled:
            try:
                return await self.groq.generate_json(system, user, deadline)
            except GroqFailed as e:
                errors.append(f"groq: {e}")
                log.warning("all groq keys failed, falling back to omniroute")
        if self.omniroute.enabled:
            try:
                return await self.omniroute.generate_json(system, user, deadline)
            except OmniRouteFailed as e:
                errors.append(f"omniroute: {e}")
        raise LLMUnavailable(" | ".join(errors) or "no LLM provider configured")

    async def aclose(self) -> None:
        await self.http.aclose()
