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
# Light model: 16/18 correct, median 1.45 s per compile (gemini-3.6-flash: median 3.9 s, frequent 503s).
# gemini-2.5-flash(-lite) is "no longer available to new users" (404).
GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
GEMINI_BASE_URL: str = os.getenv(
    "GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta"
)
GEMINI_KEY_COOLDOWN_S: float = _float("GEMINI_KEY_COOLDOWN_S", 60)  # skip a failing key this long
# off (default) | low | medium | high | default. Thinking made gemini-3.6-flash take ~16 s instead of ~1 s.
GEMINI_THINKING: str = os.getenv("GEMINI_THINKING", "off").strip().lower()

# --- Groq (second provider, after Gemini; OpenAI-compatible) -----------------------
GROQ_API_KEYS: list[str] = _csv("GROQ_API_KEYS")              # comma separated, round-robin
# Tried in this order; free-tier rate limits are per model, so a 429 moves on to the next model
GROQ_MODELS: list[str] = _csv("GROQ_MODELS") or ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"]
GROQ_BASE_URL: str = os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1")
GROQ_KEY_COOLDOWN_S: float = _float("GROQ_KEY_COOLDOWN_S", 30)
GROQ_ATTEMPT_TIMEOUT_S: float = _float("GROQ_ATTEMPT_TIMEOUT_S", 3.0)
GROQ_REASONING_EFFORT: str = os.getenv("GROQ_REASONING_EFFORT", "low")  # gpt-oss models only
# Seconds of the shared LLM budget kept back for Groq, so a slow Gemini cannot use all of it
GROQ_RESERVE_S: float = _float("GROQ_RESERVE_S", 2.4)
# Skip a (key, model) until its token window resets when fewer tokens than this are left (one compile ~3500)
GROQ_MIN_TOKENS_LEFT: int = int(os.getenv("GROQ_MIN_TOKENS_LEFT", "4000"))

# --- OmniRoute (fallback, OpenAI-compatible) ----------------------------------
OMNIROUTE_BASE_URL: str = os.getenv("OMNIROUTE_BASE_URL", "")    # e.g. http://localhost:20128/v1
OMNIROUTE_API_KEY: str = os.getenv("OMNIROUTE_API_KEY", "")
OMNIROUTE_MODEL: str = os.getenv("OMNIROUTE_MODEL", "")

# --- Time budget (grader timeout is 8 s per /decide, compile included) --------
LLM_ATTEMPT_TIMEOUT_S: float = _float("LLM_ATTEMPT_TIMEOUT_S", 3.5)   # one HTTP call (Gemini, thinking off: 2.5-3.1 s)
LLM_TOTAL_BUDGET_S: float = _float("LLM_TOTAL_BUDGET_S", 6.0)         # all keys + fallback
COMPILE_BUDGET_S: float = _float("COMPILE_BUDGET_S", 6.0)             # whole ruleset, retries included
# HARD_CAP=true: the ruleset is answered when COMPILE_BUDGET_S runs out, whatever the LLM calls are
# doing (DNS stalls etc. can otherwise push past the grader's 8 s). Unfinished rules keep compiling
# in the background. HARD_CAP=false: wait for every compile to finish or fail on its own.
HARD_CAP: bool = os.getenv("HARD_CAP", "true").strip().lower() in ("1", "true", "yes", "on")
# A rule that misses the budget is a never-match placeholder until a background compile succeeds,
# then it is swapped into the live ruleset. Background retries stop after this many seconds.
BACKGROUND_COMPILE_S: float = _float("BACKGROUND_COMPILE_S", 120.0)
BACKGROUND_RETRY_PAUSE_S: float = _float("BACKGROUND_RETRY_PAUSE_S", 1.0)
# Background retries back off: the pause doubles after each failure, up to this many seconds
BACKGROUND_RETRY_MAX_PAUSE_S: float = _float("BACKGROUND_RETRY_MAX_PAUSE_S", 30.0)

# --- Rules ----------------------------------------------------------------------
RULE_CACHE_PATH: str = os.getenv("RULE_CACHE_PATH", "rule_cache.json")  # "" disables the disk cache
# How several matched rules combine into one decision. CONFIRMED by the organizers: severity.
#   severity = strictest matched decision wins (DECLINE > HOLD > APPROVE)   <- the confirmed policy
#   last     = the last matched rule (in evaluation order) wins
#   first    = the first matched rule wins
RULE_COMBINE: str = os.getenv("RULE_COMBINE", "severity")
