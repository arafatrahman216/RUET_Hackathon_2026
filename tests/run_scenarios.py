"""Run every scenario night (and the official Night 0) against the app in-process, no LLM needed.

    python tests/build_scenarios.py      # (re)generate tests/edge_nights/*.json
    python tests/run_scenarios.py        # exit code 0 = every delivery matches

Each night's compiled rules are put in the compiler's in-memory cache, so no LLM is called and
rule_cache.json is neither read nor written. Expected answers assume RULE_COMBINE=severity.
"""
import asyncio
import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.update(GEMINI_API_KEYS="", GROQ_API_KEYS="", OMNIROUTE_BASE_URL="", OMNIROUTE_MODEL="",
                  RULE_CACHE_PATH="", RULE_COMBINE="severity")
sys.path[:0] = [ROOT, os.path.join(ROOT, "scripts")]

import httpx  # noqa: E402

from app import main  # noqa: E402
from app.llm.router import LLMRouter  # noqa: E402
from app.rules import compiler  # noqa: E402
from app.session import SessionStore  # noqa: E402
from replay import replay  # noqa: E402


def rule_texts(night: dict) -> set[str]:
    texts = set()
    for d in night["deliveries"]:
        ev = d.get("event") or {}
        rs = (ev.get("config") or {}).get("rules") if ev.get("type") == "SESSION_START" else ev.get("rules")
        if isinstance(rs, dict):
            texts |= {r["text"] for r in rs.get("rules", [])}
    return texts


def load_nights() -> list[tuple[str, dict]]:
    nights = []
    night0 = json.load(open(os.path.join(ROOT, "Problem_md/examples/Night_Watch_Night_0.json"), encoding="utf-8"))
    night0["compiled"] = json.load(open(os.path.join(ROOT, "rule_cache.json"), encoding="utf-8"))
    nights.append(("Night 0 (official)", night0))
    for path in sorted(glob.glob(os.path.join(ROOT, "tests/edge_nights/*.json"))):
        nights.append((os.path.basename(path), json.load(open(path, encoding="utf-8"))))
    return nights


async def run() -> int:
    main.llm = LLMRouter()                       # no provider configured: any uncached text would fail
    nights = load_nights()
    total = 0
    for name, night in nights:
        missing = rule_texts(night) - set(night.get("compiled", {}))
        if missing:
            print(f"{name}: rule texts without a compiled form: {sorted(missing)}")
            return 1
        compiler._cache.update(night["compiled"])  # texts are unique per night

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),
                                 base_url="http://test", timeout=20) as client:
        print("PASS 1: one night at a time")
        for name, night in nights:
            print(f"\n{name}: {night.get('description', '')}")
            total += await replay(night, client, verbose=False)

        print("\nPASS 2: every night at the same time, fresh state (concurrency + isolation)")
        main.store = SessionStore()
        results = await asyncio.gather(*(replay(night, client, verbose=False) for _, night in nights))
        total += sum(results)
    print(f"\n{'ALL SCENARIOS PASS' if total == 0 else f'{total} MISMATCHES'}")
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))
