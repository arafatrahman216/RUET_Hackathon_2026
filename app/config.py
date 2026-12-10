"""Environment configuration. Copy .env.example to .env and fill it in."""
import os

from dotenv import load_dotenv

load_dotenv()


def _csv(name: str) -> list[str]:
    return [k.strip() for k in os.getenv(name, "").split(",") if k.strip()]


def _float(name: str, default: float) -> float:
    return float(os.getenv(name, default))


# --- Gemini (primary) ---------------------------------------------------------
GEMINI_API_KEYS: list[str] = _csv("GEMINI_API_KEYS")          # comma separated, round-robin
GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
GEMINI_BASE_URL: str = os.getenv(
    "GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta"
)
GEMINI_KEY_COOLDOWN_S: float = _float("GEMINI_KEY_COOLDOWN_S", 60)  # skip a failing key this long

# --- OmniRoute (fallback, OpenAI-compatible) ----------------------------------
OMNIROUTE_BASE_URL: str = os.getenv("OMNIROUTE_BASE_URL", "")    # e.g. http://localhost:20128/v1
OMNIROUTE_API_KEY: str = os.getenv("OMNIROUTE_API_KEY", "")
OMNIROUTE_MODEL: str = os.getenv("OMNIROUTE_MODEL", "")

# --- Time budget (grader timeout is 8 s per /decide, compile included) --------
LLM_ATTEMPT_TIMEOUT_S: float = _float("LLM_ATTEMPT_TIMEOUT_S", 3.0)   # one HTTP call
LLM_TOTAL_BUDGET_S: float = _float("LLM_TOTAL_BUDGET_S", 6.0)         # all keys + fallback
COMPILE_BUDGET_S: float = _float("COMPILE_BUDGET_S", 6.0)             # whole ruleset, retries included

# --- Rules ----------------------------------------------------------------------
RULE_CACHE_PATH: str = os.getenv("RULE_CACHE_PATH", "rule_cache.json")  # "" disables the disk cache
# How several matched rules combine into one decision. NOT defined in the documents:
#   severity = strictest matched decision wins (DECLINE > HOLD > APPROVE)
#   last     = the last matched rule (in evaluation order) wins
#   first    = the first matched rule wins
RULE_COMBINE: str = os.getenv("RULE_COMBINE", "severity")
